# CN 股票 30 分钟 K 线（2026-11-25）

## 已确认范围
- 仅 cn / stock / 30min，使用 open_dr_30min、high_dr_30min、low_dr_30min、close_dr_30min、volume_dr_30min。
- 最多最近 200 个 CN 交易日；不足时保留真实有效 K 线，不补日期、价格或成交量，不改变缠论 fake 线段机制。
- 一次拉取五字段的完整窗口，逐标的转换；不引入分块、增量水位或旧历史拼接。
- 原始文件为 [完整交易时间, open, close, low, high, volume, change_pct]，未复权。
- 采集后接入现有完整流水线；30min 不复用旧窗口首段参考，其他频率不变。
- 当前选股与方案只支持 CN 股票；30min 历史方案每天盘后保存一版，不做盘中定时归档，不迁移数据库。

## 实施与验证顺序
1. 合成数据测试先锁定 200 日上限、字段/时间对齐、上市裁剪、不补假数据、原子写入和失败保护，再实现独立采集脚本。
2. 测试滚动窗口参考隔离、短序列和数字时间 payload；接入采集及流水线失败短路。
3. 接通 API 范围校验、前端可用性、选股和盘后归档；保持旧频率交互。
4. 前端 unittest、全量 pytest；在独立验证目录真实取数并新启动全频率/市场/资产全量 dump，不覆盖既有数据。
5. 记录实际取数、全量 dump、结构对比与可视化人工验收的完成/未完成状态，不把单测当成完整确认。

## 边界
- 不修改笔、线段、中枢算法，不修改生产/远程代码、实际实例数据库或原有 README 修改，不操作 Git 暂存/提交。
- 不启动浏览器；需人工可视化验收时提供报告并明确待验收。
- 数据源尚无分钟覆盖和采集失败须区分；合法无数据不能伪造 K 线。

## Commands
- PYTHONPATH=/home/wjl/TechFinWorkSpace_v2 python3 -m pytest -q /home/wjl/TechFinWorkSpace_v2/CLPainter/web/backend/tests
- cd /home/wjl/TechFinWorkSpace_v2/CLPainter/web/backend && python3 -m unittest tests.test_frontend_template

## 验证记录
- 改动前基线：802 passed。
- 最终全量 pytest：861 passed、0 failed、0 skipped（104 条依赖弃用警告），退出码 0。
- 前端硬门禁：32 tests OK；新增导航和历史周期 Node 检查通过。
- 新文件 Ruff、shell 语法和 diff 空白检查通过；原 README 两行用户修改保持不变。
- 全部 5224 份分钟 raw 已校验：时间严格递增、每行七字段、窗口内最多 200 日；436 只不足 200 日，最少 11 日，没有补造行情。
- 原全量结构基线：38960 份，导出失败 0。
- 修复分钟指标时间类型后新启动的全量 dump：44184 / 44184 成功、失败 0，退出码 0，无 Traceback、导出失败或飞书失败汇总；耗时 16 分 40 秒。之前中断的运行不作为验收。
- 全量结构对比：old 38960 → new 44184，added 5224（全部为 30min/cn/stock），removed 0，changed 5（全部为 1day/cn/stock），不能声明旧周期零 diff。
- 这 5 个差异已用 Git 中修改前 datacube 源码、同一 raw 和同一旧参考缓存重放，全部得到与新导出一致的结构；原缓存 raw 与当前 raw 也相同，说明是既有缓存重建差异，并非本次分钟支持引入。未覆盖原缓存、未顺手修算法。
- 独立元数据副本上的状态更新：44184 成功、失败 0、跳过 0、找不到 instrument 0；其中 30min 状态 5224 条。没有在原实例写入状态或归档。
- 真实 HTTP：000001SZ / 600519SH / 688827SH 分钟图均 200，五个懒加载模块全部时间对齐，分钟选股返回 5224 只；不支持的组合 400，无分钟行情 404，旧日线图仍为 200。
- 可视化报告包含 39 个回归/分层控制、3 个真实窗口滚动、5 个旧日线重建差异和 4 个分钟严格审计样例，共 51 案例 / 102 图；Node 数据契约检查 219614 个点通过，未启动浏览器、未人工看图。
- 人工可视化尚未验收，不得把自动化检查当作人工画线通过。

## 真实取数与时间标签
2026-11-25 在独立验证目录完成 2026-01-26 至 2026-11-24 共 200 个交易日的五字段采集：保存 5224 只股票、9443389 根有效 K 线，跳过 944131 根缺失行，未补造行情。源样本自带 09:30、13:00 时间标签，本次原样保留有效源行，不擅自合并成每天固定 8 根。取数及落盘耗时 6 分 35.65 秒，整个进程峰值 RSS 7989680 KiB（含 fetch_data 内部临时对象，不等同于最终 DataFrame 体积）。

独立验证必须同时设置 DATA_DIR、OLD_DATA_DIR、CACHE_DUMP_DIR、DB_PATH 在同一验证根，并使用 APP_ENV=development；元数据使用 SQLite 只读备份，不连接写入原实例。缓存重建读取原有全量 raw 和新增分钟 raw，写入独立 curated / chart_payload；不得以分钟抽样替代全量门禁。

## 下游一致性
分钟图表输出统一把指标中的数字秒字符串恢复为数值秒，覆盖 MA / BOLL / RSI / MACD / 缺口，日线及以上仍保留日期字符串。已用短历史、完整时间轴和旧频率格式回归锁定。

当完整流水线的状态计算全部成功时，同一事务移除当前分钟缓存中已不再覆盖的 CN 股票旧 30min 状态，避免无行情股票仍命中旧条件；部分更新、失败批次、其他频率/资产/市场不触发该清理。不新增数据库字段或迁移。

## 严格不变量审计与人工门禁
全量新旧缓存均完成审计，文件读取/检查失败为 0，未新增异常类型。检查器仍报告既有的六类严格极值检查项：start_not_low、down_penetrates_start、start_not_high、up_penetrates_start、end_not_low、end_not_high。新增分钟范围中，727 只股票共触发 1362 项（同一段可同时触发多项，不等于 1362 个标的或独立缺陷）。不能把导出退出码 0 当成画线语义已通过。

已对六类检查覆盖的四个分钟案例（000002SZ、000034SZ、000048SZ、000063SZ）用修改前代码、相同真实行情重放，结构和严格审计结果均一致；本轮不改变笔、线段或中枢算法、不放宽检查。以上样例及五个日线重建差异均进入 Old/New 报告，等待人工验收。

## 验收产物
独立根目录：/mnt/DataDepartmentTest/home/wjl/data_set_dev/cn_stock_30min_validation_20261125_rCB6eR
- verification_summary.json：自动检查总览与人工待验收状态。
- full_dump.log / full_dump.exit：本次修正后新启动的全量硬门禁证据。
- old_structures.jsonl / new_structures.jsonl / structure_compare.log：全量结构对比。
- legacy_replay.json：5 个日线差异的修改前代码同输入重放。
- minute_invariant_summary.json / minute_invariant_details.jsonl：全部分钟审计明细。
- minute_warning_replay.json：严格极值样例的旧代码重放。
- downstream_evidence.json / state_update.log：独立数据库状态更新与真实 HTTP 验证。
- visual_report/index.html：51 案例的 Old/New 报告，人工尚未验收。

未部署、未覆盖原 raw / curated / chart_payload、未修改原实例数据库、未提交或暂存 Git。人工审核完成前，不将候选数据切入现有服务。

## 后续根因修正与测试发布授权（2026-11-25）
前述 5 个旧日线差异的直接原因现已定位为计算开关未对齐：已验收 v5 与 prod/test.env 的开关为 0/0/1，而第一次隔离重建没有显式启用 ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH，使用默认 0/0/0。相同 raw、参考缓存与代码下，将合法拆分开关设为 1 后，5 只股票的完整结构均恢复到旧缓存。不能把第一次的差异视为无法解释的旧缓存漂移。

用户现已授权测试服务部署。发布前必须使用 0/0/1 和服务同一运行时重新全量验证；仅发布分钟数据和状态、更新测试代码并重启 15001，不覆盖原有周期，不改生产，不提交 Git。原先“未部署”记录保留为历史阶段状态；本轮实际结果后续追加。

## 已授权测试发布完成（2026-11-25）
- 正式测试服务 clpainter-test / HTTP 15001 / SSH 36603 已更新并重启；生产未启动或修改。
- 镜像以原测试镜像为基础保留全部 32 层依赖，仅增加一层相关代码与测试；Python 3.12.16 / pandas 2.3.3 / NumPy 2.5.5 / SQLAlchemy 2.1.9 不变。候选镜像 30min-test-20261125-h4fqec，正式测试标签仍为 5.0。
- 本次完整重建显式使用 0/0/1；44184 份全部成功，失败 0，无 Traceback、导出失败或飞书失败汇总。结构对比 old 38960 → new 44184：added 5224、removed 0、changed 0，第一次配置遗漏造成的 5 个日线差异全部归零。
- 按实际配置复跑全量 pytest 871 passed（0 failed / 0 skipped），前端硬门禁 32 tests OK；测试运行环境实际调用五个 _dr_30min 字段的一日只读探针通过。
- 只新增 30min/cn/stock 的 raw、curated、chart_payload，各 5224 份，发布前逐文件 SHA256 比对通过；原 116880 份非分钟文件大小/mtime 未变，原有周期缓存没有被覆盖。
- 仅写入 5224 条分钟状态；数据库结构、非分钟状态、元数据、分类、自选、方案与历史记录的内容指纹发布前后完全相同，没有运行真实历史归档。
- 从实际入口 172.17.1.5:15001 复核：000001SZ（1931 根 / 200 日）、600519SH（1843 根 / 200 日）、688827SH（103 根 / 11 日）分钟图及全部五个懒加载模块均 200 且时间对齐，股票页面 30分按钮启用并在分钟页高亮；分钟选股 5224 只，指数日线 200，指数/基金分钟请求 400，无分钟数据股票 404。未补造不足 200 日的行情。
- 服务器实际有效开关已再次核验为 0/0/1；相关 14 个运行文件与构建源逐文件匹配，启动日志没有新 Traceback / ERROR。预览临时容器已清理，只有正式测试服务对用户开放。
- 完整严格审计没有新增异常类型；30min 仍有 1362 项既有同类极值检查触发，人工看图尚未完成。本次发布是测试环境供用户审核，不等同于生产或画线语义验收通过；第一次 0/0/0 的静态报告只作历史证据，以当前 15001 / 0/0/1 结果为准。

### 发布备份与回滚
- 发布候选与全量重建：/mnt/DataDepartmentTest/home/wjl/data_set_dev/cn_stock_30min_release_20261125_H4FQEC
- 镜像、代码、SQLite 备份与发布证据：/home/wjl/TechFinWorkSpace_v2/temp_dir/clpainter-30min-deploy-20261125-Prh6EZ
- 发布日志 publication.log / publication_journal.json；实际入口检查 http_external/summary.json；数据库保护 protected_database.before.json / after.json；原文件清单 protected_files.before.json。
- 回滚镜像：harbor.techfin.ai/wjl-toolkit/cl_painter:before-30min-20261125-h4fqec。
- 手工回滚工具：上述备份目录中的 rollback_test.py，仅针对本次镜像与分钟数据/状态，保留其他频率和用户表，不用整库覆盖恢复。工具已准备，未执行回滚。
- 本次没有进行 Git 暂存、提交或推送；根 README 用户修改保持不动。

## 用户确认与本次提交边界（2026-11-25）
用户确认 000089SZ 的当前 30min 划分合理，撤回端点调整建议；相关检查仅为只读与内存重放，没有实施端点补丁，不将 2026-04-27 11:30 作为强制回归期望。本次仅提交 CN 股票 30min 支持、最近最多 200 交易日、不补造行情的采集/流水线/接口/前端/选股及验证记录。工作区另有独立 fake 尾段规范化候选与回归数据调整，不属于本功能，不纳入本次提交，原有根 README 用户修改同样保留。提交前在独立导出的暂存快照验证，不修改、重算或部署现有服务。
