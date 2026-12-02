"""DIFF/DEA cross events from the last stroke's price extreme through the latest original bar."""

from typing import Any

import pandas as pd

from .macd_cache import cached_macd_stats
from .macd_stroke import finite, last_stroke_extreme
from ..toolbox.bi import BiDirectionType
from ..toolbox.calculate import calculate_macd_indicator


def macd_cross_type(cache: Any, *, stats: list | None = None) -> int | None:
    extent = last_stroke_extreme(cache)
    if extent is None:
        return None
    direction, bars, idx = extent
    # Timestamp a cross on its second bar. The bar before the extreme is a reference only.
    start = max(0, idx - 1)
    if len(bars) - start < 2:
        return None
    if stats is None:
        stats = cached_macd_stats(cache)
    window = stats[start:] if len(stats) == len(bars) else []
    if not window or not all(isinstance(row, dict) and "macd_raw" in row for row in window):
        closes = [bar.close for bar in bars]
        if not all(finite(price) for price in closes):
            return None
        window = calculate_macd_indicator(pd.Series(closes, dtype=float))["stats"][start:]
    elif not all(finite(bar.close) for bar in bars[start:]):
        return None

    # The unrounded MACD histogram is 2 * (DIFF - DEA); its sign gives the exact line ordering.
    h = [row["macd_raw"] for row in window]
    if not all(finite(value) for value in h):
        return None
    pairs = zip(h, h[1:])
    if direction == BiDirectionType.DOWN:
        return 1 if any(prev <= 0 < cur for prev, cur in pairs) else 0
    return 2 if any(prev >= 0 > cur for prev, cur in pairs) else 0
