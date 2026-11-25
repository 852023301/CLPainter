"""CN-stock minute ingestion uses real frames/files and injected external boundaries."""

import pickle
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from CLPainter.web.backend.scripts.data_ingestion import data_from_tdata_30min as minute

FIELDS = {
    "open": "open_dr_30min",
    "close": "close_dr_30min",
    "low": "low_dr_30min",
    "high": "high_dr_30min",
    "volume": "volume_dr_30min",
}


def frames(times=None, codes=("000001.SZ",)):
    times = pd.DatetimeIndex(times if times is not None else ["2026-11-20 10:00", "2026-11-20 10:30"])
    values = {"open": 10.0, "close": 10.1, "low": 9.9, "high": 10.2, "volume": 1234.5}
    return {field: pd.DataFrame(values[name], index=times, columns=list(codes)) for name, field in FIELDS.items()}


def config(tmp_path):
    return SimpleNamespace(DATA_DIR=tmp_path / "pv_data", CACHE_DUMP_DIR=tmp_path / "dump/curated")


def instruments(*codes):
    return {code: {"list_date": "2000-01-01", "price_precision": 2} for code in (codes or ("000001SZ",))}


def calendar(**kwargs):
    assert kwargs == {"end": "2026-11-20", "length": 200, "out": "list", "secumarket": "CN"}
    return ["2026-11-19", "2026-11-20"]


def run(tmp_path, data=None, **kwargs):
    calls = []

    def fetcher(names, **options):
        calls.append((names, options))
        return frames() if data is None else data

    report = minute.update_data(
        config(tmp_path),
        end_date=date(2026, 11, 20),
        fetcher=fetcher,
        calendar_loader=calendar,
        instruments=instruments(),
        **kwargs,
    )
    return report, calls


def test_window_caps_to_200_market_days_and_does_not_pad_short_calendars():
    days = pd.bdate_range("2025-01-01", periods=250).date.tolist()
    result = minute.select_trading_days(days[-1], calendar_loader=lambda **_: days)
    assert result == days[-200:]
    assert minute.select_trading_days(days[-1], calendar_loader=lambda **_: days[-2:]) == days[-2:]


@pytest.mark.parametrize("length", [0, -1, 201, 1000])
def test_cannot_request_more_than_200_days(length):
    with pytest.raises(ValueError):
        minute.select_trading_days(date(2026, 11, 20), trading_days=length, calendar_loader=lambda **_: [])


@pytest.mark.parametrize("days", [[], ["2026-11-20", "2026-11-19"], ["2026-11-20"] * 2, ["2026-11-23"]])
def test_invalid_calendar_is_not_guessed(days):
    with pytest.raises(ValueError):
        minute.select_trading_days(date(2026, 11, 20), calendar_loader=lambda **_: days)


def test_one_fetch_produces_standard_pickle_and_exact_field_mapping(tmp_path):
    report, calls = run(tmp_path)
    assert calls == [(list(FIELDS.values()), {"start_date": "2026-11-19", "end_date": "2026-11-20"})]
    output = config(tmp_path).DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    rows = pickle.loads(output.read_bytes())
    assert rows == [
        ["2026-11-20 10:00:00", 10.0, 10.1, 9.9, 10.2, 1234.5, 0.0],
        ["2026-11-20 10:30:00", 10.0, 10.1, 9.9, 10.2, 1234.5, 0.0],
    ]
    assert report["saved"] == 1 and report["rows"] == 2
    assert len(list(config(tmp_path).DATA_DIR.rglob("*.pkl"))) == 1


def test_source_axes_align_and_timezone_is_normalized_without_losing_intraday_time(tmp_path):
    data = frames(["2026-11-20 02:00Z", "2026-11-20 02:30Z"], codes=("000002.SZ", "000001.SZ"))
    data["close_dr_30min"].loc[data["close_dr_30min"].index[-1], "000001.SZ"] = 10.2
    data["close_dr_30min"] = data["close_dr_30min"].iloc[::-1, ::-1]
    run(tmp_path, data)
    output = config(tmp_path).DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    rows = pickle.loads(output.read_bytes())
    assert [row[0] for row in rows] == ["2026-11-20 10:00:00", "2026-11-20 10:30:00"]
    assert rows[-1][2] == 10.2 and rows[-1][-1] == 0.990099


def test_missing_bars_and_volume_are_not_filled_or_forward_filled(tmp_path):
    data = frames(["2026-11-19 15:00", "2026-11-20 10:00", "2026-11-20 10:30", "2026-11-20 11:00"])
    for field in FIELDS.values():
        data[field].iloc[1, 0] = np.nan
    data["volume_dr_30min"].iloc[2, 0] = np.nan
    data["volume_dr_30min"].iloc[3, 0] = 0.0
    run(tmp_path, data)
    output = config(tmp_path).DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    rows = pickle.loads(output.read_bytes())
    assert [row[0] for row in rows] == ["2026-11-19 15:00:00", "2026-11-20 11:00:00"]
    assert rows[-1][5] == 0.0


def test_listing_date_and_market_window_clip_without_generating_fake_rows(tmp_path):
    data = frames(["2026-11-18 15:00", "2026-11-19 15:00", "2026-11-20 10:00", "2026-11-23 10:00"])
    info = instruments()
    info["000001SZ"]["list_date"] = "2026-11-20"
    minute.update_data(
        config(tmp_path),
        end_date=date(2026, 11, 20),
        fetcher=lambda *_args, **_kwargs: data,
        calendar_loader=calendar,
        instruments=info,
    )
    output = config(tmp_path).DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    assert [row[0] for row in pickle.loads(output.read_bytes())] == ["2026-11-20 10:00:00"]


@pytest.mark.parametrize("bad", ["missing_field", "duplicate_time", "bad_ohlc", "negative_volume", "empty_response"])
def test_failed_batch_preserves_existing_raw_and_derived_files(tmp_path, bad):
    cfg = config(tmp_path)
    relative = "freq=30min/market=cn/asset_class=stock/000001SZ"
    paths = [
        cfg.DATA_DIR / (relative + ".pkl"),
        cfg.CACHE_DUMP_DIR / (relative + ".pkl"),
        cfg.CACHE_DUMP_DIR.parent / "chart_payload" / (relative + ".chart.pkl"),
    ]
    for output in paths:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"accepted previous data")
    data = frames()
    if bad == "missing_field":
        data.pop("high_dr_30min")
    elif bad == "duplicate_time":
        data["open_dr_30min"].index = [data["open_dr_30min"].index[0]] * 2
    elif bad == "bad_ohlc":
        data["high_dr_30min"].iloc[0, 0] = 9.0
    elif bad == "negative_volume":
        data["volume_dr_30min"].iloc[0, 0] = -1.0
    else:
        data = {}
    with pytest.raises((ValueError, KeyError)):
        run(tmp_path, data)
    assert all(output.read_bytes() == b"accepted previous data" for output in paths)


def test_successful_no_coverage_removes_only_obsolete_minute_outputs(tmp_path):
    cfg = config(tmp_path)
    data = frames(codes=("000001.SZ", "000002.SZ"))
    for frame in data.values():
        frame["000002.SZ"] = np.nan
    obsolete = []
    for directory, suffix in [
        (cfg.DATA_DIR, ".pkl"),
        (cfg.CACHE_DUMP_DIR, ".pkl"),
        (cfg.CACHE_DUMP_DIR.parent / "chart_payload", ".chart.pkl"),
    ]:
        output = directory / ("freq=30min/market=cn/asset_class=stock/000002SZ" + suffix)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"outside current window")
        obsolete.append(output)
    control = cfg.DATA_DIR / "freq=1day/market=cn/asset_class=stock/000002SZ.pkl"
    control.parent.mkdir(parents=True)
    control.write_bytes(b"daily untouched")
    info = instruments("000001SZ", "000002SZ", "000003SZ")
    report = minute.update_data(
        cfg,
        end_date=date(2026, 11, 20),
        fetcher=lambda *_args, **_kwargs: data,
        calendar_loader=calendar,
        instruments=info,
    )
    assert report["saved"] == 1 and report["empty"] == 2
    assert all(not output.exists() for output in obsolete)
    assert control.read_bytes() == b"daily untouched"
    assert not list(cfg.DATA_DIR.rglob("000003SZ.pkl"))


def test_metadata_load_is_cn_stock_only_and_filters_listing_dates(tmp_path, monkeypatch):
    from CLPainter.web.backend.app.db import base, models
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    database = create_engine("sqlite://")
    base.Base.metadata.create_all(database)
    with Session(database) as session:
        for code, market, asset, listed, delisted in [
            ("000001SZ", "cn", "stock", date(2000, 1, 1), None),
            ("000002SZ", "cn", "stock", date(2026, 11, 21), None),
            ("000003SZ", "cn", "stock", date(2000, 1, 1), date(2026, 11, 20)),
            ("510300SH", "cn", "fund", date(2000, 1, 1), None),
            ("000001SH", "cn", "index", date(2000, 1, 1), None),
            ("AAPL", "us", "stock", date(2000, 1, 1), None),
        ]:
            session.add(
                models.Instrument(
                    code=code,
                    name=code,
                    display_name=code,
                    market=market,
                    asset_class=asset,
                    list_date=listed,
                    delist_date=delisted,
                    price_precision=2,
                )
            )
        session.commit()
    monkeypatch.setattr(minute, "engine", database)
    assert set(minute.load_instrument_info(date(2026, 11, 20))) == {"000001SZ"}
    database.dispose()


@pytest.mark.parametrize(
    "hour,expected", [(0, "2026-11-19"), (15, "2026-11-19"), (16, "2026-11-20"), (23, "2026-11-20")]
)
def test_default_end_uses_completed_day_before_post_close(hour, expected):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    assert (
        minute.default_end_date(datetime(2026, 11, 20, hour, tzinfo=ZoneInfo("Asia/Shanghai"))).isoformat() == expected
    )


def test_output_itself_is_capped_to_200_real_market_days(tmp_path):
    days = pd.bdate_range("2025-01-01", periods=220)
    data = frames(days + pd.Timedelta(hours=10))
    cfg = config(tmp_path)
    minute.update_data(
        cfg,
        end_date=days[-1].date(),
        fetcher=lambda *_args, **_kwargs: data,
        calendar_loader=lambda **_: days.date.tolist(),
        instruments=instruments(),
    )
    output = cfg.DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    rows = pickle.loads(output.read_bytes())
    assert len(rows) == 200
    assert rows[0][0] == str(days[-200] + pd.Timedelta(hours=10))
    assert rows[-1][0] == str(days[-1] + pd.Timedelta(hours=10))


def test_bad_second_stock_cannot_publish_the_first_staged_stock(tmp_path):
    cfg = config(tmp_path)
    output = cfg.DATA_DIR / "freq=30min/market=cn/asset_class=stock/000001SZ.pkl"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"accepted first stock")
    data = frames(codes=("000001.SZ", "000002.SZ"))
    data["high_dr_30min"]["000002.SZ"] = 1.0
    with pytest.raises(ValueError):
        minute.update_data(
            cfg,
            end_date=date(2026, 11, 20),
            fetcher=lambda *_args, **_kwargs: data,
            calendar_loader=calendar,
            instruments=instruments("000001SZ", "000002SZ"),
        )
    assert output.read_bytes() == b"accepted first stock"
    assert not output.with_name("000002SZ.pkl").exists()
