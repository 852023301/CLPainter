from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
import pandas as pd
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from CLPainter.web.backend.app.cl_state import build_snapshot_record, persist_snapshots
from CLPainter.web.backend.app.cl_state import macd_cross_rejection as mod
from CLPainter.web.backend.app.db import base, models


CN = ZoneInfo("Asia/Shanghai")
CUTOFF = datetime(2026, 11, 30, 16, tzinfo=CN)
FIELD = "macd_cross_rejection_type"


def cache(values, dates=None, closes=None):
    if dates is None:
        dates = pd.bdate_range(end="2026-11-30", periods=len(values))
    if closes is None:
        closes = [10.] * len(values)
    bars = [SimpleNamespace(close=c, trade_datetime=pd.Timestamp(day)) for c, day in zip(closes, dates, strict=True)]
    stats = [{"macd_raw": v, "macd": round(v, 2) if type(v) is float else 0} for v in values]
    return SimpleNamespace(origin_kline_data=bars, bi_list=[], xian_duan_list=[],
                           _chart_payload={"macd_data": json.dumps({"stats": stats})})


def state(data, frequency="1day", cutoff=CUTOFF):
    return mod.macd_cross_rejection_type(data, frequency=frequency, market="cn", as_of=cutoff)


@pytest.mark.parametrize("sign,hit", [(1, 1), (-1, 2)])
@pytest.mark.parametrize("values,expected", [
    ([.20, .12, .04, .07], True), ([1., .5, .3, .31], True), ([1., .5, 0., .1], True),
    ([1., .5, .30001, .4], False), ([1., 1., .2, .3], False), ([1., .2, .2, .3], False),
    ([1., .5, .2, .2], False), ([1., .5, .2, .1], False), ([1., .5, -.001, .2], False),
    ([.2, .12, .04, .07, .09], False), ([.001, .0005, .0001, .0002], True),
])
def test_four_bar_event_and_its_mirror(values, expected, sign, hit):
    assert state(cache([sign * x for x in values])) == (hit if expected else 0)


@pytest.mark.parametrize("values", [[], [1., .5, .1], [1., None, .1, .2], [1., .5, float("nan"), .2],
                                     [1., .5, .1, float("inf")], [True, .5, .1, .2]])
def test_short_or_invalid_is_unknown(values):
    assert state(cache(values)) is None


def test_invalid_close_is_not_a_negative_signal():
    assert state(cache([1., .5, .2, .3], closes=[10, None, 10, 11])) is None


@pytest.mark.parametrize("legacy", [None, {"stats": [{"macd": 0.0}] * 7}, "broken-json"])
def test_recompute_with_full_close_history_not_rounded_display(legacy):
    closes = [10, 11, 12, 12, 11.5, 9.1, 12]
    data = cache([0] * len(closes), closes=closes)
    data._chart_payload = {"macd_data": legacy}
    assert state(data) == 1
    data.origin_kline_data = [SimpleNamespace(close=30-k.close, trade_datetime=k.trade_datetime)
                              for k in data.origin_kline_data]
    assert state(data) == 2


def test_intraday_only_the_latest_closed_bar_can_confirm():
    data = cache([1., .5, .2, .3, -.8], pd.date_range("2026-11-30 09:30", periods=5, freq="30min"))
    assert state(data, "30min", CUTOFF.replace(hour=11, minute=10)) == 1
    assert state(data, "30min", CUTOFF.replace(hour=11, minute=30)) == 0
    data = cache([1., .5, .2, .3, -.8])
    assert state(data, cutoff=CUTOFF.replace(hour=14, minute=59)) == 1
    assert state(data, cutoff=CUTOFF.replace(hour=15)) == 0


@pytest.mark.parametrize("frequency,dates,next_day", [
    ("1week", ["2026-10-30","2026-11-06","2026-11-13","2026-11-20","2026-11-23"], "2026-11-24"),
    ("1month", ["2026-07-31","2026-08-31","2026-09-30","2026-10-30","2026-11-23"], "2026-11-24"),
    ("1quarter", ["2025-12-31","2026-03-31","2026-06-30","2026-09-30","2026-11-23"], "2026-11-24"),
    ("1year", ["2022-12-30","2023-12-29","2024-12-31","2025-12-31","2026-11-23"], "2026-11-24"),
])
def test_partial_aggregate_does_not_consume_signal(monkeypatch, frequency, dates, next_day):
    monkeypatch.setattr(mod, "_next_session", lambda _: pd.Timestamp(next_day).date())
    data = cache([1., .5, .2, .3, None], dates)
    assert state(data, frequency) == 1


def test_holiday_shortened_week_and_calendar_failure(monkeypatch):
    data = cache([1., .5, .2, .3], ["2026-09-11","2026-09-18","2026-09-25","2026-09-30"])
    monkeypatch.setattr(mod, "_next_session", lambda _: pd.Timestamp("2026-10-09").date())
    assert state(data, "1week") == 1
    monkeypatch.setattr(mod, "_next_session", lambda _: None)
    assert state(data, "1week") is None


def test_calendar_month_end_and_exact_four_with_unfinished_tail(monkeypatch):
    def unexpected(_):
        pytest.fail("No calendar lookup is needed when the next natural day is already next month")

    monkeypatch.setattr(mod, "_next_session", unexpected)
    dates = ["2026-08-31", "2026-09-30", "2026-10-30", "2026-11-30"]
    data = cache([1., .5, .2, .3], dates)
    assert state(data, "1month", CUTOFF.replace(hour=14)) is None
    assert state(data, "1month") == 1


def test_snapshot_insert_update_clear_and_migration(tmp_path, monkeypatch):
    db = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    monkeypatch.setattr(base, "engine", db)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    previous = "d41f67b029ac"
    command.upgrade(cfg, previous)
    with db.begin() as c:
        c.exec_driver_sql("INSERT INTO instrument(id,market,asset_class,code,name,display_name,price_precision) "
                          "VALUES (1,'cn','stock','A','A','A',2)")
        c.exec_driver_sql("INSERT INTO cl_state_snapshot(instrument_id,frequency,scope,second_point_type) "
                          "VALUES (1,'1week','bi',1)")
    command.upgrade(cfg, "head")
    with db.begin() as c:
        assert c.exec_driver_sql(f"SELECT {FIELD} FROM cl_state_snapshot").one() == (None,)
        token = c.exec_driver_sql("SELECT token FROM screener_revision").scalar_one()
        c.exec_driver_sql(f"UPDATE cl_state_snapshot SET {FIELD}=2")
        assert c.exec_driver_sql("SELECT token FROM screener_revision").scalar_one() != token
        with pytest.raises(IntegrityError):
            c.exec_driver_sql(f"UPDATE cl_state_snapshot SET {FIELD}=3")
    for sign, expected in [(1, 1), (-1, 2), (0, 0), (None, None)]:
        data = cache([sign*x for x in [1., .5, .2, .3]] if sign is not None else [])
        rec = build_snapshot_record(data, code="A", market="cn", asset_class="stock", frequency="1day", as_of=CUTOFF)
        assert rec[FIELD] == expected and persist_snapshots([rec]) == 0
        with Session(db) as session:
            assert session.execute(select(models.ClStateSnapshot.macd_cross_rejection_type).where(
                models.ClStateSnapshot.frequency == "1day")).one() == (expected,)
    command.downgrade(cfg, previous)
    assert FIELD not in {c['name'] for c in inspect(db).get_columns("cl_state_snapshot")}
    with db.begin() as c:
        assert c.exec_driver_sql("SELECT second_point_type FROM cl_state_snapshot WHERE frequency='1week'").one() == (1,)
        token = c.exec_driver_sql("SELECT token FROM screener_revision").scalar_one()
        c.exec_driver_sql("UPDATE cl_state_snapshot SET macd_water_state=1")
        assert c.exec_driver_sql("SELECT token FROM screener_revision").scalar_one() != token
    db.dispose()
