"""Trend divergence of the last stroke, using only the last segment's own two latest pivots."""

from numbers import Integral
from typing import Any

import pandas as pd

from .macd_cache import cached_macd_stats
from .macd_stroke import finite
from ..toolbox.beichi import macd_divergence
from ..toolbox.bi import BiBase
from ..toolbox.calculate import calculate_macd_indicator
from ..toolbox.zhongshu import ZhongShuBase


def _index(value: Any) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool)


def _touches(stroke: BiBase, pivot: ZhongShuBase) -> bool:
    return stroke.low_price <= pivot.high_price and stroke.high_price >= pivot.low_price


def _valid_pivot(pivot: ZhongShuBase) -> bool:
    return (
        pivot.end_bi_idx - pivot.start_bi_idx >= 2
        and finite(pivot.low_price)
        and finite(pivot.high_price)
        and pivot.low_price <= pivot.high_price
    )


def _exit_index(strokes: list[BiBase], pivot: ZhongShuBase) -> int:
    """Decode the cached terminal boundary into a body-exclusive departure index."""
    end = pivot.end_bi_idx
    # A new pivot stores its founding three strokes; the fourth is the exit candidate.
    if end == pivot.start_bi_idx + 2:
        return end + 1
    # An extended pivot ends on the last intersecting stroke (or just before it).
    # A trailing pivot may end on the current stroke with no subsequent bar/stroke yet.
    if end + 1 < len(strokes) and _touches(strokes[end + 1], pivot):
        return end + 1
    return end


def _compare(cache: Any, x: BiBase, a: BiBase, stats: list | None) -> bool | None:
    klines = cache.origin_kline_data
    indices = (x.start_idx, x.end_idx, a.start_idx, a.end_idx)
    if not klines or not all(_index(i) for i in indices):
        return None
    if not 0 <= x.start_idx < x.end_idx < a.start_idx < a.end_idx < len(klines):
        return None
    stop = a.end_idx + 1
    if stats is None:
        stats = cached_macd_stats(cache)
    # Indices always refer to the original K-lines. Retain the full prefix (including EMA warm-up),
    # but do not depend on later bars or on chart display precision.
    bars = stats[:stop] if len(stats) == len(klines) else []
    if not bars or not all(isinstance(row, dict) and {"time", "macd", "macd_raw"} <= row.keys() for row in bars):
        closes = [k.close for k in klines[:stop]]
        if not all(finite(price) for price in closes):
            return None
        bars = calculate_macd_indicator(pd.Series(closes, dtype=float))["stats"]
    try:
        return macd_divergence(x, a, {"stats": bars}).diverged
    except (TypeError, ValueError, OverflowError):
        return None


def divergence_type(cache: Any, *, stats: list | None = None) -> int | None:
    strokes, segments = cache.bi_list, cache.xian_duan_list
    if not strokes or not segments:
        return None
    a, b = strokes[-1], segments[-1]
    first, last = b.start_bi_idx, b.end_bi_idx
    if not (_index(first) and _index(last) and 0 <= first <= last < len(strokes)) or a.idx != len(strokes) - 1:
        return None
    up = a.is_up()
    if up == a.is_down() or b.is_up() == b.is_down():
        return None
    if up != b.is_up() or a.idx != last:
        return 0

    inside = []
    for pivot in cache.bi_zhongshu_in_xianduan_list or []:
        left, right = pivot.start_bi_idx, pivot.end_bi_idx
        if not (_index(left) and _index(right) and 0 <= left <= right < len(strokes)):
            return None
        if first <= left and right <= last:
            inside.append(pivot)
    if len(inside) < 2:
        return 0
    c, d = sorted(inside, key=lambda p: (p.start_bi_idx, p.end_bi_idx))[-2:]
    if c.end_bi_idx >= d.start_bi_idx or not all(_valid_pivot(p) for p in (c, d)):
        return None
    segment = strokes[first : last + 1]
    if any(s.idx != i or not finite(s.start_price) or not finite(s.end_price) for i, s in enumerate(segment, first)):
        return None
    if _exit_index(strokes, d) != a.idx or not _touches(a, d):
        return 0
    if up:
        if a.high_price <= d.high_price or any(s.high_price >= a.high_price for s in segment[:-1]):
            return 0
    elif a.low_price >= d.low_price or any(s.low_price <= a.low_price for s in segment[:-1]):
        return 0

    # A single connector can serve as both C's exit and D's entry. It belongs to neither body.
    gap_start = _exit_index(strokes, c)
    c_body = strokes[c.start_bi_idx : gap_start]
    d_body = strokes[d.start_bi_idx : a.idx]
    if up and max(s.high_price for s in c_body) >= min(s.low_price for s in d_body):
        return 0
    if not up and min(s.low_price for s in c_body) <= max(s.high_price for s in d_body):
        return 0
    for x in reversed(strokes[gap_start : d.start_bi_idx]):
        if x.is_up() == x.is_down():
            return None
        if x.is_up() == up:
            diverged = _compare(cache, x, a, stats)
            if diverged is None:
                return None
            return (1 if up else 2) if diverged else 0
    return 0
