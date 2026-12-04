"""Volume trend across the three merged bars of the last stroke's right fractal."""

from math import fsum, isfinite
from numbers import Integral, Real
from typing import Any

from ..toolbox.origin_kline import OriginKLine


def _group_volume(bars: list[OriginKLine], start: int, end: int) -> float | None:
    volumes = [getattr(bars[i], "volume", None) for i in range(start, end + 1)]
    try:
        if not all(isinstance(v, Real) and not isinstance(v, bool) and isfinite(v) and v >= 0 for v in volumes):
            return None
        return fsum(volumes)
    except OverflowError:
        return None


def tail_volume_type(cache: Any) -> int | None:
    """末笔右侧分型的成交量：1 放量，2 缩量，0 都不是，None 无法判断。"""
    strokes = cache.bi_list
    fx = getattr(strokes[-1], "right_fx", None) if strokes else None
    if fx is None:
        return None
    starts = getattr(fx, "start_idx_list", None)
    ends = getattr(fx, "end_idx_list", None)
    if not all(isinstance(indices, (list, tuple)) and len(indices) == 3 for indices in (starts, ends)):
        return None

    bars = cache.origin_kline_data
    if not bars:
        return None
    totals = []
    previous_end = None
    for start, end in zip(starts, ends):
        if not all(isinstance(i, Integral) and not isinstance(i, bool) for i in (start, end)):
            return None
        if not 0 <= start <= end < len(bars) or (previous_end is not None and start != previous_end + 1):
            return None
        volume = _group_volume(bars, start, end)
        if volume is None:
            return None
        totals.append(volume)
        previous_end = end

    a, b, c = totals
    if a <= b <= c and a < c:
        return 1
    if a >= b >= c and a > c:
        return 2
    return 0
