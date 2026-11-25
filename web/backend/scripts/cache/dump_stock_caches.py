import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import logging
import os
import sys
from pathlib import Path

import urllib.request

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from CLPainter.web.backend.app._config.settings import settings  # noqa: E402
from CLPainter.web.backend.app.toolbox.datacube import (  # noqa: E402
    CACHE_DUMP_DIR,
    SUPPORTED_CHART_FREQUENCIES,
    dump_data_cache_to_pickle,
)

def _default_worker_count() -> int:
    """按当前可用 CPU 数的一半设置进程数。"""
    try:
        cpu_count = len(os.sched_getaffinity(0))
    except AttributeError:
        cpu_count = os.cpu_count() or 1
    return max(1, cpu_count // 2)


WORKER_BNUM = _default_worker_count()
print(f"本次使用{WORKER_BNUM}个CPU")
DEFAULT_SOURCE_DIR = Path(settings.DATA_DIR)
logger = logging.getLogger(__name__)

FEISHU_WEBHOOK_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/361adc1b-4da1-451d-b881-14b038f938c3"
FEISHU_FAILURE_BATCH_SIZE = 30
MAX_FAILURE_REASON_LENGTH = 500

def parse_args(source_dir: Path = DEFAULT_SOURCE_DIR):
    """解析批量导出的源目录和可选标的参数。"""
    parser = argparse.ArgumentParser(description="批量导出K线图表缓存文件")
    parser.add_argument(
        "--source-dirs",
        nargs="+",
        type=Path,
        default=[source_dir],
        help="原始 pickle 文件根目录，脚本会递归识别 freq/market/asset_class 目录结构",
    )
    parser.add_argument(
        "--frequency",
        choices=tuple(SUPPORTED_CHART_FREQUENCIES),
        help="只导出指定周期，例如 freq=1week；默认导出源目录中的全部支持周期",
    )
    parser.add_argument("--market", help="只导出指定市场，例如 cn")
    parser.add_argument("--asset-class", help="只导出指定资产类别，例如 stock")
    parser.add_argument("--symbol", help="只导出单一标的，例如 600713SH")
    parser.add_argument(
        "--reference-dir",
        type=Path,
        help="旧 curated 参考目录，用于保留首段；默认使用输出目录中的旧缓存",
    )
    args = parser.parse_args()
    if args.market:
        args.market = args.market.removeprefix("market=")
    if args.asset_class:
        args.asset_class = args.asset_class.removeprefix("asset_class=")
    if args.symbol and (not args.market or not args.asset_class):
        parser.error("指定 --symbol 时必须同时指定 --market 和 --asset-class")
    return args
    return parser.parse_args()


def source_metadata(source_file: Path) -> tuple[str, str, str]:
    """从文件路径识别周期、市场和资产类别。"""
    asset_class_dir = source_file.parent.name
    market_dir = source_file.parent.parent.name
    frequency = source_file.parent.parent.parent.name

    if frequency not in SUPPORTED_CHART_FREQUENCIES:
        directory_format = "freq=.../market=.../asset_class=..."
        raise ValueError(f"不支持的K线周期: {frequency}，请使用 {directory_format} 目录: {source_file}")
    if not market_dir.startswith("market="):
        raise ValueError(f"数据目录层级缺少 market=...: {source_file}")
    if not asset_class_dir.startswith("asset_class="):
        raise ValueError(f"数据目录层级缺少 asset_class=...: {source_file}")

    return frequency, market_dir, asset_class_dir


def dump_worker(source_file: Path, dump_dir: Path, reference_dir: Path | None = None) -> None:
    """按源文件层级识别周期，导出图表缓存和完整 _DataCache。"""
    frequency, market_dir, asset_class_dir = source_metadata(source_file)
    dump_data_cache_to_pickle(
        source_file,
        dump_dir,
        frequency=frequency,
        dump_cache=True,
        market_dir=market_dir,
        asset_class_dir=asset_class_dir,
        reference_dir=reference_dir,
    )


def collect_source_files(source_dirs: list[Path]) -> list[Path]:
    """递归收集符合目录规范的源文件，并按完整数据身份去重。"""
    source_files_by_key: dict[tuple[str, str, str, str], Path] = {}
    for source_dir in source_dirs:
        for source_file in source_dir.glob("**/*.pkl"):
            key = (*source_metadata(source_file), source_file.stem)
            existing_file = source_files_by_key.setdefault(key, source_file)
            if existing_file != source_file:
                raise ValueError(f"输出文件名冲突: {existing_file} 和 {source_file}")

    return sorted(
        source_files_by_key.values(),
        key=lambda item: (*source_metadata(item), item.stem),
    )


def send_feishu_text(text: str) -> None:
    """发送一条文本消息到配置的飞书机器人。"""
    payload = json.dumps({"msg_type": "text", "content": {"text": text}}).encode("utf-8")
    request = urllib.request.Request(
        FEISHU_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=10) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") not in (None, 0):
        raise RuntimeError(f"Feishu 返回错误: {result}")


def notify_failures_to_feishu(total_count: int, success_count: int, failures: list[str]) -> None:
    """分批汇总导出结果和失败原因并发送到飞书。"""
    summary = f"CLPainter 缓存导出失败汇总\n总数: {total_count}\n成功: {success_count}\n失败: {len(failures)}"
    if not failures:
        send_feishu_text(summary)
        return

    for start_index in range(0, len(failures), FEISHU_FAILURE_BATCH_SIZE):
        batch = failures[start_index:start_index + FEISHU_FAILURE_BATCH_SIZE]
        end_index = start_index + len(batch)
        message = f"{summary}\n失败明细: {start_index + 1}-{end_index}\n" + "\n".join(batch)
        send_feishu_text(message)


def main() -> int:
    """批量导出缓存，失败不影响其他标的，最后汇总结果。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args()
    algorithm_flags = (
        settings.ENABLE_XIANDUAN_REPAIR_LOOP,
        settings.ENABLE_XIANDUAN_LOCAL_RESEGMENT,
        settings.ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH,
    )
    if algorithm_flags != (False, False, True):
        logger.error("缓存重建要求算法开关为 0/0/1，实际为 %s/%s/%s", *map(int, algorithm_flags))
        return 1
    invalid_dirs = [source_dir for source_dir in args.source_dirs if not source_dir.exists()]
    if invalid_dirs:
        logger.error("源数据目录不存在: %s", ", ".join(map(str, invalid_dirs)))
        return 1

    try:
        source_files = collect_source_files(args.source_dirs)
    except ValueError as error:
        logger.error(str(error))
        return 1
    metadata = [(*source_metadata(source_file), source_file) for source_file in source_files]
    if args.frequency:
        metadata = [item for item in metadata if item[0] == args.frequency]
    if args.market:
        market_dir = f"market={args.market}"
        metadata = [item for item in metadata if item[1] == market_dir]
    if args.asset_class:
        asset_class_dir = f"asset_class={args.asset_class}"
        metadata = [item for item in metadata if item[2] == asset_class_dir]
    source_files = [item[3] for item in metadata]

    if not source_files:
        logger.warning("源数据目录中没有可导出的 pickle 文件: %s", ", ".join(map(str, args.source_dirs)))
        return 0

    if args.symbol:
        symbol_stem = Path(args.symbol).stem
        source_files = [item for item in source_files if item.stem == symbol_stem]
        if not source_files:
            logger.error("在指定源目录中找不到标的: %s", args.symbol)
            return 1

    success_count = 0
    failure_count = 0
    failures: list[str] = []
    total_count = len(source_files)
    worker_count = min(WORKER_BNUM, total_count)

    with ProcessPoolExecutor(
            max_workers=worker_count,
    ) as executor:
        futures = {
            executor.submit(
                dump_worker,
                source_file,
                CACHE_DUMP_DIR,
                args.reference_dir,
            ): source_file
            for source_file in source_files
        }

        for index, future in enumerate(as_completed(futures), start=1):
            source_file = futures[future]
            try:
                future.result()
                success_count += 1
                logger.info("[%d/%d] 导出 %s", index, total_count, source_file.name)
            except Exception as error:
                failure_count += 1
                reason = str(error)
                if len(reason) > MAX_FAILURE_REASON_LENGTH:
                    reason = f"{reason[:MAX_FAILURE_REASON_LENGTH]}..."
                frequency, market_dir, asset_class_dir = source_metadata(source_file)
                source_id = "/".join((frequency, market_dir, asset_class_dir, source_file.name))
                failures.append(f"{source_id}: {type(error).__name__}: {reason}")
                logger.exception("[%d/%d] 导出失败: %s", index, total_count, source_id)

    logger.info(
        "导出完成: 成功 %d，失败 %d，总计 %d",
        success_count,
        failure_count,
        total_count,
    )

    if failures:
        logger.error("失败明细:\n%s", "\n".join(failures))
        try:
            notify_failures_to_feishu(total_count, success_count, failures)
        except Exception as notify_error:
            logger.exception("发送 Feishu 失败汇总失败: %s", notify_error)

    return 1 if failure_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
