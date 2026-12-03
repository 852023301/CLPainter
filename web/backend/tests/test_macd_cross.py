"""Stroke-window DIFF/DEA events, independent of water level and cross rejection."""

from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from CLPainter.web.backend.app.cl_state import build_snapshot_record, macd_cross_type, persist_snapshots
from CLPainter.web.backend.app.db import base
from CLPainter.web.backend.app.toolbox.bi import BiBase, BiDirectionType


def cache(values, direction, *, extreme=2):
    # Last stroke covers bars [1, 4]; a more extreme price on bar 5 must not move its start.
    prices = [SimpleNamespace(low=7 if i == extreme else 9, high=13 if i == extreme else 11, close=10.)
              for i in range(6)]
    prices[-1].low, prices[-1].high = 1, 20
    stroke = BiBase(bi_type=direction, end_idx=4)
    stroke.start_idx = 1
    return SimpleNamespace(bi_list=[stroke], xian_duan_list=[], bi_zhongshu_raw_list=[], bi_zhongshu_in_xianduan_list=[],
                           origin_kline_data=prices, _chart_payload={"macd_data": {"stats": [
                               {"macd_raw": v, "macd": 0., "dif": 0., "dea": 0.} for v in values]}})


@pytest.mark.parametrize("direction,sign,hit", [(BiDirectionType.DOWN, 1, 1), (BiDirectionType.UP, -1, 2)])
@pytest.mark.parametrize("values,found", [
    ([-1, 1, 1, 1, 1, 1], False),  # only crossed before the extreme
    ([1, -1, 1, -1, -1, -1], False),  # crossing on the extreme was cancelled
    ([1, -1, 1, -1, 1, 1], True),     # a fresh matching cross restores the hit
    ([1, -1, 1, -1, 1, -1], False),   # cancelled again on the latest bar
    ([1, -1, 1, 1, 0, 0], True),      # touching equality alone does not cancel
    ([1, -1, 1, 0, 0, -1], False),    # leaving equality in the opposite direction does
    ([-1, -1, -1, -1, -1, 1], True),  # latest bar, beyond the drawn stroke
    ([-1, -1, 0, 0, -1, -1], False), ([-1, -1, 0, 0, .000001, .000001], True),
    ([1, 1, -1, -1, -1, -1], False), ([0, 0, 0, 0, 0, 0], False),
])
def test_inclusive_directional_cross(direction, sign, hit, values, found):
    assert macd_cross_type(cache([sign * v for v in values], direction)) == (hit if found else 0)


def test_tied_low_uses_last_occurrence():
    data = cache([0, -1, 1, 1, 1, 1], BiDirectionType.DOWN)
    assert macd_cross_type(data) == 1
    data.origin_kline_data[4].low = data.origin_kline_data[2].low
    assert macd_cross_type(data) == 0


def test_extreme_at_start_of_history_does_not_wrap_around():
    data = cache([1, 1, 1, 1, 1, 0], BiDirectionType.DOWN, extreme=0)
    data.bi_list[0].start_idx = 0
    assert macd_cross_type(data) == 0
    data._chart_payload['macd_data']['stats'][0]['macd_raw'] = 0
    assert macd_cross_type(data) == 1


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), True])
@pytest.mark.parametrize("index", [1, 3, 5])
def test_invalid_required_bar_is_unknown_even_after_a_hit(bad, index):
    vals = [0, -1, 1, 1, 1, 1]; vals[index] = bad
    assert macd_cross_type(cache(vals, BiDirectionType.DOWN)) is None


def test_no_stroke_and_invalid_interval_do_not_claim_no_event():
    data = cache([-1, -1, 1, -1, 1, 1], BiDirectionType.DOWN)
    data.bi_list[0].end_idx = 9
    assert macd_cross_type(data) is None
    data.bi_list.clear()
    assert macd_cross_type(data) is None


@pytest.mark.parametrize("direction,closes,expected", [
    (BiDirectionType.DOWN, [10,9,12,10,8,6], 0), (BiDirectionType.DOWN, [10,9,12,10,8,20], 1),
    (BiDirectionType.UP, [10,11,8,10,12,14], 0), (BiDirectionType.UP, [10,11,8,10,12,1], 2),
])
def test_rounded_only_cache_recomputes_full_ema_history(direction, closes, expected):
    data = cache([0] * 6, direction)
    data._chart_payload['macd_data']['stats'] = [{'macd': 0.0} for _ in closes]
    for k, price in zip(data.origin_kline_data, closes):
        k.close = price
    assert macd_cross_type(data) == expected


def test_snapshot_and_reversible_migration_preserve_rejection_and_versioning(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'new-cross.sqlite'}")
    monkeypatch.setattr(base, 'engine', engine)
    cfg = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
    command.upgrade(cfg, 'f9c6b21a47de')
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO instrument(id,market,asset_class,code,name,display_name,price_precision) "
                          "VALUES (1,'cn','stock','A','A','A',2)")
        c.exec_driver_sql("INSERT INTO cl_state_snapshot(instrument_id,frequency,scope,macd_cross_rejection_type) "
                          "VALUES (1,'1week','bi',2)")
    command.upgrade(cfg, 'ab125f7906ce')
    query = "SELECT macd_cross_type,macd_cross_rejection_type FROM cl_state_snapshot WHERE frequency='1week'"
    token = 'SELECT token FROM screener_revision'
    with engine.begin() as c:
        assert c.exec_driver_sql(query).one() == (None, 2)
        old = c.exec_driver_sql(token).scalar_one()
        c.exec_driver_sql('UPDATE cl_state_snapshot SET macd_cross_type=1')
        assert c.exec_driver_sql(token).scalar_one() != old
        with pytest.raises(IntegrityError):
            c.exec_driver_sql('UPDATE cl_state_snapshot SET macd_cross_type=3')
    # Test the pinned migration above, then exercise the current snapshot writer against the current schema.
    command.upgrade(cfg, 'head')
    for direction, vals, expected in [(BiDirectionType.DOWN, [-1,-1,1,1,1,1], 1),
                                      (BiDirectionType.UP, [1,1,-1,-1,-1,-1], 2),
                                      (BiDirectionType.UP, [1,1,-1,-1,1,0], 0), (None, [1]*6, None)]:
        record = build_snapshot_record(cache(vals, direction), code='A', market='cn', asset_class='stock', frequency='1day')
        assert record['macd_cross_type'] == expected and persist_snapshots([record]) == 0
        with engine.connect() as c:
            assert c.exec_driver_sql("SELECT macd_cross_type FROM cl_state_snapshot WHERE frequency='1day'").scalar_one() == expected
    command.downgrade(cfg, 'f9c6b21a47de')
    with engine.begin() as c:
        assert 'macd_cross_type' not in [x[1] for x in c.exec_driver_sql('PRAGMA table_info(cl_state_snapshot)')]
        assert c.exec_driver_sql("SELECT macd_cross_rejection_type FROM cl_state_snapshot WHERE frequency='1week'").scalar_one() == 2
        old = c.exec_driver_sql(token).scalar_one()
        c.exec_driver_sql('UPDATE cl_state_snapshot SET macd_cross_rejection_type=1')
        assert c.exec_driver_sql(token).scalar_one() != old
    engine.dispose()
