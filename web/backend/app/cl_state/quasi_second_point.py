from typing import Any, Optional

import pandas as pd

from CLPainter.web.backend.app.cl_state.positions import relative_pivot_position
from CLPainter.web.backend.app.toolbox.beichi import ChartLike, macd_divergence
from CLPainter.web.backend.app.toolbox.calculate import calculate_macd_indicator


def quasi_second_point_type(cache: Any, macd_data: Optional[ChartLike] = None) -> Optional[int]:
    """返回类二买/类二卖：NULL=无法判断，0=都不是，1=类二买，2=类二卖。

    当前中枢沿用 raw 列表最后一个。A 取组成笔实际极值对应的上升/下降笔，
    同价取最近的一笔；B 紧接 A，C 是当前最后一笔，允许 C.idx >= B.idx + 2。
    ABC 均须属于该中枢且与中枢价格区间重叠，B/C 之间也须有价格交集（含边界接触）。
    背驰复用当前 MACD 比较器。
    """
    strokes = cache.bi_list
    if len(strokes) < 4:
        return None
    pivots = cache.bi_zhongshu_raw_list or []
    if not pivots:
        return 0

    pivot = pivots[-1]
    start = pivot.start_bi_idx
    end = pivot.end_bi_idx
    if not 0 <= start <= end < len(strokes):
        return None
    current = strokes[-1]
    if not start <= current.idx <= end or relative_pivot_position(current, pivot) != 1:
        return 0
    buying = current.is_down()
    if not buying and not current.is_up():
        return None

    members = strokes[start:end + 1]
    extreme = max(stroke.high_price for stroke in members) if buying else min(stroke.low_price for stroke in members)
    anchors = [
        stroke for stroke in members
        if (stroke.is_up() if buying else stroke.is_down())
        and (stroke.high_price if buying else stroke.low_price) == extreme
    ]
    if not anchors:
        return 0
    anchor = max(anchors, key=lambda stroke: stroke.idx)
    reference_index = anchor.idx + 1
    if reference_index > end or current.idx < reference_index + 2:
        return 0
    reference = strokes[reference_index]
    if reference.idx != reference_index:
        return None
    if not (reference.is_down() if buying else reference.is_up()):
        return 0
    if any(relative_pivot_position(stroke, pivot) != 1 for stroke in (anchor, reference)):
        return 0
    if not (current.low_price < reference.low_price if buying else current.high_price > reference.high_price):
        return 0
    if not (current.high_price >= reference.low_price if buying else current.low_price <= reference.high_price):
        return 0

    try:
        if macd_data is None:
            klines = cache.origin_kline_data
            if not klines or current.end_idx >= len(klines):
                return None
            closes = pd.Series([kline.close for kline in klines], index=[kline.trade_datetime for kline in klines])
            macd_data = calculate_macd_indicator(closes)
        diverged = macd_divergence(reference, current, macd_data).diverged
    except (ValueError, TypeError, OverflowError):
        return None
    return (1 if buying else 2) if diverged else 0
