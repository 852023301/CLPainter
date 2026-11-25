"""Fetch at most 200 CN trading days of real, unadjusted stock 30-minute bars."""

import argparse
import json
import logging
import pickle
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

WORKSPACE_ROOT = Path(__file__).resolve().parents[5]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from CLPainter.web.backend.app._config.settings import settings
from CLPainter.web.backend.app.data_scope import MAX_30MIN_TRADING_DAYS
from CLPainter.web.backend.app.db.base import engine
from CLPainter.web.backend.app.db.models import Instrument

logger = logging.getLogger(__name__)
FIELDS = {
    "open": "open_dr_30min",
    "close": "close_dr_30min",
    "low": "low_dr_30min",
    "high": "high_dr_30min",
    "volume": "volume_dr_30min",
}
RELATIVE_DIR = Path("freq=30min/market=cn/asset_class=stock")
STOCK_CODE = re.compile(r"^[0-9]{6}(SH|SZ|BJ)$")


def default_end_date(now: datetime | None = None) -> date:
    clock = (now or datetime.now(ZoneInfo("Asia/Shanghai"))).astimezone(ZoneInfo("Asia/Shanghai"))
    return clock.date() if clock.hour >= 16 else clock.date() - timedelta(days=1)


def select_trading_days(
    end_date: date,
    trading_days: int = MAX_30MIN_TRADING_DAYS,
    *,
    calendar_loader=None,
) -> list[date]:
    if not 1 <= trading_days <= MAX_30MIN_TRADING_DAYS:
        raise ValueError(f"trading_days must be between 1 and {MAX_30MIN_TRADING_DAYS}")
    if calendar_loader is None:
        from ddp.util import get_trade_calendar

        calendar_loader = get_trade_calendar
    days = [
        pd.Timestamp(value).date()
        for value in calendar_loader(
            end=end_date.isoformat(),
            length=trading_days,
            out="list",
            secumarket="CN",
        )
    ]
    if not days or days != sorted(set(days)) or any(day > end_date for day in days):
        raise ValueError("Invalid or empty CN trading calendar; refusing to guess missing days")
    return days[-trading_days:]


def load_instrument_info(as_of: date) -> dict:
    with Session(engine) as session:
        stocks = session.scalars(
            select(Instrument).where(
                Instrument.market == "cn",
                Instrument.asset_class == "stock",
                or_(Instrument.list_date.is_(None), Instrument.list_date <= as_of),
                or_(Instrument.delist_date.is_(None), Instrument.delist_date > as_of),
            )
        ).all()
    return {item.code: {"list_date": item.list_date, "price_precision": item.price_precision} for item in stocks}


def prepare_frames(data: dict) -> tuple[dict, dict]:
    if not isinstance(data, dict) or any(name not in data for name in FIELDS.values()):
        raise ValueError("The 30-minute response must contain all five OHLCV fields")
    prepared = {}
    source_codes = {}
    for field in FIELDS.values():
        frame = data[field]
        if not isinstance(frame, pd.DataFrame) or frame.empty or frame.columns.has_duplicates:
            raise ValueError(f"Empty or invalid 30-minute field: {field}")
        index = pd.DatetimeIndex(frame.index)
        if index.tz is not None:
            index = index.tz_convert("Asia/Shanghai").tz_localize(None)
        if index.hasnans or index.has_duplicates or (index == index.normalize()).any():
            raise ValueError(f"Invalid or duplicate intraday timestamps: {field}")
        # Changing index metadata does not copy the full market-sized value array.
        normalized = frame.copy(deep=False)
        normalized.index = index
        prepared[field] = normalized
        for column in frame.columns:
            code = str(column).replace(".", "")
            if STOCK_CODE.fullmatch(code):
                if code in source_codes and source_codes[code] != column:
                    raise ValueError(f"Ambiguous source stock code: {code}")
                source_codes[code] = column
    return prepared, source_codes


def build_rows(data: dict, column: str, info: dict, days: list[date]) -> tuple[list, int]:
    series = [data[field][column].rename(name) for name, field in FIELDS.items() if column in data[field]]
    if len(series) != len(FIELDS):
        raise ValueError(f"Stock column missing from some OHLCV fields: {column}")
    frame = pd.concat(series, axis=1).sort_index()
    listed = pd.Timestamp(info["list_date"]).date() if info.get("list_date") else days[0]
    frame = frame.loc[frame.index.date >= listed]
    frame = frame.loc[np.isin(frame.index.date, days)]
    numbers = frame.to_numpy(dtype=float)
    valid = np.isfinite(numbers).all(axis=1) & (numbers[:, :4] > 0).all(axis=1)
    skipped = int((~valid).sum())
    frame = frame.loc[valid]
    numbers = numbers[valid]
    if len(numbers) and (
        (numbers[:, 4] < 0).any()
        or (numbers[:, 2] > np.minimum(numbers[:, 0], numbers[:, 1])).any()
        or (numbers[:, 3] < np.maximum(numbers[:, 0], numbers[:, 1])).any()
        or (numbers[:, 2] > numbers[:, 3]).any()
    ):
        raise ValueError(f"Invalid OHLC bounds or negative volume: {column}")
    precision = info.get("price_precision")
    if precision is None or not 0 <= precision <= 8:
        raise ValueError(f"Missing or invalid price precision: {column}")
    result = []
    previous_close = None
    for timestamp, values in zip(frame.index, numbers):
        prices = [round(float(value), precision) for value in values[:4]]
        close = prices[1]
        change_pct = 0.0 if previous_close in (None, 0) else (close - previous_close) / previous_close * 100
        result.append([timestamp.strftime("%Y-%m-%d %H:%M:%S"), *prices, float(values[4]), round(change_pct, 6)])
        previous_close = close
    return result, skipped


def update_data(
    config,
    *,
    end_date: date | None = None,
    trading_days: int = MAX_30MIN_TRADING_DAYS,
    fetcher=None,
    calendar_loader=None,
    instruments: dict | None = None,
) -> dict:
    end_date = end_date or default_end_date()
    days = select_trading_days(end_date, trading_days, calendar_loader=calendar_loader)
    instruments = load_instrument_info(end_date) if instruments is None else instruments
    if not instruments or any(not STOCK_CODE.fullmatch(code) for code in instruments):
        raise ValueError("Missing or invalid CN-stock metadata; no outputs were changed")
    if fetcher is None:
        from tdata import fetch_data

        fetcher = fetch_data
    logger.info("Fetching CN stock 30min: %s -> %s (%d trading days)", days[0], days[-1], len(days))
    data, source_codes = prepare_frames(
        fetcher(
            list(FIELDS.values()),
            start_date=days[0].isoformat(),
            end_date=days[-1].isoformat(),
        )
    )
    data_root = Path(config.DATA_DIR)
    data_root.parent.mkdir(parents=True, exist_ok=True)
    output_dir = data_root / RELATIVE_DIR
    report = {
        "saved": 0,
        "empty": 0,
        "rows": 0,
        "skipped_rows": 0,
        "start_date": days[0].isoformat(),
        "end_date": days[-1].isoformat(),
        "trading_days": len(days),
    }
    generated = set()
    # Stage outside DATA_DIR so concurrent recursive exporters cannot consume unfinished files.
    with TemporaryDirectory(prefix=".clpainter-30min-", dir=data_root.parent) as temporary:
        stage = Path(temporary)
        for code, info in sorted(instruments.items()):
            column = source_codes.get(code)
            if column is None:
                if (output_dir / f"{code}.pkl").exists():
                    raise ValueError(f"Previously covered stock missing from response: {code}")
                report["empty"] += 1
                continue
            rows, skipped = build_rows(data, column, info, days)
            report["skipped_rows"] += skipped
            if not rows:
                report["empty"] += 1
                continue
            with (stage / f"{code}.pkl").open("wb") as file:
                pickle.dump(rows, file, protocol=pickle.HIGHEST_PROTOCOL)
            generated.add(code)
            report["saved"] += 1
            report["rows"] += len(rows)
        if not generated:
            raise ValueError("No valid 30-minute bars for any registered stock; previous outputs were preserved")
        output_dir.mkdir(parents=True, exist_ok=True)
        for code in sorted(generated):
            (stage / f"{code}.pkl").replace(output_dir / f"{code}.pkl")
        # A successful real window supersedes obsolete minute files; never delete other frequencies/assets.
        roots = [
            (data_root, ".pkl"),
            (Path(config.CACHE_DUMP_DIR), ".pkl"),
            (Path(config.CACHE_DUMP_DIR).parent / "chart_payload", ".chart.pkl"),
        ]
        for code in instruments.keys() - generated:
            for directory, suffix in roots:
                (directory / RELATIVE_DIR / f"{code}{suffix}").unlink(missing_ok=True)
    logger.info("30-minute ingestion completed: %s", json.dumps(report, ensure_ascii=False))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch real CN-stock 30-minute bars, at most 200 trading days")
    parser.add_argument("--end-date", type=date.fromisoformat, help="Inclusive CN calendar end date (YYYY-MM-DD)")
    parser.add_argument(
        "--trading-days",
        type=int,
        choices=range(1, MAX_30MIN_TRADING_DAYS + 1),
        default=MAX_30MIN_TRADING_DAYS,
        metavar="1..200",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    try:
        update_data(settings, end_date=args.end_date, trading_days=args.trading_days)
    except Exception:
        logger.exception("30-minute ingestion failed; downstream cache/state updates must not run")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
