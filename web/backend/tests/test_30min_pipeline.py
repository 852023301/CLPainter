"""Real short-history chart exports and rolling-window reference isolation."""

import json
import pickle
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from CLPainter.web.backend.app.toolbox import datacube as dc


@pytest.mark.parametrize("count", [1, 2, 8, 40])
def test_short_real_minute_history_is_exported_without_padding(tmp_path, monkeypatch, count):
    source = tmp_path / "raw/freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    source.parent.mkdir(parents=True)
    times = pd.DatetimeIndex(
        [
            day + pd.Timedelta(hours=hour, minutes=minute)
            for day in pd.bdate_range("2026-11-16", periods=5)
            for hour, minute in [(10, 0), (10, 30), (11, 0), (11, 30), (13, 30), (14, 0), (14, 30), (15, 0)]
        ][:count]
    )
    rows = [
        [str(t), 10 + i / 100, 10.01 + i / 100, 9.99 + i / 100, 10.02 + i / 100, 100.0, 0.0]
        for i, t in enumerate(times)
    ]
    source.write_bytes(pickle.dumps(rows))
    dump_dir = tmp_path / "dump/curated"
    monkeypatch.setattr(dc, "CHART_PAYLOAD_DIR", tmp_path / "dump/chart_payload")
    destination = dc.dump_data_cache_to_pickle(source, dump_dir, precision=2)
    cache = dc.load_data_cache_pickle("000001SZ", "freq=30min", dump_dir=dump_dir)
    payload = dc.load_chart_payload("000001SZ", "freq=30min")
    candles = json.loads(payload["candle_data"])
    assert destination.is_file() and cache.raw_data == rows
    assert payload["candle_count"] == count and len(candles) == count
    assert len(json.loads(payload["volume_data"])) == count
    assert all(isinstance(candle["time"], int) for candle in candles)
    assert len({candle["time"] for candle in candles}) == count
    assert [dc._chart_time(t) for t in times] == [candle["time"] for candle in candles]
    assert len(json.loads(payload["change_data"])) == count
    candle_times = {candle["time"] for candle in candles}

    def check_times(value):
        if isinstance(value, dict):
            if "time" in value:
                assert isinstance(value["time"], int), value
                assert value["time"] in candle_times, value
            for item in value.values():
                check_times(item)
        elif isinstance(value, list):
            for item in value:
                check_times(item)

    for field in ("ma_data", "boll_data", "rsi_data", "macd_data", "gaps_data"):
        check_times(json.loads(payload[field]))


@pytest.mark.parametrize("explicit_reference", [False, True])
def test_rolling_minute_export_never_reads_previous_window_segments(tmp_path, monkeypatch, explicit_reference):
    source = tmp_path / "raw/freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    source.parent.mkdir(parents=True)
    source.write_bytes(pickle.dumps([["2026-11-20 10:00:00", 10, 10, 9, 11, 100, 0]]))
    dump_dir = tmp_path / "dump/curated"
    reference_dir = tmp_path / "reference" if explicit_reference else dump_dir
    old = reference_dir / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    old.parent.mkdir(parents=True)
    old.write_bytes(pickle.dumps(SimpleNamespace(xian_duan_list=["OLD-WINDOW-INDEX"])))
    monkeypatch.setattr(dc, "CHART_PAYLOAD_DIR", tmp_path / "dump/chart_payload")
    loader = Mock(side_effect=AssertionError("The previous rolling window must not be reused"))
    monkeypatch.setattr(dc, "_load_pickle_compatible", loader)
    dc.dump_data_cache_to_pickle(
        source, dump_dir, precision=2, reference_dir=reference_dir if explicit_reference else None
    )
    loader.assert_not_called()


@pytest.mark.parametrize("frequency", ["1day", "1week", "1month", "1quarter", "1year"])
def test_existing_date_only_indicator_times_keep_their_string_contract(tmp_path, frequency):
    source = tmp_path / ("raw/freq=" + frequency + "/market=cn/asset_class=stock/000001SZ.pkl")
    source.parent.mkdir(parents=True)
    source.write_bytes(pickle.dumps([["2026-11-20", 10, 10, 9, 11, 100, 0]]))
    payload = dc._DataCache(source).build_chart_payload(precision=2)
    assert json.loads(payload["candle_data"])[0]["time"] == "2026-11-20"
    macd = json.loads(payload["macd_data"])
    assert macd["stats"][0]["time"] == "2026-11-20"
    assert macd["lines"][0]["values"][0]["time"] == "2026-11-20"


@pytest.mark.parametrize("prune", [False, True])
def test_full_state_update_can_remove_only_uncovered_cn_stock_minute_states(tmp_path, monkeypatch, prune):
    from CLPainter.web.backend.app.cl_state import snapshot
    from CLPainter.web.backend.app.db import base, models
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    database = create_engine("sqlite://")
    base.Base.metadata.create_all(database)
    with Session(database) as session:
        for code, market, asset in [
            ("AAA", "cn", "stock"),
            ("BBB", "cn", "stock"),
            ("ETF", "cn", "fund"),
            ("US", "us", "stock"),
        ]:
            item = models.Instrument(code=code, name=code, display_name=code, market=market, asset_class=asset)
            session.add(item)
            session.flush()
            for frequency in ("1day", "30min"):
                session.add(
                    models.ClStateSnapshot(
                        instrument_id=item.id,
                        frequency=frequency,
                        scope="bi",
                        relative_pivot_position=0,
                        relative_previous_pivot_position=0,
                    )
                )
        session.commit()
    monkeypatch.setattr(base, "engine", database)
    record = {
        "code": "AAA",
        "market": "cn",
        "asset_class": "stock",
        "frequency": "30min",
        "scope": "bi",
        "relative_pivot_position": 0,
        "relative_previous_pivot_position": 0,
    }
    for field in (
        "last_structure_right_type",
        "tail_volume_type",
        "second_point_type",
        "divergence_type",
        "quasi_second_point_type",
        "third_point_type",
        "quasi_third_point_type",
        "second_third_combined_type",
        "macd_water_state",
        "macd_cross_rejection_type",
        "macd_cross_type",
    ):
        record[field] = None
    assert snapshot.persist_snapshots([record], prune_missing_30min=prune) == 0
    with Session(database) as session:
        actual = set(
            session.execute(
                select(models.Instrument.code, models.ClStateSnapshot.frequency).join(
                    models.ClStateSnapshot, models.Instrument.id == models.ClStateSnapshot.instrument_id
                )
            )
        )
    assert (("BBB", "30min") in actual) is not prune
    assert {("AAA", "30min"), ("BBB", "1day"), ("ETF", "30min"), ("US", "30min")} <= actual
    database.dispose()
