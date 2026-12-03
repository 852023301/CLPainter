"""Trend divergence: pivot-body separation, actual exit, strict segment record and X vs A."""

from pathlib import Path
from types import SimpleNamespace as Obj

from alembic import command
from alembic.config import Config
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from CLPainter.web.backend.app.cl_state import build_snapshot_record, divergence_type, persist_snapshots
from CLPainter.web.backend.app.db import base
from CLPainter.web.backend.app.toolbox.bi import BiBase, BiDirectionType
from CLPainter.web.backend.app.toolbox.xianduan import FakeXianDuanLast, XianDuanDirectionType
from CLPainter.web.backend.app.toolbox.zhongshu import generate_zhongshu_in_xianduan_from_bi


def sample(up=True, long_gap=False, older=False, extend_c=False):
    # C body = 1..3; its exit at 4 is also D's entry when there is just one connector.
    prices = ([3, 7, 5, 8] if older else []) + [6, 10, 8, 11, 9]
    if extend_c:
        prices.extend([10, 9])
    prices += [16, 13, 22, 19, 21, 19.5, 24] if long_gap else [20, 17, 21, 18, 24]
    if not up:
        prices = [40 - p for p in prices]
    strokes = []
    dates = pd.date_range("2026-01-01", periods=3 * (len(prices) - 1) + 1)
    for i, (a, b) in enumerate(zip(prices, prices[1:])):
        s = BiBase(start_price=a, end_price=b, bi_type=BiDirectionType.UP if b > a else BiDirectionType.DOWN)
        s.idx, s.start_idx, s.end_idx = i, 3 * i, 3 * i + 3
        s.start_time, s.end_time = dates[s.start_idx], dates[s.end_idx]
        strokes.append(s)
    seg = FakeXianDuanLast()
    seg.xianduan_type = XianDuanDirectionType.UP if up else XianDuanDirectionType.DOWN
    seg.start_bi_idx, seg.end_bi_idx = 0, len(strokes) - 1
    seg.start_time, seg.end_time = dates[0], dates[-1]
    pivots = generate_zhongshu_in_xianduan_from_bi(strokes, [(1, seg.end_bi_idx)])
    offset = 4 if older else 0
    c_exit = offset + (6 if extend_c else 4)
    x = c_exit + (2 if long_gap else 0)
    assert [(p.start_bi_idx, p.end_bi_idx) for p in pivots] == ([(1, 4)] if older else []) + [
        (offset + 1, c_exit),
        (x + 1, x + 3),
    ]
    h = [-1.0] * len(dates)
    h[13:16] = [6, 5, 4]
    h[3 * x + 1 : 3 * x + 4] = [5, 4, 3]
    h[-3:] = [2, 3, 1]
    stats = [{"time": str(t), "macd": 0.0, "macd_raw": v if up else -v} for t, v in zip(dates, h)]
    bars = [Obj(close=10.0, trade_datetime=t) for t in dates]
    return Obj(
        bi_list=strokes,
        xian_duan_list=[seg],
        bi_zhongshu_in_xianduan_list=pivots,
        origin_kline_data=bars,
        bi_zhongshu_raw_list=[],
        _chart_payload={"macd_data": {"stats": stats}},
    ), stats


@pytest.mark.parametrize("up,hit", [(True, 1), (False, 2)])
@pytest.mark.parametrize("last_includes_exit", [False, True])
def test_single_connector_excluded_from_both_extremes_and_exit_is_inclusive(up, hit, last_includes_exit):
    cache, stats = sample(up)
    c, d = cache.bi_zhongshu_in_xianduan_list
    if last_includes_exit:
        d.extend(cache.bi_list[-1])
    # Touching the edge of D on the exit is enough: it need not start strictly inside D.
    if up:
        d.high_price = cache.bi_list[-1].start_price
    else:
        d.low_price = cache.bi_list[-1].start_price
    cache.bi_zhongshu_in_xianduan_list = [d, c]  # chronological, not insertion order
    assert divergence_type(cache, stats=stats) == hit


@pytest.mark.parametrize("up,hit", [(True, 1), (False, 2)])
def test_last_same_direction_connector_only_and_real_macd_comparison(up, hit):
    cache, stats = sample(up, long_gap=True)
    assert divergence_type(cache) == hit
    for row in stats[19:22]:  # weaken X; the earlier, stronger connector must not be substituted
        row["macd_raw"] = 0.1 if up else -0.1
    assert divergence_type(cache) == 0


@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize(
    "case",
    [
        "touch",
        "overlap",
        "equal_segment_extreme",
        "more_extreme_before",
        "no_intersection",
        "not_exit",
        "one_in_B",
        "raw_only",
        "wrong_direction",
        "wrong_segment_end",
        "last_pair_only",
    ],
)
def test_structural_misses_are_zero(up, case):
    cache, _ = sample(up, older=(case == "last_pair_only"))
    c, d = cache.bi_zhongshu_in_xianduan_list[-2:]
    a, b = cache.bi_list[-1], cache.xian_duan_list[-1]
    if case in ("touch", "overlap"):
        # Actual body extremes touch/overlap; the pivot rectangles remain strictly separated.
        price = cache.bi_list[2].end_price + ((-1 if up else 1) if case == "overlap" else 0)
        cache.bi_list[5].end_price = cache.bi_list[6].start_price = price
    elif case in ("equal_segment_extreme", "more_extreme_before"):
        cache.bi_list[0].start_price = a.end_price + ((1 if up else -1) if case == "more_extreme_before" else 0)
    elif case == "no_intersection":
        a.start_price = d.high_price + 1 if up else d.low_price - 1
    elif case == "not_exit":
        # Two extra strokes after D's exit, still overlap the same rectangle and set a new price record.
        for direction, price in [(not up, a.start_price), (up, a.end_price + (1 if up else -1))]:
            s = BiBase(
                start_price=cache.bi_list[-1].end_price,
                end_price=price,
                bi_type=BiDirectionType.UP if direction else BiDirectionType.DOWN,
            )
            s.idx = len(cache.bi_list)
            cache.bi_list.append(s)
        b.end_bi_idx = cache.bi_list[-1].idx
    elif case == "one_in_B":
        b.start_bi_idx = c.end_bi_idx
    elif case == "raw_only":
        cache.bi_zhongshu_raw_list = [c, d]
        cache.bi_zhongshu_in_xianduan_list = []
    elif case == "wrong_direction":
        b.xianduan_type = XianDuanDirectionType.DOWN if up else XianDuanDirectionType.UP
    elif case == "wrong_segment_end":
        b.end_bi_idx -= 1
    elif case == "last_pair_only":
        # D touches the penultimate body's extreme, but is well separated from the older one.
        i = c.start_bi_idx + 1
        cache.bi_list[i].end_price = cache.bi_list[i + 1].start_price = cache.bi_list[d.start_bi_idx].end_price
    assert divergence_type(cache) == 0


@pytest.mark.parametrize(
    "case", ["no_bi", "no_segment", "bad_segment", "bad_pivot", "missing_macd", "nonfinite", "bad_bar_idx"]
)
def test_unknown(case):
    cache, stats = sample()
    if case == "no_bi":
        cache.bi_list = []
    if case == "no_segment":
        cache.xian_duan_list = []
    if case == "bad_segment":
        cache.xian_duan_list[-1].end_bi_idx = len(cache.bi_list)
    if case == "bad_pivot":
        cache.bi_zhongshu_in_xianduan_list[-1].end_bi_idx = 999
    if case == "missing_macd":
        cache.origin_kline_data = []
    if case == "nonfinite":
        stats[-1]["macd_raw"] = float("nan")
    if case == "bad_bar_idx":
        cache.bi_list[-1].end_idx = -1
    assert divergence_type(cache) is None


@pytest.mark.parametrize("up,hit", [(True, 1), (False, 2)])
def test_full_history_fallback_ignores_rounded_chart_and_prices_after_a(up, hit):
    data, _ = sample(up)
    closes = [10.0] * 13 + [25.0, 26.0, 25.0] + [10.0] * 9 + [14.0, 14.0, 11.0]
    assert len(closes) == len(data.origin_kline_data)
    for bar, close in zip(data.origin_kline_data, closes):
        bar.close = close if up else 40 - close
    data.origin_kline_data.append(Obj(close=float("nan")))
    data._chart_payload = {"macd_data": {"stats": [{"macd": 0, "time": "t"}] * len(data.origin_kline_data)}}
    assert divergence_type(data) == hit
    data.origin_kline_data[0].close = None
    assert divergence_type(data) is None


@pytest.mark.parametrize("up,hit", [(True, 1), (False, 2)])
def test_other_segments_do_not_contribute_pivots_or_price_records(up, hit):
    data, _ = sample(up, older=True)
    data.xian_duan_list[-1].start_bi_idx = 4
    data.bi_list[0].start_price = 1000 if up else -1000
    assert divergence_type(data) == hit


@pytest.mark.parametrize("up", [True, False])
def test_single_connector_in_wrong_direction_is_not_replaced_with_a_body_stroke(up):
    data, _ = sample(up)
    data.bi_list[4].bi_type = BiDirectionType.DOWN if up else BiDirectionType.UP
    assert divergence_type(data) == 0


@pytest.mark.parametrize("up,hit", [(True, 1), (False, 2)])
def test_bounds_of_extended_body_when_cache_ends_before_its_departure(up, hit):
    data, _ = sample(up, extend_c=True)
    c, d = data.bi_zhongshu_in_xianduan_list
    c.end_bi_idx -= 1  # cache boundary is the last body stroke, not the connecting stroke
    assert divergence_type(data) == hit
    # A body member, unlike the connector, does participate in the strict separation test.
    price = data.bi_list[d.start_bi_idx].end_price
    data.bi_list[4].end_price = data.bi_list[5].start_price = price
    assert divergence_type(data) == 0


def test_inconsistent_overlapping_pivot_indices_are_unknown():
    data, _ = sample()
    data.bi_zhongshu_in_xianduan_list[-1].start_bi_idx = 4
    assert divergence_type(data) is None


def test_persist_and_migration(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'div.db'}")
    monkeypatch.setattr(base, "engine", engine)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(cfg, "ab125f7906ce")
    with engine.begin() as db:
        db.exec_driver_sql(
            "INSERT INTO instrument(id,market,asset_class,code,name,display_name,price_precision) "
            "VALUES(1,'cn','stock','A','A','A',2)"
        )
        db.exec_driver_sql(
            "INSERT INTO cl_state_snapshot(instrument_id,frequency,scope,macd_cross_type) VALUES(1,'1week','bi',2)"
        )
    command.upgrade(cfg, "c4e8b12a0d73")
    with engine.begin() as db:
        assert db.exec_driver_sql("SELECT divergence_type,macd_cross_type FROM cl_state_snapshot").one() == (None, 2)
        token = db.exec_driver_sql("SELECT token FROM screener_revision").scalar_one()
        db.exec_driver_sql("UPDATE cl_state_snapshot SET divergence_type=1")
        assert db.exec_driver_sql("SELECT token FROM screener_revision").scalar_one() != token
        with pytest.raises(IntegrityError):
            db.exec_driver_sql("UPDATE cl_state_snapshot SET divergence_type=3")
    command.upgrade(cfg, "head")  # The snapshot writer always targets current metadata.
    for up, expected in [(True, 1), (False, 2), (True, 0), (False, None)]:
        cache, stats = sample(up)
        if expected == 0:
            cache.bi_zhongshu_in_xianduan_list = []
        if expected is None:
            cache.bi_list = []
        for bar in cache.origin_kline_data:
            bar.high = bar.low = bar.close
        rec = build_snapshot_record(cache, code="A", frequency="1day", market="cn", asset_class="stock")
        assert rec["divergence_type"] == expected and persist_snapshots([rec]) == 0
        with engine.connect() as db:
            assert (
                db.exec_driver_sql("SELECT divergence_type FROM cl_state_snapshot WHERE frequency='1day'").scalar_one()
                == expected
            )
    command.downgrade(cfg, "ab125f7906ce")
    with engine.begin() as db:
        assert "divergence_type" not in [r[1] for r in db.exec_driver_sql("PRAGMA table_info(cl_state_snapshot)")]
        assert (
            db.exec_driver_sql("SELECT macd_cross_type FROM cl_state_snapshot WHERE frequency='1week'").scalar_one()
            == 2
        )
        token = db.exec_driver_sql("SELECT token FROM screener_revision").scalar_one()
        db.exec_driver_sql("UPDATE cl_state_snapshot SET macd_cross_type=1")
        assert db.exec_driver_sql("SELECT token FROM screener_revision").scalar_one() != token
    engine.dispose()
