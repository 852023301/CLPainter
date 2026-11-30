"""Unrounded MACD histogram and DIFF at the last stroke's directional price extreme."""

import json
from math import isfinite
from numbers import Integral, Real
from typing import Any

import pandas as pd

from ..toolbox.bi import BiBase, BiDirectionType
from ..toolbox.calculate import calculate_macd_indicator
from ..toolbox.origin_kline import OriginKLine


_WATER_LEVEL = -0.03


def _finite(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _classify(direction: BiDirectionType, macd: float | None, diff: float | None) -> int | None:
    if not _finite(macd) or not _finite(diff):
        return None
    if direction == BiDirectionType.DOWN and (macd >= _WATER_LEVEL or diff >= _WATER_LEVEL):
        return 1
    if direction == BiDirectionType.UP and macd < _WATER_LEVEL and diff < _WATER_LEVEL:
        return 2
    return 0


def _price_extreme_index(stroke: BiBase, klines: list[OriginKLine]) -> int | None:
    start, end = stroke.start_idx, stroke.end_idx
    if not all(isinstance(i, Integral) and not isinstance(i, bool) for i in (start, end)):
        return None
    if not 0 <= start < end < len(klines):
        return None
    down = stroke.is_down()
    best_price = float("inf") if down else -float("inf")
    best_index = start
    for i in range(start, end + 1):
        price = klines[i].low if down else klines[i].high
        if not _finite(price):
            return None
        # On equal prices, use the occurrence closest to the end of the stroke.
        if (down and price <= best_price) or (not down and price >= best_price):
            best_index, best_price = i, price
    return best_index


def macd_water_state(cache: Any) -> int | None:
    """下降笔取笔内最低价、上升笔取笔内最高价所在的原始 K 线。"""
    strokes = cache.bi_list
    if not strokes:
        return None
    stroke = strokes[-1]
    direction = stroke.bi_type
    if direction not in (BiDirectionType.DOWN, BiDirectionType.UP):
        return None
    klines = cache.origin_kline_data
    if not klines:
        return None
    idx = _price_extreme_index(stroke, klines)
    if idx is None or not _finite(klines[idx].close):
        return None

    # Complete dumps already contain the MACD chart for these same original K-lines.
    cached = (getattr(cache, "_chart_payload", None) or {}).get("macd_data")
    if isinstance(cached, str):
        try:
            cached = json.loads(cached)
        except json.JSONDecodeError:
            cached = None
    stats = cached.get("stats") if isinstance(cached, dict) else None
    if isinstance(stats, list) and len(stats) == len(klines):
        extreme_bar = stats[idx]
        if isinstance(extreme_bar, dict) and "macd_raw" in extreme_bar and "dif_raw" in extreme_bar:
            return _classify(direction, extreme_bar["macd_raw"], extreme_bar["dif_raw"])

    # EMA needs the close history up to this price extreme, including bars before the stroke.
    values = [bar.close for bar in klines[:idx + 1]]
    if not all(_finite(value) for value in values):
        return None
    closes = pd.Series(values, dtype=float)
    extreme_bar = calculate_macd_indicator(closes)["stats"][-1]
    return _classify(direction, extreme_bar["macd_raw"], extreme_bar["dif_raw"])
