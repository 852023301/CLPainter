# 后端脚本分类与运行说明

本目录按功能分类。只保留一份脚本实现；旧的平铺路径不再保留包装入口。
宿主机继续使用 `CLPainter.web.backend.app...` 导入，本次没有统一或改写包命名空间。

## 功能目录

| 目录 | 用途 | 脚本 |
| --- | --- | --- |
| `data_ingestion/` | 标的元数据与行情采集 | `meta_info.py`、`update_instrument_classification.py`、`data_from_tdata_1day.py`、`data_from_tdata_30min.py`、`data_from_tushare_old.py` |
| `aggregation/` | 日线聚合为周/月/季/年线 | `from_1day_to_1week.py`、`from_1day_to_1month.py`、`from_1day_to_1quarter.py`、`from_1day_to_1year.py` |
| `cache/` | 完整计算缓存与图表 payload 导出 | `dump_stock_caches.py` |
| `state/` | 从缓存更新缠论状态快照 | `update_cl_state.py` |
| `validation/` | 不变量校验、结构快照、快照对比 | `check_xianduan_invariants.py`、`snapshot_structures.py`、`compare_structures.py` |
| `maintenance/` | 数据目录初始化与项目进程管理 | `_mkdir.py`、`stop_project.py` |
| `pipelines/` | 完整更新流程编排 | `run_update_pipeline.sh` |
| `archive/phase7/` | Phase 7 历史验收工具 | 原归档位置不变，详见该目录 README |

## 宿主机运行环境

以下命令以 `CLPainter/web/backend` 为工作目录。`PYTHONPATH` 需包含 `CLPainter` 的父目录：

```bash
cd /home/wjl/TechFinWorkSpace_v2/CLPainter/web/backend
export PYTHONPATH="$(cd ../../.. && pwd)${PYTHONPATH:+:${PYTHONPATH}}"
```

如果本地日志目录不可写，可单独设置 `LOG_FILE=/tmp/clpainter_app.log`。
数据路径由应用设置/环境变量决定；运行写入型脚本前检查 `APP_ENV`、`DATA_DIR`、`OLD_DATA_DIR`、`CACHE_DUMP_DIR` 和 `DB_PATH`。

## 完整更新流水线

```bash
bash scripts/pipelines/run_update_pipeline.sh
```

流水线自动定位工作区根目录并补充 `PYTHONPATH`，支持用 `PYTHON_BIN` 指定解释器。
执行顺序保持为：

1. `data_ingestion/meta_info.py`：同步有效标的元数据。
2. `maintenance/cleanup_stale_data.py --apply`：统一删除无元数据的源数据和派生缓存。
3. `data_ingestion/update_instrument_classification.py`：以 `instrument` 为范围，更新当前有效申万行业、全部概念与地域，每标的一行且不保存时间字段。
4. `data_ingestion/data_from_tdata_1day.py`：更新日线。
5. `data_ingestion/data_from_tdata_30min.py`：更新 CN 股票最近最多 200 个交易日的 30 分钟线，不足时不补造 K 线。
6. 并行执行 `aggregation/` 中的四个周期转换脚本，输入仍然只有日线。
7. `cache/dump_stock_caches.py`：导出全部周期缓存；30min 按当前窗口独立计算，不复用旧首段索引。
8. `state/update_cl_state.py`：更新状态快照并在盘后归档到期方案；30min 每交易日保存一版。

任一步骤失败会阻止后续步骤；聚合阶段会等待全部并行任务结束，任一失败都不会导出缓存。
`data_from_tushare_old.py` 用于补充历史数据，不属于常规日更流水线。

### 缓存重建输入

Q3 按“K 线行情 + 参考 curated 中的旧线段”作为计算输入。普通更新默认读取输出目录中已有缓存作为参考，成功后保存本轮结果。
如果更换输出位置、向空目录重建，为复现既有结果，应显式提供原参考目录；输出位置仍由 `CACHE_DUMP_DIR` 决定：

```bash
python3 scripts/cache/dump_stock_caches.py --reference-dir /path/to/reference/dump/curated
```

## 单独运行示例

```bash
# 下列 --help 命令只查看参数，不执行导出或状态写库。
python3 scripts/data_ingestion/update_instrument_classification.py --help
python3 scripts/cache/dump_stock_caches.py --help
python3 scripts/state/update_cl_state.py --help
python3 scripts/validation/check_xianduan_invariants.py --help

# 生成/比较结构快照；将占位路径替换为实际目录。
python3 scripts/validation/snapshot_structures.py --dump-dir /path/to/curated --output /tmp/structures.jsonl
python3 scripts/validation/compare_structures.py /tmp/old.jsonl /tmp/new.jsonl

# 仅列出项目进程，不停止。
python3 scripts/maintenance/stop_project.py --list-only
```

## 安全执行注意事项

- `data_ingestion/meta_info.py`、`data_from_tdata_1day.py` 以及四个聚合脚本没有 `--help` 参数；直接运行会进入真实更新流程，不能用它们做无副作用的 CLI 冒烟。
- `maintenance/_mkdir.py` 在执行时会创建数据目录，并递归设置权限；不要把它作为普通导入模块或测试探针。
- `maintenance/stop_project.py` 不带 `--list-only` 会停止匹配的项目进程。
- 不要仅为了验证分类而执行完整流水线或真实采集、全量导出、状态写库。

## 旧路径迁移

原 `scripts/<文件名>` 改为上表中的 `scripts/<功能目录>/<文件名>`。
项目内流水线、开发规范和生产交接命令已同步更新；仓库外的 cron、Airflow、IDE 运行配置或手工命令需要同步到新路径。

## 最新分类采集

部署新流水线前先执行 `python -m alembic upgrade head` 创建 `instrument_classification` 表。使用 `python scripts/data_ingestion/update_instrument_classification.py --dry-run` 可只读验证；不带该参数才写入实例数据库。详情见项目 `docs/instrument-classification.md`。

流水线内所有步骤使用同一个解释器。容器中存在 `/root/mambaforge/envs/echarts/bin/python` 时默认使用它；设置 `PYTHON_BIN` 可显式覆盖。依赖已将 pandas 限制在 3.0 以下，不再为分类步骤切换 `.venv-classification`。

## 统一失效清理

`python scripts/maintenance/cleanup_stale_data.py` 默认只预览，`--apply` 才直接删除失效文件，不搬移、不备份，删除后不可恢复。元数据同步和取数行为保持原样，无需元数据报告或额外日期参数。详见项目 `docs/unified-data-cleanup.md`。

## CN 股票 30 分钟行情

`python3 scripts/data_ingestion/data_from_tdata_30min.py --help` 只展示参数，不取数。默认一次获取五个 `_dr_30min` 字段，保留最近最多 200 个 CN 交易日。`--trading-days` 只能取 1～200，`--end-date YYYY-MM-DD` 指定包含的结束日；未指定时，上海时间 16:00 前使用前一自然日作为日历上界，之后使用当日。实际日期由 CN 交易日历确定，不推算工作日。

逐标的输出 `freq=30min/market=cn/asset_class=stock/<code>.pkl`，行格式为 `[完整交易时间, open, close, low, high, volume, change_pct]`。保留源时间标签，时区统一为上海本地时间；缺失 OHLCV 行跳过，不前填、不补日期、不构造价格或成交量。200 日不是 200 根 K 线，也不保证上市较晚或停牌标的有完整 200 日。

整批先暂存，转换成功后逐文件原子覆盖；错误返回非零，流水线停止。成功批次中已无有效分钟数据的在册股票，其旧 30min raw / curated / chart_payload 会一并移除，避免旧窗口继续可用；不删除其他频率或资产。全市场无有效数据视为失败，不清空旧结果。这里不改变通用失效标的清理策略。

仅支持 `cn / stock / 30min`，ETF、指数不使用这五字段。前端切换到不支持的资产时明确询问是否改看日K；直接请求不支持的组合返回 400，合法股票无分钟行情返回 404。详情见项目 `docs/cn-stock-30min.md`。

完整流水线的状态计算成功后，会在状态写入事务内移除当前分钟缓存已不再覆盖的 CN 股票旧 30min 状态；部分更新和失败批次不触发。上线前仍须按项目标准完成全量 dump、结构对比和人工可视化审核；导出成功不代表严格极值检查或人工画线验收已通过。
