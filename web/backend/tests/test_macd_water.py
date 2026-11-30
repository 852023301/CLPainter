"""MACD water state: exact analysis values, snapshots and reversible schema."""

import json
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from CLPainter.web.backend.app.cl_state import build_snapshot_record, macd_water_state, persist_snapshots
from CLPainter.web.backend.app.db import base, models
from CLPainter.web.backend.app.toolbox.bi import BiBase, BiDirectionType, FakeBiLast


UP, DOWN = BiDirectionType.UP, BiDirectionType.DOWN


def cache(closes, stats=None, *, strokes=(), highs=None, lows=None):
    return SimpleNamespace(
        bi_list=list(strokes), bi_zhongshu_raw_list=[], bi_zhongshu_in_xianduan_list=[], xian_duan_list=[],
        origin_kline_data=[SimpleNamespace(close=c, high=c if highs is None else highs[i], low=c if lows is None else lows[i])
                           for i, c in enumerate(closes)],
        _chart_payload={"macd_data": json.dumps({"stats": stats})} if stats is not None else None,
    )


@pytest.mark.parametrize("macd,diff,down_state,up_state", [
    (-0.03, -0.03, 1, 0), (-0.03, -0.02999, 1, 0), (-0.02999, -0.03, 1, 0), (0, 0, 1, 0),
    (-0.03001, -0.03001, 0, 2), (-0.1, -0.1, 0, 2), (-1, -0.2, 0, 2),
    (-0.03001, -0.03, 1, 0), (-0.03, -0.03001, 1, 0), (-1, 2, 1, 0), (2, -1, 1, 0),
    (None, 1, None, None), (1, None, None, None), (float("nan"), 1, None, None),
    (1, float("inf"), None, None), ("invalid", 1, None, None),
])
def test_reads_unrounded_values_at_directional_extreme(macd, diff, down_state, up_state):
    endpoint = {"macd_raw": macd, "dif_raw": diff, "macd": -0.03, "dif": -0.03, "dea": -10}
    other_bar = {"macd_raw": 5, "dif_raw": -5}
    for direction, expected in ((DOWN, down_state), (UP, up_state)):
        last_bar = {"macd_raw": 0 if direction == DOWN else -1, "dif_raw": -1}
        stats = [other_bar, other_bar, other_bar, endpoint, last_bar]
        prior = BiBase(bi_type=UP if direction == DOWN else DOWN, end_idx=1)
        # The window includes the extreme of the unconfirmed last stroke.
        tail = FakeBiLast(bi_type=direction, end_idx=3, left_fx=SimpleNamespace(
            high_idx=1, low_idx=1, trade_datetime=1,
        ), all_klines=[SimpleNamespace(trade_datetime=i) for i in range(5)])
        assert macd_water_state(cache([10] * 5, stats, strokes=[prior, tail])) == expected


@pytest.mark.parametrize("strokes", [[], [BiBase(bi_type=None, end_idx=1)],
                                      [BiBase(bi_type=DOWN, end_idx=-1)], [BiBase(bi_type=UP, end_idx=2)],
                                      [BiBase(bi_type=DOWN, end_idx=0)], [BiBase(bi_type=DOWN, end_idx=True)]])
def test_no_usable_last_stroke_is_unknown(strokes):
    assert macd_water_state(cache([10, 10], strokes=strokes)) is None


@pytest.mark.parametrize("direction,hit", [(DOWN, 1), (UP, 2)])
@pytest.mark.parametrize("extremes", [(2,), (2, 3), (1,), (4,)])
def test_actual_price_extreme_in_last_stroke_not_necessarily_drawn_endpoint(direction, hit, extremes):
    # More extreme prices before/after the last stroke must not enter the search.
    lows, highs = [1, 8, 8, 8, 8, 1], [20, 12, 12, 12, 12, 20]
    for i in extremes:
        if direction == DOWN:
            lows[i] = 6
        else:
            highs[i] = 14
    miss = -0.031 if direction == DOWN else -0.03
    stats = [{"dif_raw": miss, "macd_raw": miss} for _ in lows]
    for i in range(extremes[-1], len(stats)):
        stats[i] = {"macd_raw": -0.03 if direction == DOWN else -0.031, "dif_raw": -0.031}
    stroke = BiBase(bi_type=direction, end_idx=4)
    stroke.start_idx = 1
    assert macd_water_state(cache([10] * 6, stats, strokes=[stroke], lows=lows, highs=highs)) == hit


@pytest.mark.parametrize("direction", [UP, DOWN])
def test_unknown_extreme_price_in_stroke_is_not_silently_skipped(direction):
    prices = [10, None, 12]
    stroke = BiBase(bi_type=direction, end_idx=2)
    assert macd_water_state(cache([10, 10, 10], strokes=[stroke], highs=prices, lows=prices)) is None


def test_legacy_cache_cannot_skip_a_missing_close_after_the_extreme():
    stroke = BiBase(bi_type=UP, end_idx=4)
    stroke.start_idx = 1
    data = cache([100, 10, 11, 12, None, 100], strokes=[stroke], highs=[110, 12, 18, 14, 13, 120])
    assert macd_water_state(data) is None


@pytest.mark.parametrize("closes", [[], [10, None], [10, float("nan")], [10, float("inf")]])
def test_missing_endpoint_price_is_unknown(closes):
    assert macd_water_state(cache(closes, strokes=[BiBase(bi_type=UP, end_idx=1)])) is None


@pytest.mark.parametrize("stats", [None, [{"dif": -0.03, "macd": -0.03}] * 5, [{"dif_raw": -10, "macd_raw": -10}]])
@pytest.mark.parametrize("direction,closes,expected", [
    (UP, [100, 10, 11, 12, 12], 2), (DOWN, [10, 100, 99, 98, 98], 1),
    (UP, [10, 10, 10, 10.3, 10.3], 0), (DOWN, [10, 10, 10, 9.7, 10], 1),
    (UP, [100, 10, 11, 12, 1000], 0), (DOWN, [10, 11, 11, 10.9, 1], 0),
])
def test_legacy_cache_uses_full_price_history_for_the_window(stats, direction, closes, expected):
    stroke = BiBase(bi_type=direction, end_idx=3)
    stroke.start_idx = 1
    assert macd_water_state(cache(closes, stats, strokes=[stroke])) == expected


def test_legacy_cache_up_stroke_with_only_histogram_below_threshold_is_neither():
    stroke = BiBase(bi_type=UP, end_idx=2)
    # The high is on bar 2; its close puts MACD below -0.03 but DIFF above it.
    assert macd_water_state(cache([10, 10, 9.7], strokes=[stroke], highs=[10, 10, 11])) == 0


@pytest.mark.parametrize("direction,hit", [(DOWN, 1), (UP, 2)])
@pytest.mark.parametrize("violation", [None, 1, 2, 3, 4, 5, 6])
def test_each_bar_from_internal_extreme_through_latest(direction, hit, violation):
    stroke = BiBase(bi_type=direction, end_idx=4)
    stroke.start_idx = 1
    # The extreme is index 2. More extreme prices outside the stroke do not reset the window.
    lows = [0, 9, 7, 8, 9, 8, 1]
    highs = [20, 11, 13, 12, 11, 12, 19]
    if direction == DOWN:
        # The passing indicator may alternate between MACD and DIFF.
        pairs = [(-0.03, -0.04) if i % 2 else (-0.04, -0.03) for i in range(7)]
        miss = (-0.031, -0.031)
    else:
        pairs = [(-0.03001, -0.04)] * 7
        miss = (-0.03001, -0.03)
    if violation is not None:
        pairs[violation] = miss
    stats = [{"macd_raw": m, "dif_raw": d} for m, d in pairs]
    data = cache([10] * 7, stats, strokes=[stroke], highs=highs, lows=lows)
    assert macd_water_state(data) == (hit if violation is None or violation < 2 else 0)


@pytest.mark.parametrize("failure,invalid", [(2, 4), (4, 2), (None, 5)])
@pytest.mark.parametrize("missing", ["close", "macd_raw", "dif_raw"])
def test_invalid_window_data_is_unknown_regardless_of_order(failure, invalid, missing):
    stroke = BiBase(bi_type=DOWN, end_idx=2)
    stats = [{"macd_raw": 0, "dif_raw": 0} for _ in range(6)]
    if failure is not None:
        stats[failure] = {"macd_raw": -1, "dif_raw": -1}
    closes = [10] * 6
    if missing == "close":
        closes[invalid] = None
    else:
        stats[invalid][missing] = float("nan")
    assert macd_water_state(cache(closes, stats, strokes=[stroke], lows=[9] * 6)) is None


def test_missing_raw_fields_on_later_bar_recalculates_whole_window():
    stroke = BiBase(bi_type=UP, end_idx=2)
    stats = [{"macd_raw": -1, "dif_raw": -1} for _ in range(4)]
    stats[-1] = {"macd": -0.04, "dif": -0.04}  # Rounded legacy values must not be used.
    assert macd_water_state(cache([100, 10, 11, 1000], stats, strokes=[stroke], highs=[101, 11, 110, 1001])) == 0


def test_snapshot_insert_update_and_clear(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    monkeypatch.setattr(base, "engine", engine)
    base.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(models.Instrument(code="AAA", name="AAA", market="cn", asset_class="stock"))
        session.commit()
    for direction, closes, expected in [(DOWN, [10, 100, 99, 98], 1), (UP, [100, 10, 11, 12], 2),
                                        (UP, [100, 10, 11, 12, 1000], 0), (None, [], None)]:
        stroke = BiBase(bi_type=direction, end_idx=3)
        stroke.start_idx = 1
        data = cache(closes, strokes=[stroke] if direction else [])
        record = build_snapshot_record(data, code="AAA", frequency="1day", market="cn", asset_class="stock")
        assert record["macd_water_state"] == expected
        assert persist_snapshots([record]) == 0
        with Session(engine) as session:
            assert session.execute(select(models.ClStateSnapshot.macd_water_state)).one() == (expected,)
    engine.dispose()


def test_migration_preserves_existing_rows_and_checks_values(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    monkeypatch.setattr(base, "engine", engine)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    previous = "b7e9026a4d51"
    command.upgrade(config, previous)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO instrument (id, code, name, display_name, price_precision, market, asset_class) "
                          "VALUES (1, 'A', 'A', 'A', 2, 'cn', 'stock')"))
        conn.execute(text("INSERT INTO cl_state_snapshot (instrument_id, frequency, scope, second_point_type) "
                          "VALUES (1, '1day', 'bi', 1)"))
    command.upgrade(config, "a01d534f918c")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT second_point_type, macd_water_state FROM cl_state_snapshot")).one() == (1, None)
        for value in (0, 1, 2, None):
            conn.execute(text("UPDATE cl_state_snapshot SET macd_water_state=:value"), {"value": value})
        with pytest.raises(IntegrityError):
            conn.execute(text("UPDATE cl_state_snapshot SET macd_water_state=3"))
    command.downgrade(config, previous)
    assert "macd_water_state" not in {c["name"] for c in inspect(engine).get_columns("cl_state_snapshot")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT second_point_type FROM cl_state_snapshot")).scalar_one() == 1
    engine.dispose()
