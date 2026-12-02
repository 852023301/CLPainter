"""Locate the last drawn stroke's actual directional price extreme (latest occurrence on ties)."""

from math import isfinite
from numbers import Integral, Real
from typing import Any

from ..toolbox.bi import BiBase, BiDirectionType
from ..toolbox.origin_kline import OriginKLine


def finite(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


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
        if not finite(price):
            return None
        # On equal prices, use the occurrence closest to the end of the stroke.
        if (down and price <= best_price) or (not down and price >= best_price):
            best_index, best_price = i, price
    return best_index


def last_stroke_extreme(cache: Any) -> tuple[BiDirectionType, list[OriginKLine], int] | None:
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
    if idx is None:
        return None
    return direction, klines, idx
