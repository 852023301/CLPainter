import importlib
from types import SimpleNamespace

import pytest

from CLPainter.web.backend.app.toolbox.bi import BiBase, BiDirectionType


MODULE = "CLPainter.web.backend.app.cl_state.quasi_second_point"


def make_cache(buy=True, distant=False):
    prices = [8.0, 12.0, 9.0, 11.0, 8.5]
    if distant:
        prices = [8.0, 12.0, 9.0, 11.0, 9.3, 11.0, 8.5]
    if not buy:
        prices = [20.0 - price for price in prices]
    strokes = []
    for index, (start_price, end_price) in enumerate(zip(prices, prices[1:])):
        stroke = BiBase(
            start_price=start_price,
            end_price=end_price,
            bi_type=BiDirectionType.UP if end_price > start_price else BiDirectionType.DOWN,
        )
        stroke.idx = index
        stroke.start_idx = index * 4
        stroke.end_idx = (index + 1) * 4
        strokes.append(stroke)
    pivot = SimpleNamespace(start_bi_idx=0, end_bi_idx=len(strokes) - 1, low_price=9.5, high_price=10.5)
    values = [0.2] * (strokes[-1].end_idx + 1)
    values[5:9] = [-4.0, -3.0, -2.0, -1.0]
    values[-4:] = [-0.3, -0.8, -0.5, -0.2]
    if not buy:
        values = [-value for value in values]
    chart = {"stats": [{"time": f"t{index}", "macd": value} for index, value in enumerate(values)]}
    cache = SimpleNamespace(
        bi_list=strokes,
        bi_zhongshu_raw_list=[pivot],
        bi_zhongshu_in_xianduan_list=[],
        xian_duan_list=[],
        origin_kline_data=[],
    )
    return cache, chart


def make_entry_cache(buy=True, entry_low=7.0):
    cache, chart = make_cache(buy, distant=True)
    prices = [entry_low, 10.0, 8.8, 12.0, 9.0, 11.0, 8.5]
    if not buy:
        prices = [20.0 - price for price in prices]
    for stroke, start_price, end_price in zip(cache.bi_list, prices, prices[1:]):
        stroke.start_price = start_price
        stroke.end_price = end_price
    cache.bi_zhongshu_raw_list[-1].start_bi_idx = 1
    for bar, value in zip(chart["stats"][13:17], [-4.0, -3.0, -2.0, -1.0]):
        bar["macd"] = value if buy else -value
    return cache, chart


@pytest.mark.parametrize("buy,expected", [(True, 1), (False, 2)])
@pytest.mark.parametrize("distant", [False, True])
def test_compares_first_pullback_with_current_stroke_without_requiring_adjacency(buy, expected, distant):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy, distant)
    assert module.quasi_second_point_type(cache, macd_data=chart) == expected


@pytest.mark.parametrize("buy", [True, False])
def test_equal_extreme_is_not_a_new_low_or_high(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    cache.bi_list[-1].end_price = cache.bi_list[1].end_price
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
def test_smaller_area_is_not_enough_without_current_macd_confirmation(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    direction = -1 if buy else 1
    for bar, value in zip(chart["stats"][-4:], [0.2, 0.3, 0.4, 0.5]):
        bar["macd"] = value * direction
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
def test_higher_later_macd_area_is_not_divergence(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    direction = -1 if buy else 1
    for bar, value in zip(chart["stats"][-4:], [4.0, 5.0, 4.0, 3.0]):
        bar["macd"] = value * direction
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("boundary", ["start", "end"])
def test_reference_and_current_strokes_must_belong_to_pivot(boundary):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    pivot = cache.bi_zhongshu_raw_list[-1]
    if boundary == "start":
        pivot.start_bi_idx = 1
    else:
        pivot.end_bi_idx -= 1
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
def test_current_stroke_must_overlap_pivot_price_range(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    last = cache.bi_list[-1]
    last.start_price, last.end_price = (8.0, 7.0) if buy else (12.0, 13.0)
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("current_high,overlaps", [(8.9, False), (9.0, True), (9.2, True)])
def test_reference_and_current_strokes_must_intersect_and_touching_counts(buy, current_high, overlaps):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy, distant=True)
    prices = [7.0, 12.0, 9.0, 10.0, 8.0, current_high, 7.5]
    if not buy:
        prices = [20.0 - price for price in prices]
    for stroke, start_price, end_price in zip(cache.bi_list, prices, prices[1:]):
        stroke.start_price = start_price
        stroke.end_price = end_price
    pivot = cache.bi_zhongshu_raw_list[-1]
    pivot.low_price, pivot.high_price = (8.0, 10.5) if buy else (9.5, 12.0)
    expected = (1 if buy else 2) if overlaps else 0
    assert module.quasi_second_point_type(cache, macd_data=chart) == expected


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("middle_low,eligible", [(8.2, False), (8.5, False), (8.7, True)])
def test_every_intermediate_stroke_must_stay_strictly_inside_current_extreme(buy, middle_low, eligible):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy, distant=True)
    middle_extreme = middle_low if buy else 20.0 - middle_low
    cache.bi_list[3].end_price = middle_extreme
    cache.bi_list[4].start_price = middle_extreme
    expected = (1 if buy else 2) if eligible else 0
    assert module.quasi_second_point_type(cache, macd_data=chart) == expected


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("earlier_low,eligible", [(8.6, False), (8.5, False), (8.4, True)])
def test_current_extreme_must_not_be_pivot_extreme_even_when_tied(buy, earlier_low, eligible):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    cache.bi_list[0].start_price = earlier_low if buy else 20.0 - earlier_low
    expected = (1 if buy else 2) if eligible else 0
    assert module.quasi_second_point_type(cache, macd_data=chart) == expected


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("entry_low,eligible", [(7.0, True), (8.5, False), (8.6, False)])
def test_entry_stroke_contributes_to_actual_pivot_extremes(buy, entry_low, eligible):
    module = importlib.import_module(MODULE)
    cache, chart = make_entry_cache(buy, entry_low)
    expected = (1 if buy else 2) if eligible else 0
    assert module.quasi_second_point_type(cache, macd_data=chart) == expected


@pytest.mark.parametrize("buy", [True, False])
def test_entry_stroke_cannot_be_the_extreme_anchor(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    cache.bi_zhongshu_raw_list[-1].start_bi_idx = 1
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
def test_strokes_before_entry_do_not_contribute_to_extremes(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_entry_cache(buy)
    cache.bi_zhongshu_raw_list[-1].start_bi_idx = 2
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


@pytest.mark.parametrize("buy", [True, False])
def test_entry_does_not_override_body_anchor(buy):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(buy)
    entry = BiBase(
        start_price=14.0 if buy else 6.0,
        end_price=cache.bi_list[0].start_price,
        bi_type=BiDirectionType.DOWN if buy else BiDirectionType.UP,
    )
    entry.idx, entry.start_idx, entry.end_idx = 0, 0, 4
    for stroke in cache.bi_list:
        stroke.idx += 1
        stroke.start_idx += 4
        stroke.end_idx += 4
    cache.bi_list.insert(0, entry)
    pivot = cache.bi_zhongshu_raw_list[-1]
    pivot.start_bi_idx, pivot.end_bi_idx = 1, len(cache.bi_list) - 1
    values = [0.0] * 4 + [bar["macd"] for bar in chart["stats"]]
    chart["stats"] = [{"time": f"t{index}", "macd": value} for index, value in enumerate(values)]
    assert module.quasi_second_point_type(cache, macd_data=chart) == (1 if buy else 2)


def test_most_recent_tied_extreme_selects_its_immediate_following_stroke(monkeypatch):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache(distant=True)
    cache.bi_list[2].end_price = 12.0
    cache.bi_list[3].start_price = 12.0
    compared = []

    def compare(earlier, later, macd_data):
        compared.append((earlier.idx, later.idx))
        return SimpleNamespace(diverged=True)

    monkeypatch.setattr(module, "macd_divergence", compare)
    assert module.quasi_second_point_type(cache, macd_data=chart) == 1
    assert compared == [(3, 5)]


def test_no_pivot_is_not_a_quasi_second_point():
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    cache.bi_zhongshu_raw_list = []
    assert module.quasi_second_point_type(cache, macd_data=chart) == 0


def test_missing_strokes_or_analysis_data_are_unknown():
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    assert module.quasi_second_point_type(cache) is None
    cache.bi_list = []
    assert module.quasi_second_point_type(cache, macd_data=chart) is None


@pytest.mark.parametrize("count", [1, 2, 3])
def test_too_few_strokes_are_unknown(count):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    cache.bi_list = cache.bi_list[:count]
    assert module.quasi_second_point_type(cache, macd_data=chart) is None


def test_invalid_pivot_bounds_are_unknown():
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    cache.bi_zhongshu_raw_list[-1].end_bi_idx = 100
    assert module.quasi_second_point_type(cache, macd_data=chart) is None


def test_invalid_macd_values_are_unknown():
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    chart["stats"][-1]["macd"] = float("nan")
    assert module.quasi_second_point_type(cache, macd_data=chart) is None


def test_default_indicator_uses_complete_original_kline_sequence(monkeypatch):
    module = importlib.import_module(MODULE)
    cache, chart = make_cache()
    cache.origin_kline_data = [SimpleNamespace(close=float(index + 10), trade_datetime=index) for index in range(25)]
    received = []

    def indicator(closes):
        received.append(closes.tolist())
        return chart

    monkeypatch.setattr(module, "calculate_macd_indicator", indicator)
    assert module.quasi_second_point_type(cache) == 1
    assert received == [[float(index + 10) for index in range(25)]]


def test_snapshot_builder_includes_quasi_second_point(monkeypatch):
    from CLPainter.web.backend.app.cl_state.snapshot import build_snapshot_record

    module = importlib.import_module(MODULE)
    cache, _ = make_cache()
    monkeypatch.setattr(module, "quasi_second_point_type", lambda cache: 1)
    record = build_snapshot_record(cache, code="TEST", frequency="1day", market="cn", asset_class="stock")
    assert record["quasi_second_point_type"] == 1


def test_state_column_accepts_only_null_zero_one_two(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    from CLPainter.web.backend.app.db import base, models

    engine = create_engine(f"sqlite:///{tmp_path / 'column.db'}")
    base.Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = models.Instrument(code="TEST", name="TEST", market="cn", asset_class="stock")
        session.add(instrument)
        session.flush()
        identifier = instrument.id
        for value in (None, 0, 1, 2):
            session.add(models.ClStateSnapshot(
                instrument_id=identifier, frequency=f"value-{value}", scope="bi", quasi_second_point_type=value,
            ))
        session.commit()
        session.add(models.ClStateSnapshot(
            instrument_id=identifier, frequency="invalid", scope="bi", quasi_second_point_type=3,
        ))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    engine.dispose()


def test_persistence_inserts_and_updates_new_state_without_touching_other_columns(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from CLPainter.web.backend.app.cl_state.snapshot import build_snapshot_record, persist_snapshots
    from CLPainter.web.backend.app.db import base, models

    engine = create_engine(f"sqlite:///{tmp_path / 'snapshots.db'}")
    base.Base.metadata.create_all(engine)
    monkeypatch.setattr(base, "engine", engine)
    with Session(engine) as session:
        session.add(models.Instrument(code="TEST", name="TEST", market="cn", asset_class="stock"))
        session.commit()
    cache, _ = make_cache()
    record = build_snapshot_record(cache, code="TEST", frequency="1day", market="cn", asset_class="stock")
    for value in (1, 2, None):
        record["quasi_second_point_type"] = value
        assert persist_snapshots([record]) == 0
        with Session(engine) as session:
            row = session.scalars(select(models.ClStateSnapshot)).one()
            assert row.quasi_second_point_type == value
            assert row.relative_pivot_position == record["relative_pivot_position"]
    engine.dispose()


def test_migration_preserves_existing_snapshots_and_is_reversible(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from CLPainter.web.backend.app.db import base

    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    monkeypatch.setattr(base, "engine", engine)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "a8e4c1d6f0b3")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO instrument (id, code, name, display_name, price_precision, market, asset_class) "
            "VALUES (1, 'TEST', 'TEST', 'TEST', 2, 'cn', 'stock')"
        ))
        connection.execute(text(
            "INSERT INTO cl_state_snapshot (instrument_id, frequency, scope, second_point_type) "
            "VALUES (1, '1day', 'bi', 1)"
        ))
    command.upgrade(config, "head")
    assert "quasi_second_point_type" in {column["name"] for column in inspect(engine).get_columns("cl_state_snapshot")}
    with engine.begin() as connection:
        assert connection.execute(text(
            "SELECT second_point_type, quasi_second_point_type FROM cl_state_snapshot"
        )).one() == (1, None)
        connection.execute(text("UPDATE cl_state_snapshot SET quasi_second_point_type = 2"))
    command.downgrade(config, "a8e4c1d6f0b3")
    assert "quasi_second_point_type" not in {
        column["name"] for column in inspect(engine).get_columns("cl_state_snapshot")
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT second_point_type FROM cl_state_snapshot")).scalar_one() == 1
    engine.dispose()
