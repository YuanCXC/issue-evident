# 实验公共层

本目录是实验侧的地基：把一份实验 JSON、一份任务数据集、一个修复前仓库快照和 `src` 的在线定位能力组装成**一次可复现、可逐任务落盘、带产物清单**的运行批次。它在流水线中的位置是「配置／数据 → 组装 → 逐任务运行 → 产物」这一段，本身不做算法定位（在 `src`），也不做 Gold 与指标（在 [`exp/evaluation`](../evaluation/README.md)）。

[`exp/main/run.py`](../main/run.py)、[`exp/benchmark/run.py`](../benchmark/run.py)、[`exp/optimization/run.py`](../optimization/run.py)、[`exp/optimization/cache.py`](../optimization/cache.py)、[`exp/optimization/terminal.py`](../optimization/terminal.py) 以及 `exp/research/*` 的几十个研究入口都复用这里的同一套读取、组装、落盘和清单口径；`exp/evaluation/replay.py` 与 `exp/benchmark/report.py` 复用其中的数据读取与版本记录。这样做的直接后果是：**一次运行的产物形状在所有入口一致**，比较与重评才能跨入口成立。

约定与全项目一致（见根 [README](../../README.md) 与 [CLAUDE.md](../../CLAUDE.md)）：中文注释与日志；`src` 不 import `exp`；模型地址、密钥、模型名只从 `.env` 读取，实验 JSON 里出现即被拒绝。

## 1. 文件职责

| 文件 | 关键符号 | 做什么 | 谁调用它 |
| --- | --- | --- | --- |
| `__init__.py` | —— | 只有一句中文包说明，**不做任何再导出**；调用方一律写完整模块路径 `from exp.common.datasets import ...` | 全部实验入口 |
| `config.py` | `load_config`、`runtime_options` | 读实验 JSON，拒绝未知字段，相对路径按 JSON 所在目录解析，用 `RuntimeOptions` 的数据类字段名校验 `runtime` | `main/run.py`、`benchmark/run.py`、`optimization/run.py`、`optimization/cache.py`、`optimization/terminal.py`、`optimization/fileentry.py`、`optimization/inventory.py`、若干 `research/*/run*.py`、`tests/test_api.py`、`tests/test_experiments.py` |
| `datasets.py` | `ONLINE_FIELDS`、`normalized_text`、`RequirementIndex`、`TaskInput`、`dataset_rows`、`iter_task_inputs` | 只读数据适配：在线白名单、已有需求注入、split／实例清单／limit 过滤；`patch` 只在显式要求时作为离线字段返回 | `runner.py`、`protocol.py`（取 `ONLINE_FIELDS`）、`evaluation/replay.py`、`benchmark/cohort.py`、`responsibility/freeze.py`、`responsibility/evaluate.py`、`reproduction/run.py`、`reproduction/live.py`、`optimization/{coverage,failures,feedback,inventory,inventory_evaluate,terminal,run}.py`、`scripts/live_metrics.py`、`research/*` |
| `components.py` | `create_localizer` | 决定是否读取 `.env`、构造 `ApiSettings`，并把快照运行时、已校验参数、trace 目录交给 `src` 的 `Localizer` | `runner.py`、`tests/test_skeleton.py` |
| `manifest.py` | `SOURCE_DIGEST_PROTOCOL`、`source_files`、`file_version`、`source_digest`、`write_json`、`build_manifest` | 计算现行源码摘要、记录输入文件版本、写出统一格式的 JSON 产物、组装 manifest | `runner.py`、`evaluation/replay.py`、`benchmark/report.py`、`optimization/{cache,failures,feedback,coverage,inventory,inventory_evaluate,terminal,run}.py`、`research/*` 大量脚本 |
| `protocol.py` | `OUTPUT_PROTOCOL`、`output_protocol` | 冻结主次输出、在线输入白名单、禁止在线字段、质量指标集合与需求来源坦白，供 manifest 落盘 | `manifest.py`、`optimization/cache.py`、`optimization/terminal.py` |
| `entities.py` | `canonical_key` | 跨评价与审计复用的 AST 实体标识规范化：把符号补全为完整限定名与声明行，失败时保留原键 | `tests/test_entities.py`、`research/stop_correctness_20261031/audit.py`、`research/fact_replacement_20261031/study.py` |
| `runner.py` | `run` | 一次批次的主流程：建产物目录、逐任务落盘、失败单列、离线 Gold、汇总与效率账本、清单收尾 | `main/run.py`、`benchmark/run.py`、`optimization/run.py`、`optimization/cache.py`、`tests/test_experiments.py`、`tests/test_selection.py`、`research/{behavior_skeleton_20261027,behavior_skeleton_v2_20261028,adaptive_coupling_20261027,attribution_20261028,skeleton-integration-20261026,skeleton_replacement_20261026,iteration83}` 等研究入口 |

## 2. 实验 JSON 支持的字段与校验口径

### 2.1 顶层字段

`load_config` 只接受这九个键：`database`、`tasks`、`output`、`requirements`、`split`、`limit`、`evaluation`、`runtime`、`benchmark_manifest`。多出任何键直接报「实验 JSON 包含未知字段；API 地址、密钥和模型配置统一放在 env」——这是[CLAUDE.md 第 7 条](../../CLAUDE.md)的机械执行点，不是提示；`tests/test_api.py::test_experiment_json_rejects_api_configuration` 断言这份含 `models.api_key` 的配置被拒绝，且报错正文里不出现密钥值本身。

- 必填：`database`、`tasks`、`output`。判断用 `data.get(field)` 的真值，因此空字符串、`null`、`0` 都算缺失，报「实验配置缺少 <字段>」。
- 可选：`requirements`（已有需求 JSONL）、`benchmark_manifest`（官方名单，只有 `benchmark/run.py` 使用）、`split`、`limit`、`evaluation`、`runtime`。
- 路径解析基准是**配置文件自身所在目录**，不是当前工作目录：`database`、`tasks`、`output`、`requirements`、`benchmark_manifest` 五项若是相对路径，都相对 JSON 文件目录求绝对路径（所以 `[default.json](../main/default.json)` 里写 `../../data/...` 与 `../results/main`）。绝对路径只做一次 `resolve()`。
- `split`／`limit`／`evaluation` 在此处**不做类型校验**，交给使用方：`limit` 由 `iter_task_inputs` 要求大于零，`evaluation` 在 `runner` 里按真值使用。
- 载入时立即调用一次 `runtime_options(data.get("runtime", {}))` 提前报错，随后写入 `config["config_path"]` 供清单记录。

### 2.2 `runtime` 字段

`runtime_options` 的合法键就是 `RuntimeOptions` 的数据类字段名（写错会列出全部未知键名），值最终由 [`src/options.py`](../../src/options.py) 的 `__post_init__` 校验：正整数白名单（`recall_limit`、`inspect_batch`、`preview_lines`、`inspect_lines`、`preview_candidates`、`max_operations`、`max_inspected_tokens`、`max_output_tokens`、`file_output_k`、`entity_output_k`、`span_output_k`、`span_output_lines`、`file_owned_limit`、`file_route_limit`、`file_inventory_limit`、`gap_expand_budget`）、`max_seconds` 必须是有限正数、`output_min_score` 与 `min_action_value` 落在 `[0,1]`、若干枚举取值、`fact_search != "off"` 时必须保留 `entity_search`、`target_roles` 逐个转 `FileRole` 且不能为空。布尔字段（`entity_search`、`skeleton_selection`）要求真的是布尔值。

`exp` 侧不重复定义任何默认值：默认值只在 `src/options.py`，本目录的两个函数只做「键是否存在、值是否合法」的核对。当前可用键与默认值（照 `src/options.py` 逐条核对）：

| 键 | 默认值 | 键 | 默认值 |
| --- | --- | --- | --- |
| `recall_limit` | 30 | `feedback_mode` | `off` |
| `inspect_batch` | 2 | `feedback_pool` | `history` |
| `preview_lines` | 12 | `entity_search` | `true` |
| `inspect_lines` | 80 | `skeleton_selection` | `false` |
| `preview_candidates` | 4 | `fact_search` | `off` |
| `max_operations` | 80 | `score_cache_mode` | `shared` |
| `max_inspected_tokens` | 16000 | `preview_scope` | `problem` |
| `max_seconds` | 120.0 | `state_sharing` | `none` |
| `file_output_k` | 5 | `gap_mode` | `off` |
| `entity_output_k` | 10 | `requirement_mode` | `parsed` |
| `span_output_k` | 20 | `query_mode` | `single` |
| `span_output_lines` | 100 | `relation_mode` | `off` |
| `output_min_score` | 0.12 | `file_anchor_mode` | `off` |
| `min_action_value` | 0.15 | `gap_expand_mode` | `off` |
| `target_roles` | `["SOURCE"]` | `file_owned_limit`／`file_route_limit`／`file_inventory_limit`／`gap_expand_budget` | 2／6／60／3 |
| `scorer_mode` | `rule` | `max_output_tokens` | 8192 |
| `control_mode` | `single_path` | | |

`control_mode` 可选 `single_path`／`frontier_single`／`lookahead`；`scorer_mode` 可选 `rule`／`discriminative`；`feedback_mode` 可选 `off`／`selective`／`always`；`feedback_pool` 可选 `current`／`history`；`fact_search` 可选 `off`／`entity`／`span`；`gap_mode` 可选 `off`／`guided`／`guided_query`／`guided_full`／`targeted`。JSON 里 `target_roles` 写字符串数组即可，取值见 [`src/contracts.py`](../../src/contracts.py) 的 `FileRole`（`SOURCE`、`TEST`、`DOC`、`CONFIG`、`SCHEMA`、`OTHER`）。

## 3. 任务输入与需求适配

`ONLINE_FIELDS = ("instance_id", "repo", "base_commit", "problem_statement", "requirements")` 是在线对象的**唯一**字段来源；`dataset_rows` 从 JSONL 或 Parquet 只挑这些键（外加用于过滤的 `split`，以及 `include_patch=True` 时的 `patch`），其余列一律不进入内存行。禁止在线出现的 `gold`、`patch`、`test_patch`、`hints`、`hints_text` 由 `protocol.output_protocol()` 显式登记，patch 只能作为 `TaskInput.gold_patch` 这个离线字段存在，绝不会被塞进 `online`。

`iter_task_inputs` 的处理顺序是代码事实，值得按顺序记：

1. `limit <= 0` 抛错。
2. 逐行读入；若调用方给了 `split` **且该行有 `split` 字段**才比较——没有 `split` 列的数据集不会被过滤掉。
3. `instance_ids` 过滤。注意这里用的是 `if instance_ids`，空集合在 Python 意义上为假、等于不过滤；「显式清单不能为空」的检查在 `runner.run` 入口做。
4. 行内没有 `requirements` 且提供了需求文件时，用 `RequirementIndex.resolve` 注入。
5. 产出一条才计数，达到 `limit` 立即停止。

`RequirementIndex` 维护两张表：按 `instance_id` 的实例表，按 `normalized_text(problem_statement)`（`" ".join(value.split())`，即所有空白折叠为单空格）的正文表。同一正文出现多版本时，保留 `task_id` 字典序最小的一条；没有 `instance_id` 的行只进正文表。`resolve` 的口径是：先按实例 ID 命中，**若命中的记录正文与任务正文不一致就直接报错**（「需求记录的实例 ID 与 Issue 正文不一致」），不做静默降级；实例表没命中才退回正文匹配；都没有就返回空列表，由 `src` 侧的需求适配继续处理。

Parquet 分支是延迟 `import pyarrow.parquet`，批次大小固定 64 且只请求存在的列。按 [CLAUDE.md 第 7 条](../../CLAUDE.md)，指定的 `evident-agent` 环境当前**没有** pyarrow，因此这条分支在本机上未被运行验证；默认 JSONL 分支只用标准库。

## 4. 组件组装与 `.env` 边界

`create_localizer` 只在三种情况下读取 env：`scorer_mode == "discriminative"`、`feedback_mode != "off"`、`skeleton_selection` 为真。其他情况（默认的规则模式）`api_settings` 保持 `None`，既不打开 `.env` 也不建 HTTP 客户端——`tests/test_experiments.py` 里用一个内容是乱码的 env 文件断言这条路径仍然跑通（`manifest["models"]["transport"] == "none"`、`manifest["scorer"] == "rule-continuous-v2"`）。

默认 env 路径由 `Path(__file__).resolve().parents[2] / ".env"` 得出，即仓库根 `.env`（模板见 [`.env.example`](../../.env.example)）；命令行 `--env` 传入的路径优先。`ApiSettings.from_env` 会读取 LLM／EMBEDDING／RERANK 三套独立配置，但**具体某个角色是否完整要等到真正发请求时**由 `src/infra/api.py` 的 `require()` 检查，缺失即中文报错、不更换提供商、不回退到别的角色凭据。trace 目录固定为 `<本次产物目录>/traces`。

## 5. 结果如何逐任务落盘

`run(config, instance_ids=None, env_path=None, benchmark=None)` 是唯一的批次流程：

- 产物目录名是 `<UTC %Y%m%dT%H%M%SZ>-<uuid4 前 8 位 hex>`，建在 `config["output"]` 之下；`mkdir(parents=True, exist_ok=False)`，所以**同名目录存在即失败，已有产物不会被覆盖**。
- 建目录后立刻写一次 `manifest.json`（状态 `running`）。
- `results.jsonl` 以 `"x"` 独占模式打开，每条记录写完就 `flush()` 并记一条中文日志。中途异常或进程被杀时，已写入的任务仍在文件里。
- 快照库以 `RepositoryRuntime(config["database"])` 上下文打开，`Localizer` 在整批中复用（模型缓存、源码缓存因此跨任务共享，见 `src/README.md`）。
- 每个任务先 `localizer.localize(sample.online).to_dict()`。任何异常都被收成一条 `status="runtime_failure"` 记录，带 `error_type`、`error`、`repo`、`base_commit`；只有 `LocalizationFailure` 才带上已发生的 `usage` 与 `trace_reference`，其他异常这两项分别为 `{}` 与 `null`。失败不会中断整批，只记 `logger.error`。
- 只有 `status == "completed"` 且 `config["evaluation"]` 为真时才离线构建 Gold：`build_gold(sample.gold_patch, repository.bind(repo, base_commit), options.target_roles)`，再把 `evaluation_fields` 的结果并进同一条记录。patch 缺失或 Gold 解析失败写 `gold_status="error"` 与 `gold_error`，预测本身保留。
- 若传了显式 `instance_ids`，收尾核对「记录条数与实例集合都等于请求清单」，否则抛「实际运行实例与请求清单不一致，不能把缺失任务当作完成」。
- 正常收尾依次写 `efficiency.json`、`summary.json`，并把 `status="completed"`、`summary`、`efficiency`、`completed_at` 回写进 `manifest.json`。
- 任何未捕获异常走失败分支：manifest 记 `status="failed"`、`error`、`attempted`，并用已经收集到的部分记录写出 `summary.json`，然后把异常重抛给入口。

最终一次目录里的产物固定为 `manifest.json`、`results.jsonl`、`summary.json`、`efficiency.json`、`traces/`（`benchmark/run.py` 还会追加 `preflight.json`，`optimization/run.py` 追加 `analysis.json`／`feedback.json`／`comparison.json`）。`write_json` 统一用 `ensure_ascii=False`、缩进 2、`default=str`、结尾换行。

## 6. manifest 记录什么、不记录什么

`build_manifest` 产出：`status`、`source_sha256`、`config`（整份配置，含解析后的路径与 `config_path`）、`source_digest_protocol`、`metric_protocol`、`output_protocol`、`runtime`（`asdict(options)`，即全部实际生效参数）、`scorer`、`inputs`。`runner.run` 再补 `instance_ids`（清单模式下的实际实例，否则 `null`）、可选 `benchmark`（数据集名、条数、名单 SHA-256、分片编号与总数、`--set` 覆盖项）、`models`、结束状态相关字段。

- **源码摘要口径** `src-and-active-exp-v2`：只收集 `<root>/src` 与 `<root>/exp` 下的 `*.py`；遇到目录名为 `results`、`research`、`_tmp`、`__pycache__` 就整个跳过，因此运行副本和负结果归档不会改变现行源码身份；摘要按「相对 POSIX 路径 + 文件字节」滚动 SHA-256。它**不哈希** `data/` 里的快照库或数据集内容。
- **输入版本口径** `file_version` 记录解析后的绝对路径、`size`、`mtime_ns`，是元数据而不是内容散列；`evaluation/replay.py` 用它来拒绝「数据版本与原运行不同」的重评。
- **模型身份** `models` 来自 `Localizer.model_metadata()`：规则模式给出 `{"scorer": RuleScorer.model_id, "transport": "none"}`；API 模式给出 `transport: "api"` 和每个角色的 `model`、`api_path`、超时、重试、重试间隔、推理档位、上下文窗口、`configured` 布尔值，以及 `provider_id`——那是 base_url 的 24 位散列前缀（`src/contracts.py` 的 `identity`），不是地址本身。组装出定位器后，`runner` 会用 `models["scorer"]` 覆盖 `build_manifest` 里先写的那个 `scorer` 值（规则模式下两者相同，API 模式下从 `api-discriminative` 换成实际的「模型名@api-服务摘要」）。
- **不记录**：API Key、完整连接地址、`.env` 正文、计费单价与费用（`runner` 调用 `summarize_efficiency` 时不传 `pricing`，所以产物里 `cost.total` 恒为 `null`）、任务级 patch 或 Gold 内容、Git 提交号（`base_commit` 只是逐任务的数据字段，manifest 里没有任何仓库提交散列）。

## 7. 输出协议

`protocol.py` 把 `file-repair-entity-v1` 冻结成一段可核对的声明：主输出是 `rankings.files` 与 `rankings.functions`，辅助证据是 `spans`；修复实体只算 `function` 与 `method`，类的作用写明是「导航与上下文，作者含类指标另列」；`ranking_scope` 为 `inspected`，即排名范围是本次搜索实际检查过且符合输出准入的位置，不是全仓库实体；在线字段与禁止字段照第 3 节；质量指标为 `recall`、`ndcg`、`mrr`、`map`、`precision`。它还登记了一句坦白：`requirements_provenance` —— 现有需求的原生成记录已丢失、来源无法独立追溯，因此保持现有输入、**不声称审计已通过**。这段内容只被写进 manifest 与研究对照产物，在线模块不读取它。

## 8. 实体标识规范化

`canonical_key(runtime, path, symbol, start_line)` 返回 `(path, symbol, start_line)` 三元组，规则按代码顺序：

1. `runtime.syntax.parse(path)` 抛异常或解析状态不是 `success`，原样返回传入的三元组（评价层必须保留无法解析的路径，不假装规范化成功）。
2. 存在某个 AST 单元的 `qualified_name` 恰等于给定符号、且行号落在该单元区间内，直接采用该单元的完整名与**声明起始行**。这一步是「先信任已与 AST 一致的显式身份」，避免把类／方法的身份改写成内层实体身份。
3. 否则用 `parsed.entity_at(line)` 定位该行所属单元（`start_line` 为空按第 1 行处理）：裸符号（不含点）必须等于单元短名；带限定符的符号必须确实是该单元完整名的后缀。满足才补全为完整限定名与声明行。
4. 都不满足则保留原键。

口径要点：不能按字符串后缀合并不同作用域的同名函数；规范化后的行号是**声明行**而不是命中行。它被审计与评价共用，就是为了把「同一实体的不同写法」折到同一键上，同时不伪造身份。

## 9. 依赖方向

```text
src（localizer / options / repository.runtime / infra.api / ranking.scorer）
        ↑
exp/common/{config,datasets,components,manifest,protocol,entities}
        ↑
exp/common/runner  ──→  exp/evaluation/{gold,metrics,efficiency}
        ↑
exp/main/run.py、exp/benchmark/run.py、exp/optimization/{run,cache,terminal}.py、exp/research/*/…
```

本目录内部依赖为：`runner → components / config / datasets / manifest`，`manifest → protocol` 与 `exp.evaluation.metrics`（只取 `METRIC_PROTOCOL` 常量），`protocol → datasets`（只取 `ONLINE_FIELDS`），`config → src.options`。`datasets`、`entities`、`config` 不反向依赖 `runner`，也不 import `exp.optimization`／`exp.research`。`src` 从不 import 本目录。

## 10. 运行与验证

本层没有独立命令行入口，改动后按项目约定通过参考入口与单元测试验证：

```powershell
conda activate evident-agent
$env:PYTHONPATH='src;.'
python -B exp/main/run.py --limit 3 --evaluate
python -B -m unittest exp.tests.test_experiments exp.tests.test_api exp.tests.test_entities exp.tests.test_benchmark -q
python -B -m unittest discover -s exp/tests -t . -v
```

`exp/main/run.py`、`exp/benchmark/run.py`、`exp/optimization/run.py` 三个入口都在文件顶部把 `<仓库根>/src` 与仓库根插入 `sys.path`，因此不设 `PYTHONPATH` 也能起来；但 [根 README](../../README.md) 与 [CLAUDE.md](../../CLAUDE.md) 的统一约定是 `PYTHONPATH='src;.'`，直接 `python -B -m unittest discover -s exp/tests -t .` 依赖它。`tests/test_experiments.py` 覆盖源码摘要排除产物目录、规则模式不读 env、API 模式密钥不落到任何产物、需求正文／实例连接与 patch 分离、失败任务与 `efficiency.json` 一致性；`tests/test_entities.py` 覆盖第 8 节规则。

需要如实记录的当前状态（2026-10-31 在本机 `evident-agent` 环境实测）：上面那条定向命令跑出 39 项、1 个失败；全量 `discover` 跑出 252 项、2 个导入错误、2 个失败。导入错误来自 `tests/test_baseline.py`（`No module named 'exp.baseline.common'`）与 `tests/test_replay.py`（`No module named 'exp.baseline.report'`）；两个失败分别是 `tests/test_experiments.py::test_api_experiment_loads_env_and_keeps_secrets_out_of_manifest`（断言 `api.call_count > 0` 未满足，即该夹具运行里重排请求计数为 0）和 `tests/test_terminal.py::test_runner_counts_shared_search_once_and_reads_gold_after_online_calls`。这些与本地未提交的 `src` 改动同时存在，**失败原因未在本目录代码中确认**，不应把它们读成通过。

## 11. 边界与已知坑

- Parquet 输入分支**未在代码运行中验证**：指定环境缺 pyarrow（[CLAUDE.md 第 7 条](../../CLAUDE.md)）。
- `limit` 与 `--instance-id` 同时使用会失败：清单核对要求「跑出来的实例集合 == 请求集合」，而 `limit` 会提前截断迭代。要么只用清单，要么只用 limit。
- `datasets.iter_task_inputs` 对空 `instance_ids` 是「不过滤」，语义与 `runner.run` 的「显式空清单直接报错」不同，跨入口传参时不要依赖前者。
- 读需求 JSONL 时，`resolve` 直接取行的 `problem_statement` 与 `requirements` 键；缺键会在适配阶段抛 `KeyError`，本层没有额外的容错。
- `runner.run` 假定结果字典有 `status` 键（在线层的 `LocalizationResult` 默认为 `completed`），历史产物若缺键会抛 `KeyError` 而不是被归类为失败。
- `exp/baseline/` 目前是**空目录**（`exp/baseline/report.py`、`__init__.py` 与各方法实现已在工作区删除，Git 提交 `094d75c` 删除了该目录下 51 个文件），[根 `exp/README.md`](../README.md) 与 [`src/README.md`](../../src/README.md) 第 7 节的目录树里仍写着它；`tests/test_baseline.py`、`tests/test_replay.py` 仍按旧路径 import，因此这两只测试文件当前载入即失败。本目录不依赖它。
- 本 README 未涉及的实验专属机制（固定抽样、`--set` 单变量覆盖、分片与缺片拒绝、成对比较）分别见 [`benchmark/README.md`](../benchmark/README.md) 与 [`optimization`](../optimization/run.py) 各入口自身。
