import importlib
import logging
import os
import pickle
import re
import json
import math
import sys
import types
from pathlib import Path
from typing import List
from datetime import timezone

import pandas as pd

from CLPainter.web.backend.app._config.settings import settings
from CLPainter.web.backend.app.toolbox.bi import generate_bi, Bi, BiBase
from CLPainter.web.backend.app.toolbox.fenxing import generate_fenxing, FenXing
from CLPainter.web.backend.app.toolbox.tezhengxulie import EqualExtremeGroups, generate_te_zheng_xu_lie, TeZhengXuLie
from CLPainter.web.backend.app.toolbox.equal_extreme_seams import resolve_equal_extreme_seams
from CLPainter.web.backend.app.toolbox.xianduan import (
    generate_xian_duan,
    generate_xian_duan_with_repair_loop,
    FakeXianDuanFirst,
    promote_secondary_fakes,
    reconcile_first_segments,
    XianDuan,
    XianDuanBase,
)
from CLPainter.web.backend.app.toolbox.segment_roles import finalize_segment_roles, prepend_missing_first
from CLPainter.web.backend.app.toolbox.confirmed_splits import (
    apply_confirmed_splits,
)
from CLPainter.web.backend.app.toolbox.legal_splits import (
    search_legal_splits,
)
from CLPainter.web.backend.app.toolbox.merged_kline import generate_merge_klines, find_top_bottom, MergedKLine
from CLPainter.web.backend.app.toolbox.origin_kline import OriginKLine, generate_origin_klines
from CLPainter.web.backend.app.toolbox.zhongshu import ZhongShuBase, generate_zhongshu_from_bi, \
    generate_zhongshu_in_xianduan_from_bi, remove_bi_zhongshu_duplicates
from CLPainter.web.backend.app.toolbox.xianduan_zhongshu import (
    XianDuanZhongShu,
    generate_xianduan_zhongshu_another,
    generate_zhongshu_from_xianduan,
)
from CLPainter.web.backend.app.toolbox.xianduan_tezhengxulie import (
    XianduanTeZhengXuLie,
    generate_xianduan_tezheng_xu_lie,
)
from CLPainter.web.backend.app.toolbox.gap import Gap
from CLPainter.web.backend.app.toolbox.calculate import (
    calculate_boll_list,
    calculate_macd_indicator,
    calculate_ma_colors,
    calculate_ma_list,
    calculate_rsi_list,
)


logger = logging.getLogger(__name__)

DEFAULT_MA_PERIODS = [5, 8, 10, 13, 21, 34, 55, 60, 89, 120, 144, 233, 250]
INDICATOR_PARAMS = {
    "ma": {"periods": DEFAULT_MA_PERIODS},
    "boll": {"n": 26, "k": 2},
    "rsi": {"periods": [6, 12, 24]},
    "macd": {"short": 12, "long": 26, "mid": 9},
}
DEFAULT_MARKET_DIR = "market=cn"
DEFAULT_ASSET_CLASS_DIR = "asset_class=stock"
CHART_PAYLOAD_DIR = Path(settings.CACHE_DUMP_DIR).parent / "chart_payload"
SUPPORTED_CHART_FREQUENCIES = {
    "freq=1day": "日K",
    "freq=1week": "周K",
    "freq=1month": "月K",
    "freq=1quarter": "季K",
    "freq=1year": "年K",
    "freq=1min": "1分",
    "freq=5min": "5分",
    "freq=15min": "15分",
    "freq=30min": "30分",
    "freq=60min": "60分",
    "freq=120min": "120分",
    "freq=240min": "240分",
}


def _chart_time(value):
    """将日内时间转为UTC秒，日级时间保持字符串格式。"""
    if value == value.normalize():
        return value.strftime("%Y-%m-%d")
    return int(value.replace(tzinfo=timezone.utc).timestamp())


def _numeric_chart_times(value: object) -> object:
    """Keep intraday indicator timestamps the same numeric type as their candles."""
    if isinstance(value, list):
        return [_numeric_chart_times(item) for item in value]
    if isinstance(value, dict):
        return {
            key: int(item) if key == "time" and isinstance(item, str) and item.isdecimal()
            else _numeric_chart_times(item)
            for key, item in value.items()
        }
    return value


def _instrument_precision(symbol: str, market_dir: str, asset_class_dir: str) -> int:
    """优先从Instrument读取精度，缺失元数据时保留旧默认值。"""
    from CLPainter.web.backend.app.db.base import engine
    from CLPainter.web.backend.app.db.models import Instrument
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    market = market_dir.removeprefix("market=")
    asset_class = asset_class_dir.removeprefix("asset_class=")
    with Session(engine) as session:
        precision = session.scalar(
            select(Instrument.price_precision).where(
                Instrument.code == symbol,
                Instrument.market == market,
                Instrument.asset_class == asset_class,
            )
        )
    return 2 if precision is None else int(precision)


def _source_identity(
    source_file: Path,
    frequency: str | None,
    market_dir: str,
    asset_class_dir: str,
) -> tuple[str, str, str]:
    """使用源文件目录识别数据身份，避免单标的导出时误传默认身份。"""
    frequency = frequency or source_file.parent.parent.parent.name
    market_dir = (
        market_dir
        if market_dir != DEFAULT_MARKET_DIR
        else source_file.parent.parent.name
    )
    asset_class_dir = (
        asset_class_dir
        if asset_class_dir != DEFAULT_ASSET_CLASS_DIR
        else source_file.parent.name
    )
    return frequency, market_dir, asset_class_dir


def load_raw_data(data_file=None) -> List[List]:
    """
    加载原始K线数据

    Returns:
        原始K线数据列表
    """
    # 优先使用配置类中的路径，如果未设置则尝试环境变量
    app_dir = settings.APP_DIR or os.environ.get('APP_DIR')
    if not app_dir:
        raise EnvironmentError("环境变量 'APP_DIR' 未设置且配置中未提供 APP_DIR")

    if data_file is None:
        data_file = Path(settings.DATA_DIR) / "freq=1day/000001SH.pkl"  #
        # data_file = Path(settings.DATA_DIR) / "1day/561980SH.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/516700SH.pkl"  # Fix:没有fake最后一条线段？为什么线段没有微调成功？
        # FIX: 0段;
        # FIX: 存在更早的反向段
        # data_file = Path(settings.DATA_DIR) / "1day/159831SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/159326SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/159865SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/512880SH.pkl"

        # data_file = Path(settings.DATA_DIR) / "1day/000001SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/000002SZ.pkl"  # FIX: 第一段顶点有问题,_adjust_xian_duan的原因
        # FIX: 2021年7月线段划分有问题;
        # FIX: 存在更早的反向段
        # data_file = Path(settings.DATA_DIR) / "1day/000008SZ.pkl"
        # FIX: 研究为什么会前面会缺少那么多线段？
        # FIX: 研究为什么2015-12~2017-05中间的两条线段缺少一个顶点没有_adjust_xian_duan的效果
        # data_file = Path(settings.DATA_DIR) / "1day/000605SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/001282SZ.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/000009SZ.pkl"  #
        # data_file = Path(settings.DATA_DIR) / "1day/600703SH.pkl"  # Fix:需要延长
        # data_file = Path(settings.DATA_DIR) / "1day/600713SH.pkl"  # Fix:需要延长
        # data_file = Path(settings.DATA_DIR) / "1day/000011SZ.pkl"  #  Fix:需要延长
        # Fix:需要延长
        # data_file = Path(settings.DATA_DIR) / "1day/600499SH.pkl"
        # data_file = Path(settings.DATA_DIR) / "1day/603533SH.pkl" # Fix:需要增加
        # data_file = Path(settings.DATA_DIR) / "1day/300883SZ.pkl" # Fix:线段划分有问题
        # data_file = Path(settings.DATA_DIR) / "1day//000908SZ.pkl"  # Fix:线段划分有问题
        # data_file = Path(settings.DATA_DIR) / "1day/300889SZ.pkl" # Fix:线段划分有问题

    if not data_file.exists():
        raise FileNotFoundError(f"数据文件不存在: {data_file}")

    try:
        with open(data_file, "rb") as f:
            return pickle.load(f)
    except (pickle.PickleError, EOFError) as e:
        raise ValueError(f"数据文件解析失败: {e}")


def postprocess_xian_duan(
    segments: List[XianDuanBase],
    reference_segments: List[XianDuanBase] | None,
    tzxl_list: List[TeZhengXuLie],
    bi_list: List[BiBase],
    symbol: str | None = None,
    frequency: str | None = None,
    *, split_parents: dict[tuple[int, int], XianDuan] | None = None,
    equal_extremes: EqualExtremeGroups | None = None,
) -> List[XianDuanBase]:
    """统一线段生成后的后处理，保证服务和审计脚本走同一条路径。"""
    if (reference_segments and isinstance(reference_segments[0], FakeXianDuanFirst)
            and reference_segments[0].supplemental):
        reference_segments = reference_segments[1:]
    result = reconcile_first_segments(
        segments,
        reference_segments,
        tzxl_list,
        bi_list,
    )
    # Legacy First normalization may trim everything to the left. In strict mode
    # it is safe only for leading proposals, not an internal First in an old prefix.
    strict_roles = settings.ENABLE_XIANDUAN_STRICT_FAKE_ROLES
    first_non_first = next((i for i, s in enumerate(result) if not isinstance(s, FakeXianDuanFirst)), len(result))
    if strict_roles and any(isinstance(s, FakeXianDuanFirst) for s in result[first_non_first:]):
        result = promote_secondary_fakes(result[:first_non_first], tzxl_list, bi_list) + result[first_non_first:]
    else:
        result = promote_secondary_fakes(result, tzxl_list, bi_list)
    if symbol is not None and frequency is not None:
        result = apply_confirmed_splits(
            result,
            symbol,
            frequency,
            tzxl_list,
            bi_list,
        )
    if settings.ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH:
        result = search_legal_splits(result, tzxl_list, bi_list)
    if strict_roles:
        features = tzxl_list
        if equal_extremes:
            result, features = resolve_equal_extreme_seams(result, features, bi_list, equal_extremes, reference_segments)
        result = finalize_segment_roles(
            result, features, bi_list, split_parents,
            recover_adjacent_splits=settings.ENABLE_XIANDUAN_ADJACENT_SPLIT_RECOVERY,
        )
        if settings.ENABLE_XIANDUAN_PREFIX_FIRST:
            result = prepend_missing_first(result, features, bi_list)
        if features is not tzxl_list:
            # Publish the same confirmed representatives as the segments, only after the final guard.
            tzxl_list[:] = features
    for index, segment in enumerate(result):
        segment.idx = index
    return result


# 懒加载数据缓存
class _DataCache:
    """按数据源独立的懒加载缓存。"""

    special_path: Path | None

    def __init__(
        self,
        special_path: Path | None = None,
        reference_xian_duan_list: list | None = None,
    ):
        """初始化懒加载字段，避免创建时立即读取和计算数据。"""
        self.special_path = special_path
        self.reference_xian_duan_list = reference_xian_duan_list
        self._raw_data = None
        self._origin_kline_data = None
        self._gaps_list = None
        self._merged_klines = None
        self._fenxing_list = None
        self._trade_dates = None
        self._bi_list = None
        self._bi_zhongshu_raw_list = None
        self._bi_zhongshu_display_list = None
        self._te_zheng_xu_lie = None
        self._xianduan_list = None
        self._xianduan_zhongshu_list = None
        self._xianduan_tezhengxulie_list = None
        self._xianduan_zhongshu_another_list = None
        self._bi_zhongshu_in_xianduan_list = None
        self._chart_payload = None
        self._initialized = True

    def ensure_loaded(self):
        """确保数据已加载"""
        if self._raw_data is not None:
            return

        # 加载原始数据
        self._raw_data = load_raw_data(self.special_path)

        if len(self._raw_data) == 0:
            raise ValueError("数据文件为空")
        # print(self._raw_data)

        # 生成原始K线数据类
        self._origin_kline_data, self._gaps_list = generate_origin_klines(self._raw_data)
        # self._origin_kline_data = self._origin_kline_data[:-5]

        # 合并K线
        merged_klines = generate_merge_klines(self._origin_kline_data)
        self._merged_klines = merged_klines

        # 提取分型列表
        self._fenxing_list = generate_fenxing(merged_klines)

        # 基于分型列表划分笔
        self._bi_list = generate_bi(self._fenxing_list, merged_klines)

        # 笔中枢（含扩张中枢），分析使用未去重版本
        if len(self._bi_list) > 5:
            self._bi_zhongshu_raw_list = generate_zhongshu_from_bi(self._bi_list)

        # 特征序列
        equal_extremes = {} if (
            settings.ENABLE_XIANDUAN_STRICT_FAKE_ROLES and settings.ENABLE_XIANDUAN_EQUAL_EXTREME_SEAMS
        ) else None
        self._te_zheng_xu_lie = generate_te_zheng_xu_lie(self._bi_list, equal_extremes=equal_extremes)

        # Keep the pre-repair objects only for this rebuild (not in the pickle).
        split_parents = {} if settings.ENABLE_XIANDUAN_STRICT_FAKE_ROLES else None
        if settings.ENABLE_XIANDUAN_REPAIR_LOOP:
            self._xianduan_list = generate_xian_duan_with_repair_loop(
                self._te_zheng_xu_lie,
                self._bi_list,
                use_local_resegment=settings.ENABLE_XIANDUAN_LOCAL_RESEGMENT,
                split_parents=split_parents,
            )
        else:
            self._xianduan_list = generate_xian_duan(self._te_zheng_xu_lie, self._bi_list, split_parents=split_parents)

        symbol = self.special_path.stem if self.special_path is not None else None
        frequency = (
            self.special_path.parent.parent.parent.name
            if self.special_path is not None
            else None
        )
        self._xianduan_list = postprocess_xian_duan(
            self._xianduan_list,
            self.reference_xian_duan_list,
            self._te_zheng_xu_lie,
            self._bi_list,
            symbol=symbol,
            frequency=frequency,
            split_parents=split_parents,
            equal_extremes=equal_extremes,
        )

        # print([(i.start_bi_idx,i.end_bi_idx,type(i)) for i in self._xianduan_list])

        # 笔中枢（仅限线段内）
        if len(self._bi_list) > 5:
            self._bi_zhongshu_in_xianduan_list = generate_zhongshu_in_xianduan_from_bi(
                self._bi_list, [(j.start_bi_idx + 1, j.end_bi_idx) for j in self._xianduan_list])

            self._bi_zhongshu_display_list = remove_bi_zhongshu_duplicates(
                self._bi_zhongshu_raw_list,
                self._bi_zhongshu_in_xianduan_list,
            )

        if len(self._xianduan_list) >= 4:
            self._xianduan_zhongshu_list = generate_zhongshu_from_xianduan(self._xianduan_list)

        self._xianduan_tezhengxulie_list = generate_xianduan_tezheng_xu_lie(self._xianduan_list)
        self._xianduan_zhongshu_another_list = generate_xianduan_zhongshu_another(
            self._xianduan_list,
            self._xianduan_tezhengxulie_list,
        )

        self._trade_dates = [data.trade_datetime for data in merged_klines]

    def build_chart_payload(self, precision: int = 2) -> dict:
        """构建 Lightweight Charts 所需的全部模板数据。"""
        self.ensure_loaded()
        if self._chart_payload is not None:
            return self._chart_payload

        klines = self._origin_kline_data
        dates = self._trade_dates
        chart_dates = [_chart_time(value) for value in dates]
        candle_data = [
            {
                "time": chart_dates[index],
                "open": float(kline.open),
                "high": float(kline.high),
                "low": float(kline.low),
                "close": float(kline.close),
            }
            for index, kline in enumerate(klines)
        ]
        previous_close = None
        change_data = []
        for kline in klines:
            close = float(kline.close)
            change_pct = 0.0 if previous_close in (None, 0) else (close - previous_close) / previous_close * 100
            change_data.append({
                "time": chart_dates[len(change_data)],
                "change_pct": round(change_pct, 6),
            })
            previous_close = close
        bi_data = []
        for bi in self._bi_list:
            bi_dict = bi.to_dict()
            bi_data.extend((
                {"time": chart_dates[bi_dict["start_idx"]], "value": bi_dict["start_price"]},
                {"time": chart_dates[bi_dict["end_idx"]], "value": bi_dict["end_price"]},
            ))

        xd_data = []
        for xd in self._xianduan_list:
            xd_dict = xd.to_dict()
            xd_data.extend((
                {"time": chart_dates[xd_dict["start_idx"]], "value": xd_dict["start_price"]},
                {"time": chart_dates[xd_dict["end_idx"]], "value": xd_dict["end_price"]},
            ))

        def zhongshu_data(items):
            """将中枢对象转换为前端绘图所需的价格区间字典。"""
            return [
                {
                    "start_time": _chart_time(item.start_time),
                    "end_time": _chart_time(item.end_time),
                    "high_price": float(item.high_price),
                    "low_price": float(item.low_price),
                }
                for item in items
            ]

        close_series = pd.Series([kline.close for kline in klines], index=chart_dates)
        ma_periods = INDICATOR_PARAMS["ma"]["periods"]
        ma_colors = calculate_ma_colors(ma_periods)
        ma_data = [
            {
                "key": f"MA{item['period']}",
                "label": f"MA{item['period']}",
                "color": ma_colors[index],
                "values": item["values"],
            }
            for index, item in enumerate(calculate_ma_list(close_series, ma_periods, precision=precision))
        ]
        boll_colors = ["#26A69A", "#AB47BC", "#00796B"]
        boll_data = [
            {"key": item["key"], "label": item["key"], "color": boll_colors[index], "values": item["values"]}
            for index, item in enumerate(
                calculate_boll_list(
                    close_series,
                    n=INDICATOR_PARAMS["boll"]["n"],
                    k=INDICATOR_PARAMS["boll"]["k"],
                    precision=precision,
                )
            )
        ]
        rsi_colors = ["#E91E63", "#4CAF50", "#795548"]
        rsi_data = [
            {"key": item["key"], "label": item["key"], "color": rsi_colors[index], "values": item["values"]}
            for index, item in enumerate(
                calculate_rsi_list(close_series, periods=INDICATOR_PARAMS["rsi"]["periods"], precision=precision)
            )
        ]
        volume_data = [
            {
                "time": chart_dates[index],
                "value": kline.volume if math.isfinite(kline.volume) else 0.0,
                "color": "#ef5350" if kline.is_up() else "#26a69a",
            }
            for index, kline in enumerate(klines)
        ]

        def serialized(value):
            """将数据序列化为紧凑且禁止NaN的JSON字符串。"""
            if chart_dates and isinstance(chart_dates[0], int):
                value = _numeric_chart_times(value)
            return json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )

        indicator_params = {
            "ma": {"periods": ma_periods},
            "boll": INDICATOR_PARAMS["boll"],
            "rsi": INDICATOR_PARAMS["rsi"],
            "macd": INDICATOR_PARAMS["macd"],
        }
        self._chart_payload = {
            "candle_data": serialized(candle_data),
            "change_data": serialized(change_data),
            "bi_data": serialized(bi_data),
            "xd_data": serialized(xd_data),
            "zhongshu_data": serialized(zhongshu_data(self._bi_zhongshu_display_list or [])),
            "zhongshu_in_xianduan_data": serialized(zhongshu_data(self._bi_zhongshu_in_xianduan_list or [])),
            "xianduan_zhongshu_data": serialized(zhongshu_data(self._xianduan_zhongshu_list or [])),
            "xianduan_zhongshu_another_data": serialized(zhongshu_data(self._xianduan_zhongshu_another_list or [])),
            "gaps_data": serialized([
                {
                    **gap.to_kwargs(),
                    "trade_datetime": _chart_time(gap.trade_datetime),
                    "time": _chart_time(gap.trade_datetime),
                }
                for gap in self._gaps_list
            ]),
            "volume_data": serialized(volume_data),
            "ma_data": serialized(ma_data),
            "boll_data": serialized(boll_data),
            "rsi_data": serialized(rsi_data),
            "macd_data": serialized(
                calculate_macd_indicator(
                    close_series,
                    short=INDICATOR_PARAMS["macd"]["short"],
                    long=INDICATOR_PARAMS["macd"]["long"],
                    mid=INDICATOR_PARAMS["macd"]["mid"],
                    precision=precision,
                )
            ),
            "indicator_params": indicator_params,
            "candle_count": len(candle_data),
            "precision": precision,
        }
        return self._chart_payload

    @property
    def raw_data(self) -> List[List]:
        """获取原始K线数据。"""
        self.ensure_loaded()
        return self._raw_data

    @property
    def origin_kline_data(self) -> List[OriginKLine]:
        """获取标准化后的原始K线列表。"""
        self.ensure_loaded()
        return self._origin_kline_data

    @property
    def gaps_list(self) -> List[Gap]:
        """获取缺口标注列表。"""
        self.ensure_loaded()
        return self._gaps_list

    @property
    def merged_klines(self) -> List[MergedKLine]:
        """获取合并K线列表。"""
        self.ensure_loaded()
        return self._merged_klines

    @property
    def trade_dates(self) -> List[pd.Timestamp]:
        """获取与合并K线对齐的交易时间列表。"""
        self.ensure_loaded()
        return self._trade_dates

    @property
    def bi_list(self) -> List[Bi]:
        """获取笔列表。"""
        self.ensure_loaded()
        return self._bi_list

    @property
    def bi_zhongshu_raw_list(self) -> List[ZhongShuBase]:
        """获取分析用的笔中枢列表，保留未去重版本。"""
        self.ensure_loaded()
        return self._bi_zhongshu_raw_list or []

    @property
    def bi_zhongshu_display_list(self) -> List[ZhongShuBase]:
        """获取显示用的笔中枢列表，已去除与线段内中枢重复的部分。"""
        self.ensure_loaded()
        return self._bi_zhongshu_display_list or []

    @property
    def bi_zhongshu_in_xianduan_list(self) -> List[ZhongShuBase]:
        """获取线段内部笔中枢列表。"""
        self.ensure_loaded()
        return self._bi_zhongshu_in_xianduan_list

    @property
    def te_zheng_xu_lie_list(self) -> List[TeZhengXuLie]:
        """获取笔特征序列列表。"""
        self.ensure_loaded()
        return self._te_zheng_xu_lie

    @property
    def xian_duan_list(self) -> List[TeZhengXuLie]:
        """获取线段列表。"""
        self.ensure_loaded()
        return self._xianduan_list

    @property
    def xianduan_tezhengxulie_list(self) -> List[XianduanTeZhengXuLie]:
        """获取线段特征序列列表。"""
        self.ensure_loaded()
        return self._xianduan_tezhengxulie_list or []

    @property
    def xianduan_zhongshu_list(self) -> List[XianDuanZhongShu]:
        """获取线段中枢列表。"""
        self.ensure_loaded()
        return self._xianduan_zhongshu_list or []

    @property
    def xianduan_zhongshu_another_list(self) -> List[XianDuanZhongShu]:
        """获取补充线段中枢列表。"""
        self.ensure_loaded()
        return self._xianduan_zhongshu_another_list or []

    @property
    def fenxing_list(self) -> List[FenXing]:
        """获取分型列表"""
        self.ensure_loaded()
        return self._fenxing_list



CACHE_DUMP_DIR = Path(settings.CACHE_DUMP_DIR)
_CHART_PAYLOAD_SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_CACHE_DUMP_SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def get_cache_dump_path(
    symbol: str,
    frequency: str = "freq=1day",
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
    dump_dir: Path = CACHE_DUMP_DIR,
) -> Path:
    """校验标的编码并返回_DataCache pickle路径。"""
    clean_symbol = Path(symbol).stem
    if not _CACHE_DUMP_SYMBOL_PATTERN.fullmatch(clean_symbol):
        raise ValueError(f"非法的标的数据文件名: {symbol}")

    return dump_dir / frequency / market_dir / asset_class_dir / f"{clean_symbol}.pkl"


def get_chart_payload_path(
    symbol: str,
    frequency: str = "freq=1day",
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
) -> Path:
    """校验周期和标的编码，返回图表payload文件路径。"""
    if frequency not in SUPPORTED_CHART_FREQUENCIES:
        raise ValueError(f"不支持的K线周期: {frequency}")

    clean_symbol = Path(symbol).stem
    if not _CHART_PAYLOAD_SYMBOL_PATTERN.fullmatch(clean_symbol):
        raise ValueError(f"非法的标的数据文件名: {symbol}")

    return (
        CHART_PAYLOAD_DIR
        / frequency
        / market_dir
        / asset_class_dir
        / f"{clean_symbol}.chart.pkl"
    )


def get_chart_payload_versions(
    symbol: str,
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
) -> tuple[int, ...]:
    """获取全部周期payload的修改时间，缺失周期返回0。"""
    return tuple(
        path.stat().st_mtime_ns if path.exists() else 0
        for path in (
            get_chart_payload_path(symbol, frequency, market_dir, asset_class_dir)
            for frequency in SUPPORTED_CHART_FREQUENCIES
        )
    )


def _atomic_pickle_dump(value, destination: Path) -> None:
    """通过临时文件原子写入pickle数据，避免留下半成品文件。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(f".{destination.name}.tmp")
    try:
        with temp_path.open("wb") as file:
            pickle.dump(value, file, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(temp_path, destination)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def _install_host_module_aliases() -> None:
    """让容器能够反序列化宿主机生成的 CLPainter... 模块路径 pickle。"""
    package_names = [
        "CLPainter",
        "CLPainter.web",
        "CLPainter.web.backend",
        "CLPainter.web.backend.app",
    ]
    for name in package_names:
        if name not in sys.modules:
            module = types.ModuleType(name)
            module.__path__ = []
            sys.modules[name] = module
    module_names = [
        "_config.settings",
        "db.base",
        "db.models",
        "toolbox.bi",
        "toolbox.calculate",
        "toolbox.datacube",
        "toolbox.fenxing",
        "toolbox.gap",
        "toolbox.geometry",
        "toolbox.merged_kline",
        "toolbox.origin_kline",
        "toolbox.tezhengxulie",
        "toolbox.xianduan",
        "toolbox.xianduan_tezhengxulie",
        "toolbox.xianduan_zhongshu",
        "toolbox.zhongshu",
    ]
    for name in module_names:
        host_name = "CLPainter" + ".web.backend.app." + name
        module = importlib.import_module(f"app.{name}")
        sys.modules[host_name] = module
        parts = host_name.split(".")
        for index in range(1, len(parts)):
            package_name = ".".join(parts[:index])
            if package_name not in sys.modules:
                package = types.ModuleType(package_name)
                package.__path__ = []
                sys.modules[package_name] = package
        parent_name, child_name = host_name.rsplit(".", 1)
        setattr(sys.modules[parent_name], child_name, module)


def _load_pickle_compatible(path: Path):
    with path.open("rb") as file:
        try:
            return pickle.load(file)
        except ModuleNotFoundError as error:
            if "CLPainter" not in str(error):
                raise
        _install_host_module_aliases()
    with path.open("rb") as file:
        return pickle.load(file)


def dump_data_cache_to_pickle(
    source_file: Path,
    dump_dir: Path = CACHE_DUMP_DIR,
    frequency: str | None = None,
    dump_cache: bool = True,
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
    precision: int | None = None,
    reference_dir: Path | None = None,
) -> Path:
    """构建图表payload并可选导出_DataCache，写入过程支持强制覆盖。"""
    source_file = Path(source_file)
    if not source_file.exists():
        raise FileNotFoundError(f"数据文件不存在: {source_file}")

    frequency, market_dir, asset_class_dir = _source_identity(
        source_file,
        frequency,
        market_dir,
        asset_class_dir,
    )
    destination = get_cache_dump_path(
        source_file.stem,
        frequency,
        market_dir,
        asset_class_dir,
        dump_dir,
    )
    reference_path = (
        get_cache_dump_path(
            source_file.stem,
            frequency,
            market_dir,
            asset_class_dir,
            reference_dir,
        )
        if reference_dir is not None
        else destination
    )
    reference_xian_duan_list = None
    # Rolling intraday windows renumber bars/bis; old segment objects belong to a different window.
    if frequency != "freq=30min" and reference_path.exists():
        try:
            old_cache = _load_pickle_compatible(reference_path)
            reference_xian_duan_list = getattr(old_cache, "xian_duan_list", None)
        except Exception as error:
            logger.warning("读取参考线段缓存失败，退回无首段锚点: %s: %s", reference_path, error)
            reference_xian_duan_list = None

    cache = _DataCache(source_file, reference_xian_duan_list=reference_xian_duan_list)
    cache.ensure_loaded()
    chart_precision = precision if precision is not None else _instrument_precision(
        source_file.stem,
        market_dir,
        asset_class_dir,
    )
    chart_payload = cache.build_chart_payload(precision=chart_precision)
    _atomic_pickle_dump(
        chart_payload,
        get_chart_payload_path(
            source_file.stem,
            frequency,
            market_dir,
            asset_class_dir,
        ),
    )

    if not dump_cache:
        return get_chart_payload_path(
            source_file.stem,
            frequency,
            market_dir,
            asset_class_dir,
        )

    _atomic_pickle_dump(cache, destination)

    return destination


def load_data_cache_pickle(
    symbol: str,
    frequency: str = "freq=1day",
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
    dump_dir: Path = CACHE_DUMP_DIR,
) -> _DataCache:
    """读取独立_DataCache缓存。"""
    cache_path = get_cache_dump_path(symbol, frequency, market_dir, asset_class_dir, dump_dir)
    if not cache_path.exists():
        raise FileNotFoundError(f"缓存文件不存在: {cache_path}")

    cache = _load_pickle_compatible(cache_path)

    if not isinstance(cache, _DataCache):
        raise TypeError(f"缓存文件类型错误: {type(cache).__module__}.{type(cache).__name__}")

    return cache


def load_chart_payload(
    symbol: str,
    frequency: str = "freq=1day",
    market_dir: str = DEFAULT_MARKET_DIR,
    asset_class_dir: str = DEFAULT_ASSET_CLASS_DIR,
) -> dict:
    """读取指定标的和周期的预计算图表payload。"""
    payload_path = get_chart_payload_path(symbol, frequency, market_dir, asset_class_dir)
    payload = _load_pickle_compatible(payload_path)
    if not isinstance(payload, dict):
        raise TypeError(f"图表缓存类型错误: {type(payload).__module__}.{type(payload).__name__}")
    return payload
