from typing import Any, Optional

import pandas as pd

from CLPainter.web.backend.app.cl_state.positions import relative_pivot_position
from CLPainter.web.backend.app.toolbox.beichi import ChartLike, macd_divergence
from CLPainter.web.backend.app.toolbox.calculate import calculate_macd_indicator
from CLPainter.web.backend.app.toolbox.xianduan import XianDuan


def quasi_second_point_type(cache: Any, macd_data: Optional[ChartLike] = None) -> Optional[int]:
    """返回类二买/类二卖：NULL=无法判断，0=都不是，1=类二买，2=类二卖。

    类二买/类二卖分别回溯最后一条非 fake 下降/上升线段，以其最后一笔 D 为界，
    当前中枢合并未去重的笔中枢与线段内笔中枢候选，取 start_bi_idx > D.idx 的第一个，
    按开始笔索引、结束笔索引排序，不限定来源，也不改选后续中枢。
    A 只从中枢本体选取，进入笔不参与 A 的极值统计；
    同价取最近的一笔；B 紧接 A，C 是当前最后一笔，允许 C.idx >= B.idx + 2。
    ABC 均须属于该中枢且与中枢价格区间重叠，B/C 之间也须有价格交集（含边界接触）。
    B/C 之间所有笔的低点须严格高于类二买 C 的低点，高点须严格低于类二卖 C 的高点；
    C 不能是本体加进入笔范围的实际最低点/最高点，并列极值也不成立。
    进入笔为 start_bi_idx - 1；start_bi_idx=0 时不额外取笔。
    背驰复用当前 MACD 比较器。
    """
    strokes = cache.bi_list
    if len(strokes) < 4:
        return None
    pivots = (cache.bi_zhongshu_raw_list or []) + (cache.bi_zhongshu_in_xianduan_list or [])
    if not pivots:
        return 0

    current = strokes[-1]
    buying = current.is_down()
    if not buying and not current.is_up():
        return None
    segment = next((
        item for item in reversed(cache.xian_duan_list or [])
        if isinstance(item, XianDuan) and (item.is_down() if buying else item.is_up())
    ), None)
    if segment is None or not 0 <= segment.start_bi_idx <= segment.end_bi_idx < len(strokes):
        return None
    departure = strokes[segment.end_bi_idx]
    if departure.idx != segment.end_bi_idx or not (departure.is_down() if buying else departure.is_up()):
        return None
    pivot = min(
        (item for item in pivots if item.start_bi_idx > departure.idx),
        key=lambda item: (item.start_bi_idx, item.end_bi_idx),
        default=None,
    )
    if pivot is None:
        return 0

    start = pivot.start_bi_idx
    end = pivot.end_bi_idx
    if not 0 <= start <= end < len(strokes):
        return None
    if not start <= current.idx <= end or relative_pivot_position(current, pivot) != 1:
        return 0

    body_members = strokes[start:end + 1]
    extreme_members = strokes[max(0, start - 1):end + 1]
    extreme = (
        max(stroke.high_price for stroke in body_members)
        if buying else min(stroke.low_price for stroke in body_members)
    )
    anchors = [
        stroke for stroke in body_members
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

    intermediate = strokes[reference_index + 1:current.idx]
    if buying:
        if any(stroke.low_price <= current.low_price for stroke in intermediate):
            return 0
        if current.low_price <= min(stroke.low_price for stroke in extreme_members):
            return 0
    else:
        if any(stroke.high_price >= current.high_price for stroke in intermediate):
            return 0
        if current.high_price >= max(stroke.high_price for stroke in extreme_members):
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
