# 离线 Gold、指标与效率账本

本目录是流水线的**评价与记账**环节：在线定位结束时才在这里从修复 patch 构建 File／Entity／Span Gold，按统一指标版本打分，按全部尝试任务汇总真实资源，并对历史产物做零模型请求的离线重评。它被 [`exp/common/runner.py`](../common/runner.py)（逐任务评价与批次汇总）、[`exp/benchmark/report.py`](../benchmark/report.py)（正式基准汇总与 `--reevaluate`）、`exp/optimization/{terminal,feedback,inventory_evaluate,coverage,failures,cache,analysis}.py`、`exp/responsibility/evaluate.py`、`exp/reproduction/{run,live}.py`、`scripts/live_metrics.py` 以及 `exp/research/*` 里大量诊断脚本复用；[`src`](../../src/README.md) 从不 import 本目录，在线阶段因此不可能读到 Gold。

包说明见 `__init__.py` 一句中文（「旧侧 Gold 与完成口径评价」），不做符号再导出，调用方一律写完整模块路径。

## 1. 文件职责

| 文件 | 关键符号 | 做什么 | 谁调用它 |
| --- | --- | --- | --- |
| `gold.py` | `GoldError`、`EditBlock`、`PatchHunk`、`PatchFile`、`GoldEntity`、`GoldSpan`、`GoldLocations`、`patch_path`、`parse_patch`、`aligned_blocks`、`build_gold` | 只解析 patch 的**旧侧**连续修改块与插入锚点，映射到修复前源码得到三级 Gold；区分解析失败与客观 N/A | `common/runner.py`、`replay.py`、`optimization/{coverage,failures,feedback,inventory_evaluate,terminal}.py`、`responsibility/evaluate.py`、`reproduction/{run,live}.py`、`scripts/live_metrics.py`、`research/requirement_gap_audit_20261031/*`（含直接用 `parse_patch` 的可见性统计）等 |
| `metrics.py` | `METRIC_PROTOCOL`、`FUNCTION_KINDS`、`RANKING_CUTOFFS`、`RANKING_METRICS`、`NATIVE_METRICS`、`QUALITY_METRICS`、`native_rankings`、`ranking_metrics`、`task_metrics`、`evaluation_fields`、`aggregate_records` | 指标版本 `localization-ranking-v3` 的全部计算口径、逐任务评价字段与批次汇总分母 | `common/runner.py`、`common/manifest.py`（只取 `METRIC_PROTOCOL`）、`replay.py`、`benchmark/report.py`、`optimization/{analysis,cache,feedback,inventory_evaluate,terminal,failures}.py`、`reproduction/run.py`、`responsibility/evaluate.py`、`research/*`、`tests/test_{metrics,gold,native,benchmark,inventory}.py` |
| `efficiency.py` | `KINDS`、`EFFICIENCY_PROTOCOL`、`distribution`、`summarize_efficiency` | 按**全部尝试任务**汇总模型请求、样本、重试、状态、token 报告情况、逻辑调用、缓存命中、阶段耗时、本地资源与费用未知状态 | `common/runner.py`、`benchmark/report.py`、`optimization/{cache,feedback,terminal,inventory_evaluate}.py`、`research/iteration{48,52,53,54,57}` 与 `skeleton*` 系列、`tests/test_efficiency.py` |
| `replay.py` | `GOLD_FIELDS`、`reevaluate_records` | 用现行 Gold 构造器对既有预测重评，不读 env、不请求模型、不重跑定位 | `benchmark/report.py`（`--reevaluate`）；`tests/test_replay.py` 目前仍引用已删除的 `exp.baseline.report`，见第 7 节 |

包内依赖只有两条：`metrics → gold`（只用 `GoldLocations` 及其实体字段）、`replay → gold + metrics + common.{datasets,manifest}`；`efficiency.py` 只用标准库，不依赖 Gold。

## 2. Gold 是怎么从 patch 构建出来的

### 2.1 patch 解析（`parse_patch`）

- 文件头两种来源都支持：`diff --git a/… b/…`（含带引号路径，`ast.literal_eval` 解码，反斜杠转义再按 latin1→utf-8 修正）与 `--- `／`+++ ` 行；`/dev/null` 解析为 `None`，`a/`、`b/` 前缀剥掉。`diff --git` 尾串无法按两字段切分时用 `rpartition(" b/")` 兜底，仍失败即 `GoldError`。
- hunk 头 `@@ -l,c +l,c @@`，计数省略时按 1；**旧侧行数为 0 的 hunk 表示在头部旧行号之后插入**，游标取 `old_start + 1`。
- 每个 hunk 校验旧侧／新侧实际行数与头部声明一致，不一致报「diff hunk 的旧侧或新侧行数与头部不一致」；出现空行或首字符不属于 ` `／`+`／`-` 的行报「包含不合法的行」；`\ No newline at end of file` 被忽略；hunk 没有文件头报错；非空 patch 却解析不出任何文件修改报错。
- `EditBlock` 是 hunk 内**一段连续的增删行**（遇到上下文行就 `flush_block`），不是整段 hunk：`start_line`/`end_line` 是这段里被删除行的最小／最大旧行号，`anchor_before` 是这段变更前的那一行旧行号（`max(0, old_cursor - 1)`），`added_lines` 保存新增文本。`kind` 为 `edit`（有删除行）或 `insertion`（无删除行，`start_line is None`）。

### 2.2 与修复前源码对齐（`aligned_blocks`）

- 纯插入 hunk（`old_count == 0`）只检查 `0 <= old_start <= len(lines)`，块坐标不平移。
- 有旧侧文本时，先在 `old_start - 1` 处直接比对整段旧侧文本；命中就原样使用。
- 头部行号相对 `base_commit` 偏移时（PR diff 常见），在**整个文件**里找整段旧侧文本的唯一精确匹配：唯一命中则把该 hunk 每个块的 `start_line`、`end_line`、`anchor_before` 一起平移；零命中或多命中都抛 `GoldError`，不做模糊猜测。每个 hunk 用各自偏移，互不影响（`tests/test_gold.py` 用两个不同偏移的 hunk 断言这一点）。
- 旧侧文本被改动过因而无法唯一匹配时是**错误**，不是 N/A。

### 2.3 三级 Gold 的规则

| 层级 | 规则 | 边界 |
| --- | --- | --- |
| File | 只取每个文件的 `old_path`，且该路径存在于修复前快照、`runtime.metadata(path).role` 落在 `target_roles`（默认由 `RuntimeOptions.target_roles` 传入，即 `SOURCE`）；结果是排序去重的路径元组 | 纯新增文件（旧侧 `/dev/null` 或快照里没有该路径）被整条跳过，**不构成必要检索目标**；重命名与删除都按旧路径计 |
| Entity | 编辑块：区间内每一行取 `parsed.entity_at(line)`，凡命中的单元都成为 Gold。插入块：候选是与 `anchor_before + 1` 相邻（`cover_start <= before+1 <= unit.end_line+1`）**且新增首行缩进严格大于该实体 `column`** 的实体，按单元跨度最短者取一个——所以新方法是映射到包含它的类，新顶层函数没有已有实体 Gold | 解析状态不是 `success` 且该文件确有修改块时，记入 `mapping_errors` 并把 `entity_status` 置为 `mapping_error`（此时实体指标为 N/A，文件与 Span 仍有效）；实体键为 `(path, qualified_name or symbol, start_line)`，按该键去重后排序 |
| Span | 编辑块 → `kind="edit"`，区间就是连续删除行的首末旧行号；插入块 → `kind="insertion"`，区间为 `[max(1, anchor), min(len(lines), anchor+1)]` 并保留 `anchor_before` | 越界即 `GoldError`（编辑块要求 `start_line >= 1` 且 `end_line <= len(lines)`；插入块要求锚点不超过文件长度）；空文件时插入区间记为 `(0, 0)` |

状态口径：整段 patch 为空白 → `GoldLocations(..., entity_status="not_applicable", status="no_gold_patch")`；正常构建 → `status="ok"`，`entity_status` 为 `ok`／`not_applicable`（无实体）／`mapping_error`。`GoldError` 是 `ValueError` 子类，由调用方转成逐任务的 `gold_status="error"`，不会污染指标。类的定位写明是导航与上下文，函数／方法子集由 `metrics.py` 按 `EntityKind` 投影，Gold 层自己不区分。

## 3. 指标版本与各指标的分母、截断口径

现行版本名 `METRIC_PROTOCOL = "localization-ranking-v3"`，由 `common/manifest.py` 写进每次运行的 manifest；新旧版本产物不能混进同一对照。

### 3.1 三个粒度与截断

`RANKING_CUTOFFS = (("file", 5), ("entity", 10), ("function", 10))`，`RANKING_METRICS` 是 `recall`、`ndcg`、`mrr`、`precision`、`map`、`strict_acc`，因此短列表指标共 18 项（3 粒度 × 6），命名如 `file_ndcg@5`、`function_recall@10`。`NATIVE_METRICS` 是 21 项：三个粒度各 5 个带 `@K` 的 `native_*`（不含 `strict_acc`）加上 `native_{file,entity,function}_{mrr,map}`。`QUALITY_METRICS` = 18 + 21 + `span_reachability`。

预测来源（`task_metrics`）：`file` 用 `result["files"]` 的路径；`entity` 用 `result["entities"]` 的 `(path, symbol, start_line)`；`function` **只从预测实体里投影** `entity_kind ∈ {"function","method"}`，绝不用 Gold 过滤预测，错误函数与类都按原样保留（类不进函数分母）。

`ranking_metrics` 的分母与截断，逐条照代码：

- 先把预测**按位置去重**（保序），再截断到前 K 个。
- `recall = hits / len(relevant)`：分母是该粒度的**全部** Gold 数量，不是 K。
- `precision = hits / k`：分母固定为 K，与 Gold 数量无关。
- `mrr`：第一个命中的 `1/rank`，无命中为 0。
- `ndcg = dcg / ideal_dcg`，理想增益用前 `min(k, len(relevant))` 个位置，即 Gold 少于 K 时理想列表也短于 K。
- `map` 是**单任务的 AP**：逐个命中累加 `hits/rank` 后除以 `len(relevant)`；批次层面的 MAP 由 `aggregate_records` 做宏平均。
- `strict_acc`：命中数等于 Gold 总数时为 1.0，否则 0.0。
- Gold 为空（客观 N/A）时六项全返回 `None`，绝不返回 1.0 或 0.0；K 必须是正整数（布尔值被显式拒绝）。

完成口径与 N/A 分开：`aggregate_records` 只对 `status == "completed"` 的记录聚合，并且跳过值为 `None` 的项，同时给出每个指标的实际分母 `denominators`。完成但输出为空的任务**计 0** 并计入分母（`tests/test_gold.py` 断言 `entity_recall@10` 均值为 0.0、分母为 1）；运行失败与 Gold 异常各自单列在 `runtime_failures`、`failure_rate`、`gold_errors`、`entity_mapping_errors` 里，不进指标分母。

### 3.2 `native_*` 与普通指标的区别

普通指标评价的是**展示用短列表**（截断结果），`native_*` 评价的是**完整已检查排名**。`native_rankings(result)` 的准入条件都是硬校验，不满足直接抛 `ValueError`：必须有 `result["rankings"]` 且键恰为 `files`／`entities`／`functions`；`ranking_scope` 必须是 `"inspected"`；文件项要有非空字符串路径，实体／函数项要有非空 `symbol`、正整数 `start_line`、`entity_kind` 属于 `function`／`method`／`class`；三层内部不得出现重复位置；`functions` 必须逐条等于 `entities` 按 `FUNCTION_KINDS` 投影的结果（防止遗漏候选或按 Gold 筛选）；`files`／`entities` 短列表必须是对应完整列表的**前缀**。旧产物没有保存完整排名时返回 `None`，此时全部 `native_*` 记为不可计算（`None`），不补造未保存的候选，也不把截断指标改名冒充。

`native_{level}_{name}@{K}` 与同名普通指标的区别只在候选来源（完整列表 vs 前缀），仍按 K 截断；`native_{level}_mrr` 与 `native_{level}_map` **不截断**——以 `max(1, len(排名))` 作为 K 从完整已检查排名计算。因此 [`exp/reproduction/README.md`](../reproduction/README.md) 要求「File MRR 使用完整原生文件排名，不能写成 MRR@5」，引用文件层 MRR／MAP 时必须用这两个不截断字段名。

完整排名的范围是当前搜索实际检查且符合输出准入条件的位置，不代表全仓库所有实体；混合 Entity Top-10 与原生 Function Top-10 是两个不同的评价范围，不能互换解释。

### 3.3 Span 与输出量

`span_reachability` 是 Gold Span 里被任一预测 Span 在同一路径上区间相交的比例（无 Gold Span 时为 `None`）。`span_output_lines` 由 `task_metrics` 一并写出，是**预测区间的总行数**，属于输出量记录而不是质量指标，却同样进入 `aggregate_records` 的均值表——引用时要按字段名区分，不要与 `span_reachability` 混为质量结论。

### 3.4 逐任务评价字段

`evaluation_fields(result, gold)` 返回并进到 `results.jsonl` 的每条记录：`metrics`、`gold_status`、`entity_gold_status`、`function_gold_status`（实体状态非 `ok` 时继承，否则有函数 Gold 记 `ok`、无则 `not_applicable`）、`gold_counts`（`files`／`entities`／`functions`／`spans` 四类数量）、`native_ranking_status`（`saved`／`not_saved`）、`gold_mapping_errors`。批次层 `aggregate_records` 另有 `attempted`、`completed`、`runtime_failures`、`native_rankings_saved`、`failure_rate`、`mean_inspected_tokens`、`generative_requests`、`zero_generation_completed_ratio`。注意两处口径差异：`generative_requests` 对**全部**记录求和（含失败任务），`mean_inspected_tokens` 只对完成任务且缺字段按 0 计——后者与第 4 节效率账本「缺失不补零」的原则相反，不能拿 `summary.json` 的这个均值去替代效率报告。

## 4. 效率账本统计了什么、哪些数不能相加

协议名 `EFFICIENCY_PROTOCOL = "localization-efficiency-v1"`，`denominator` 写明 `all_attempts`：分母是**全部尝试任务**，包含运行失败的消耗。模型按 `KINDS = ("generative", "discriminative", "embedding")` 三类分别记账，互不合并。

每个角色给出：`requests`、`requests_per_attempt`、`samples`、`samples_per_attempt`、`completed_requests`／`failed_requests`／`unfinished_requests`（按逐请求 `status`）、`retry_requests`（`attempt > 0`）、`logical_invocations`（缺任务时整体为 `null`）、`logical_invocations_per_attempt`、`missing_invocation_tasks`、`cache_hits`、`missing_ledger_tasks`（没有 `requests` 明细列表的任务数）、`missing_request_rows`（计数多于明细的行数）、`input_tokens`／`output_tokens`（各含 `reported`、`unreported_requests`、`total`）、`total_tokens`、三个 `*_per_attempt`、`batch_samples` 分布、`small_batch_requests`（`samples <= 2`）、`request_latency_seconds` 分布、`cost`。

缺失即未知，不补造：`*_tokens.total` 只有在所有任务都有账本明细且没有任何缺报 token 的请求时才有值，否则 `null`，而 `reported` 仍如实给出服务已报告的部分；`cost.total` 需要账本完整、每个请求的模型都能命中带 `verified_source` 的单价与币种，否则 `null`，`unpriced_requests` 单列；`logical_invocations` 在没有该计数时只由「`attempt == 0` 的请求数 + 缓存命中」推得，推不出就把该任务记入 `missing_invocation_tasks` 并让整体为 `null`。`generative_interaction_rounds`（新生成交互轮数）= `logical_invocations − cache_hits`，缓存命中与同轮传输重试不增加轮数；`agent_interaction_rounds` 单独统计，只有每个任务都上报时才给总数。账本自相矛盾（角色计数小于明细行数、负数、缓存命中大于逻辑调用、非整数计数）一律 `ValueError`，不静默纠正。

**不能相加的几组数**：`stage_timing.exclusive_seconds`（扣除子阶段）与 `inclusive_seconds`（包含子阶段）——`UsageLedger.measure` 同时维护两者，包含耗时不得相加；分阶段耗时、任务耗时、逐请求耗时是三个不同层级；生成步骤、HTTP 请求、agent 交互轮数是三个不同单位（`limitations` 第 1 条写明）；`重排样本数` 含重复评分，不代表唯一候选数；两臂／分叉实验的部署账本共享同一次搜索，禁止把两臂请求直接相加，也禁止把分叉实验的时间当作单臂在线延迟（见 [`exp/README.md`](../README.md) 关于 `actual_execution_efficiency` 的段落）。

`stage_timing` 只统计 `timing_protocol == "exclusive-stages-v1"` 且 `timing_open_stages == 0` 的任务，其余计入 `missing_tasks`（`tests/test_efficiency.py` 断言部分埋点不能被读成历史零值）。`local_resources` 逐个给出 11 个本地量的 `reported_total` 与 `observed_tasks`：`inspected_tokens`、`analysis_tokens`、`parsed_files`、`code_views`、`repair_score_cache_hits`／`misses`、`support_score_cache_hits`／`misses`、`syntax_cache_hits`、`entity_index_cache_hits`、`fact_index_cache_hits`。其中 `inspected_tokens` 是**唯一源码词法 token**（`infra/usage.py` 的 `lexical-v1`），按唯一源码行去重计，不能当作计费 token。

顶层还给出 `task_latency_seconds` 分布（均值／中位数／P95，`distribution` 用线性插值，同时给 `observed` 与 `missing`）、`throughput`（仅当调用方传 `wall_seconds`；`runner.run` 传整批墙钟，其 `scope` 说明包含数据准备与离线评价，不以任务耗时之和推算并行墙钟）、`cost` 总计与每任务均值、`limitations` 四条。`paper_online_latency_seconds` 恒为 `null`，并附状态说明：当前计时包含按需解析与建索引，**不能冒充论文里预计算完成后的在线延迟**。

`common/runner.py` 调用时不传 `pricing`，因此常规产物 `efficiency.json` 的费用字段一律是未知状态；带费率的口径只有 `tests/test_efficiency.py` 的夹具验证过，正式成本结论需要完整账单核对。

## 5. 离线重评（`replay.py`）

`reevaluate_records(manifest, records)` 接受 manifest 字典和「`instance_id` → 记录」字典，返回 `(新记录字典, 重评元数据)`。校验按代码顺序：manifest 状态必须是 `completed`（正在跑的运行不接受）；`instance_ids` 必须非空、无重复且与结果键集合完全一致；`database` 与 `tasks` 两个输入的 `file_version`（路径、大小、`mtime_ns`）必须与原运行记录相同，否则拒绝重评；从相同 `split` 与实例清单重读任务时必须带 patch，且不得出现重复实例或缺少原运行实例；历史预测里的 `repo`／`base_commit` 必须与任务一致；只重评 `status == "completed"` 的记录，失败记录原样保留。

重评前先按 `GOLD_FIELDS` 剥掉旧评价字段（`metrics`、`gold_status`、`entity_gold_status`、`function_gold_status`、`gold_counts`、`gold_mapping_errors`、`gold_error`、`native_ranking_status`），避免新旧指标或新旧 Gold 状态混在同一行；重建失败时只写 `gold_status="error"` 与 `gold_error`。`files`／`entities`／`spans`／`usage` 等预测与用量完全不改，`target_roles` 取自原 manifest 的 `runtime`，Gold 用现行 `build_gold` 重建（因此头部行号偏移走第 2.2 节的唯一精确匹配路径）。

元数据给出 `metric_protocol`、`evaluated_at`、`evaluator_source_sha256`（现行源码摘要）、`inputs` 版本、`new_model_requests: 0`、`completed_evaluated`、`gold_errors`、`function_ranking` 说明以及 `native_rankings_saved`。整个模块不 import `exp.common.components`、不读 env、不构造模型客户端，因此不产生任何请求，也不需要网络。

现有调用入口是 `exp/benchmark/report.py`：

```powershell
$env:PYTHONPATH='src;.'
python -B exp/benchmark/report.py --cohort data/处理数据/公开基准/swebenchlitevalidated.json --run <分片产物目录> --reevaluate --output <新报告目录>
```

参数逐个核对自该文件：`--cohort`（必填）、`--run`（必填、可重复）、`--output`（必填、新目录）、`--reevaluate`、`--author-labels`。原预测、原用量与历史报告保留，逐任务新指标与重评元数据写入新报告。

## 6. 运行与验证

```powershell
conda activate evident-agent
$env:PYTHONPATH='src;.'
python -B -m unittest exp.tests.test_gold exp.tests.test_metrics exp.tests.test_native exp.tests.test_efficiency -q
python -B -m unittest exp.tests.test_replay -q   # 当前因引用已删除的 exp.baseline 而导入失败，见第 7 节
```

`tests/test_gold.py` 覆盖修改块不等于 hunk、新顶层函数无实体 Gold、新方法映射到类、重命名与删除按旧路径、偏移头部按完整旧侧唯一匹配、不同 hunk 独立偏移、歧义匹配报错、零上下文插入锚点；`tests/test_metrics.py`／`tests/test_native.py` 覆盖分母、去重、前缀校验与 `native_*` 不截断口径；`tests/test_efficiency.py` 用缺用量、重试、嵌套耗时反例锁住「缺失不补零、包含耗时不重复计」的口径。上述四只模块连同 `tests/test_entities.py`、`tests/test_experiments.py`、`tests/test_api.py`、`tests/test_benchmark.py` 合计 76 项，2026-10-31 实测 75 项通过，唯一失败是 `tests/test_experiments.py` 的 API 模式用例（`api.call_count > 0` 断言未满足），失败原因未在本目录代码中确认。`exp.tests.test_replay` 与 `exp.tests.test_baseline` 当前**导入即失败**，见第 7 节。

## 7. 边界、历史遗留与未验证事项

- [`exp/README.md`](../README.md) 把离线重评入口写成 `baseline/report.py`（用 `--reevaluate --output <新目录>`）。该文件与整个 `exp/baseline/` 包已不在工作区（`exp/baseline/` 现为空目录，Git 提交 `094d75c` 删除了 `exp/baseline/` 下的 51 个文件，其中含 `exp/baseline/report.py`），现行可用入口是 `exp/benchmark/report.py --reevaluate`。同一句在根 README 与 `src/README.md` 第 7 节的目录树里也仍写着 `exp/baseline/`。
- `exp/tests/test_replay.py` 仍 `from exp.baseline.report import compare, markdown`，`exp/tests/test_baseline.py` 仍引用 `exp.baseline.common`，两个模块在本机都报 `ModuleNotFoundError`。[`exp/reproduction/README.md`](../reproduction/README.md) 末节把这一状态记为「全量 `exp/tests` 仍为 189 项中 2 个导入错误、2 个失败」，其中导入错误的成因（旧测试引用已删除的 `exp.baseline`）与今天的观察一致；2026-10-31 实测的全量已是 252 项、2 个导入错误、2 个失败，失败项换成了 `test_experiments` 的 API 模式用例与 `test_terminal` 的一个用例，即那份记录的项目数与失败名单都已过期。导入失败与失败项都不算通过，也不应据此恢复旧基线实现。
- Gold 只在离线阶段构建：`runner.run` 用 `include_patch=bool(config["evaluation"])` 读入 patch，但 Gold 一定在该任务 `localize()` 返回之后才构建，在线对象始终只含 `ONLINE_FIELDS`。
- Span 层没有截断指标，也没有进入主次输出口径（`protocol.py` 把 `spans` 列为辅助证据）；`strict_acc` 只有普通粒度有，`native_*` 明确排除它。
- `evaluation_fields` 与 `aggregate_records` 都不判断「指标版本」是否被调用方接受，版本一致性由 manifest／报告层与 `benchmark/report.py` 核对；本目录只负责给出 `METRIC_PROTOCOL` 常量。
- 未在本机代码运行中验证：Parquet 任务输入下的 Gold 与评价路径（`datasets.dataset_rows` 的 pyarrow 分支要求环境提供 pyarrow，指定环境当前未安装）；带费率的 `cost` 口径（仅测试夹具覆盖）；`--author-labels` 的作者范围指标属于 `benchmark/report.py` 的扩展，本目录不参与其定义。
