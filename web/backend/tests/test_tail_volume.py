from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from CLPainter.web.backend.app.cl_state import build_snapshot_record, persist_snapshots, tail_volume_type
from CLPainter.web.backend.app.db import base
from CLPainter.web.backend.app.toolbox.bi import BiBase, BiDirectionType, FakeBiLast
from CLPainter.web.backend.app.toolbox.fenxing import FenXing, FenXingType, generate_fenxing
from CLPainter.web.backend.app.toolbox.merged_kline import generate_merge_klines
from CLPainter.web.backend.app.toolbox.origin_kline import generate_origin_klines


def cache(volumes, starts=(0, 1, 2), ends=(0, 1, 2), direction=BiDirectionType.UP):
    fx = FenXing(FenXingType.TOP if direction == BiDirectionType.UP else FenXingType.BOTTOM)
    fx.start_idx_list, fx.end_idx_list = list(starts), list(ends)
    return SimpleNamespace(
        origin_kline_data=[
            SimpleNamespace(volume=v, high=11.0, low=9.0, close=10.0, trade_datetime=i) for i, v in enumerate(volumes)
        ],
        bi_list=[BiBase(bi_type=direction, end_idx=1, right_fx=fx)],
        xian_duan_list=[],
        bi_zhongshu_raw_list=[],
        bi_zhongshu_in_xianduan_list=[],
    )


@pytest.mark.parametrize("direction", [BiDirectionType.UP, BiDirectionType.DOWN])
@pytest.mark.parametrize(
    "volumes,expected",
    [
        ([1, 2, 3], 1),
        ([1, 1, 2], 1),
        ([1, 2, 2], 1),
        ([3, 2, 1], 2),
        ([2, 2, 1], 2),
        ([2, 1, 1], 2),
        ([80, 120, 90], 1),
        ([120, 80, 90], 1),
        ([5, 5, 5], 0),
        ([0, 0, 0], 0),
        ([0, 0, 1], 1),
        ([1, 0, 0], 2),
    ],
)
def test_all_three_bar_patterns(volumes, expected, direction):
    assert tail_volume_type(cache(volumes, direction=direction)) == expected


def test_sums_each_closed_range_and_ignores_other_volume_bars():
    # Totals 12, 15, 18 rise; averages and last-member volumes 6, 5, 9 do not.
    data = cache([None, 6, 6, 5, 5, 5, 9, 9, None], starts=(1, 3, 6), ends=(2, 5, 7))
    data.bi_list[-1].end_idx = 4
    assert tail_volume_type(data) == 1


def test_mixed_group_totals_expand_even_as_averages_decline():
    # Totals: 20 -> 8 -> 14; all three groups end on an original bar with volume 8.
    data = cache([12, 8, 8, 3, 3, 8], starts=(0, 2, 3), ends=(1, 2, 5))
    assert tail_volume_type(data) == 1


def test_uses_ranges_recorded_by_the_project_fenxing_generator():
    raw = [
        (f"2026-01-0{i}", (high + low) / 2, (high + low) / 2, low, high, volume)
        for i, (low, high, volume) in enumerate([(8, 11, 9), (9, 10, 1), (12, 16, 18), (13, 15, 2), (8, 11, 25)], 1)
    ]
    bars, _ = generate_origin_klines(raw)
    (fx,) = generate_fenxing(generate_merge_klines(bars))
    assert fx.start_idx_list == [0, 2, 4] and fx.end_idx_list == [1, 3, 4]
    data = cache([])
    data.origin_kline_data = bars
    data.bi_list[-1].right_fx = fx
    data.bi_list[-1].end_idx = fx.high_idx
    assert tail_volume_type(data) == 1  # 10 -> 20 -> 25


def test_no_fallback_from_the_last_stroke_without_a_right_fenxing():
    data = cache([1, 2, 3, 4, 5])
    assert tail_volume_type(data) == 1
    data.bi_list.append(
        FakeBiLast(
            bi_type=BiDirectionType.DOWN,
            end_idx=4,
            all_klines=data.origin_kline_data,
            left_fx=SimpleNamespace(high_idx=1, trade_datetime=1),
        )
    )
    assert tail_volume_type(data) is None
    data.bi_list = []
    assert tail_volume_type(data) is None


@pytest.mark.parametrize(
    "starts,ends",
    [
        ([], []),
        ([0, 1], [0, 1]),
        ([-1, 1, 2], [0, 1, 2]),
        ([0, 1, 2], [0, 1, 3]),
        ([0, 1, 2], [1, 1, 2]),
        ([0, 2, 3], [0, 2, 3]),
        ([0, 1, 2], [0, 0, 2]),
        ([False, 1, 2], [0, 1, 2]),
        ([0, 1.0, 2], [0, 1, 2]),
    ],
)
def test_incomplete_or_invalid_fenxing_ranges_are_unknown(starts, ends):
    assert tail_volume_type(cache([10, 20, 30], starts, ends)) is None


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("invalid", [None, -1, float("nan"), float("inf"), -float("inf"), True, "100"])
def test_missing_or_invalid_volume_on_any_member_is_not_zero(index, invalid):
    data = cache([0, 0, 0])
    data.origin_kline_data[index].volume = invalid
    assert tail_volume_type(data) is None
    del data.origin_kline_data[index].volume
    assert tail_volume_type(data) is None


def test_invalid_member_and_overflow_inside_a_merged_group_are_unknown():
    for invalid in (float("nan"), 1e308):
        data = cache([0, invalid, 1e308, 5], starts=(0, 1, 3), ends=(0, 2, 3))
        assert tail_volume_type(data) is None


def test_migration_snapshot_updates_and_versioning(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'tail_volume.db'}")
    monkeypatch.setattr(base, "engine", engine)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    previous = "c4e8b12a0d73"
    command.upgrade(cfg, previous)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO instrument(id,market,asset_class,code,name,display_name,price_precision) "
            "VALUES (1,'cn','stock','A','A','A',2)"
        )
        conn.exec_driver_sql(
            "INSERT INTO cl_state_snapshot(instrument_id,frequency,scope,divergence_type) VALUES (1,'1week','bi',2)"
        )
    command.upgrade(cfg, "a6d30f9c8752")
    token = "SELECT token FROM screener_revision"
    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT divergence_type,tail_volume_type FROM cl_state_snapshot").one() == (2, None)
        old = conn.exec_driver_sql(token).scalar_one()
        conn.exec_driver_sql("UPDATE cl_state_snapshot SET tail_volume_type=0")
        assert conn.exec_driver_sql(token).scalar_one() != old
        with pytest.raises(IntegrityError):
            conn.exec_driver_sql("UPDATE cl_state_snapshot SET tail_volume_type=3")
    command.upgrade(cfg, "head")
    for volumes, expected in [([0, 0, 2], 1), ([2, 0, 0], 2), ([2, 0, 2], 1), ([2, 2, 2], 0), ([1, 2, None], None)]:
        rec = build_snapshot_record(cache(volumes), code="A", market="cn", asset_class="stock", frequency="1day")
        assert rec["tail_volume_type"] == expected and persist_snapshots([rec]) == 0
        with engine.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT tail_volume_type FROM cl_state_snapshot WHERE frequency='1day'"
            ).one() == (expected,)
    command.downgrade(cfg, previous)
    with engine.begin() as conn:
        assert "tail_volume_type" not in [
            col[1] for col in conn.exec_driver_sql("PRAGMA table_info(cl_state_snapshot)")
        ]
        assert conn.exec_driver_sql("SELECT divergence_type FROM cl_state_snapshot WHERE frequency='1week'").one() == (
            2,
        )
        old = conn.exec_driver_sql(token).scalar_one()
        conn.exec_driver_sql("UPDATE cl_state_snapshot SET divergence_type=1")
        assert conn.exec_driver_sql(token).scalar_one() != old
    engine.dispose()
