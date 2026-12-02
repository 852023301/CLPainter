"""Persistent MACD water state from the last stroke's directional price extreme to the latest bar."""

from typing import Any

import pandas as pd

from .macd_cache import cached_macd_stats
from .macd_stroke import finite as _finite, last_stroke_extreme
from ..toolbox.bi import BiDirectionType
from ..toolbox.calculate import calculate_macd_indicator


_WATER_LEVEL = -0.03


def _classify(direction: BiDirectionType, macd: float | None, diff: float | None) -> int | None:
    if not _finite(macd) or not _finite(diff):
        return None
    if direction == BiDirectionType.DOWN and (macd >= _WATER_LEVEL or diff >= _WATER_LEVEL):
        return 1
    if direction == BiDirectionType.UP and macd < _WATER_LEVEL and diff < _WATER_LEVEL:
        return 2
    return 0


def macd_water_state(cache: Any, *, stats: list | None = None) -> int | None:
    """从末笔的实际价格极值到最新原始 K 线（含首尾），逐根判断 MACD 水位。"""
    extent = last_stroke_extreme(cache)
    if extent is None:
        return None
    direction, klines, idx = extent

    # Complete dumps already contain the MACD chart for these same original K-lines.
    if stats is None:
        stats = cached_macd_stats(cache)
    window = stats[idx:] if len(stats) == len(klines) else []
    if not window or not all(isinstance(bar, dict) and "macd_raw" in bar and "dif_raw" in bar for bar in window):
        # Rebuild legacy/incomplete caches using full EMA history, not just the evaluation window.
        values = [bar.close for bar in klines]
        if not all(_finite(value) for value in values):
            return None
        window = calculate_macd_indicator(pd.Series(values, dtype=float))["stats"][idx:]
    elif not all(_finite(bar.close) for bar in klines[idx:]):
        return None

    result = 1 if direction == BiDirectionType.DOWN else 2
    for bar in window:
        state = _classify(direction, bar["macd_raw"], bar["dif_raw"])
        if state is None:
            return None
        if state == 0:
            # A single miss disqualifies the window; still check subsequent bars for invalid data.
            result = 0
    return result
