"""MACD cross rejection on the four most recent closed original bars, independent of strokes."""

from datetime import date, datetime, time, timedelta
from functools import lru_cache
import logging
from math import isfinite
from numbers import Real
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from .macd_cache import cached_macd_stats
from ..toolbox.calculate import calculate_macd_indicator

_CN = ZoneInfo("Asia/Shanghai")
_AGGREGATES = {"1week", "1month", "1quarter", "1year"}
_MINUTES = {"1min", "5min", "15min", "30min", "60min", "120min", "240min"}
_FREQUENCIES = _MINUTES | _AGGREGATES | {"1day"}
_NEAR_RATIO = 0.30


@lru_cache(maxsize=512)
def _next_session(day: date) -> date | None:
    # Workers see many symbols with the same source date. Never guess a holiday from weekdays alone.
    try:
        from ..screener.history import next_trade_day

        return next_trade_day(day)
    except (ImportError, OSError, ValueError) as error:
        logging.getLogger(__name__).warning("Cannot confirm CN period end for %s: %s", day, error)
        return None


def _closed_end(bars: list, frequency: str, as_of: datetime) -> int | None:
    cutoff = as_of.astimezone(_CN)
    for end in range(len(bars), 3, -1):
        stamp = getattr(bars[end - 1], "trade_datetime", None)
        if not isinstance(stamp, datetime) or pd.isna(stamp):
            return None
        stamp = stamp.replace(tzinfo=_CN) if stamp.tzinfo is None else stamp.astimezone(_CN)
        close_time = stamp if frequency in _MINUTES else datetime.combine(stamp.date(), time(15), _CN)
        if close_time > cutoff:
            if frequency in _AGGREGATES and stamp.date() == cutoff.date():
                return end - 1  # This period is already trading; the preceding one has ended.
            continue
        if frequency in _AGGREGATES:
            from ..screener.history import is_period_end

            # Aggregation labels the trailing candle with its last available trading day, not its period end.
            if is_period_end(stamp.date(), stamp.date() + timedelta(days=1), frequency):
                return end  # Even the next calendar day is in a later period.
            following = _next_session(stamp.date())
            if following is None:
                return None
            if not is_period_end(stamp.date(), following, frequency):
                return end - 1
        return end
    return None


def _finite(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def macd_cross_rejection_type(
    cache: Any, *, frequency: str, market: str = "cn", as_of: datetime | None = None, stats: list | None = None,
) -> int | None:
    """1: reject a bearish cross; 2: reject a bullish cross; 0: neither; None: unknown."""
    if market != "cn" or frequency not in _FREQUENCIES:
        return None
    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("as_of must have a timezone")
    bars = cache.origin_kline_data
    if not bars or len(bars) < 4:
        return None
    end = _closed_end(bars, frequency, as_of or datetime.now(_CN))
    if end is None or end < 4 or not all(_finite(k.close) for k in bars[end - 4:end]):
        return None

    if stats is None:
        stats = cached_macd_stats(cache)
    window = stats[end - 4:end] if len(stats) == len(bars) else []
    if not window or not all(isinstance(row, dict) and "macd_raw" in row for row in window):
        # Legacy chart data may only contain rounded values. Use all closes up to D to initialize both EMAs.
        closes = [k.close for k in bars[:end]]
        if not all(_finite(c) for c in closes):
            return None
        window = calculate_macd_indicator(pd.Series(closes, dtype=float))["stats"][-4:]
    histogram = [row["macd_raw"] for row in window]
    if not all(_finite(x) for x in histogram):
        return None
    a, b, c, d = histogram
    if a > b > c >= 0 and c <= _NEAR_RATIO * a and d > c:
        return 1
    if a < b < c <= 0 and c >= _NEAR_RATIO * a and d < c:
        return 2
    return 0
