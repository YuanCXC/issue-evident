# 参考定位入口

`exp/main` 是项目里最小的**可运行参考入口**：读一份同目录的实验 JSON，走 [`exp/common`](../common/README.md) 的校验、数据适配与组装，调用 [`src`](../../src/README.md) 的在线定位器，可选地用 [`exp/evaluation`](../evaluation/README.md) 离线打 Gold 与指标。它在流水线中处在「配置 → 组装 → 逐任务运行 → 产物」这一环的执行端，本身不实现任何机制：`run.py` 只做 argparse、把命令行覆盖并进配置、调用 `exp.common.runner.run`。

`default.json` 是**规则评分、单路径、零生成调用**的流程参考；`optimized.json` 是同一数据集、同一检索预算下启用 API 判别式重排与按需终端语义选择的优化配置。[`exp/README.md`](../README.md) 明确「数值是开发参考配置，未作为论文正式配置冻结」；正式基准在 [`exp/benchmark`](../benchmark/README.md)，固定开发样本与机制对照在 [`exp/optimization`](../optimization/run.py)。

## 1. 文件职责

| 文件 | 关键符号／内容 | 做什么 | 谁使用它 |
| --- | --- | --- | --- |
| `__init__.py` | 一句中文包说明（「当前参考定位入口」） | 只声明包，不做再导出 | —— |
| `run.py` | `main(argv)`、`PROJECT_ROOT` | 入口：注入 `sys.path`、解析参数、把覆盖写进配置、调用 `runner.run`、异常归一为退出码 1 | 人工命令行；[根 README](../../README.md)「运行与验证」与 [`exp/README.md`](../README.md) 的运行配方都直接引用它 |
| `default.json` | 顶层 8 个键 + 19 个 `runtime` 键 | 规则模式参考配置（`scorer_mode=rule`、`feedback_mode=off`、`limit=3`） | `run.py` 的 `--config` 默认值；仓库内没有代码或测试按字面路径读取这两份 JSON，配置结构的校验在运行时由 `load_config`／`runtime_options` 执行 |
| `optimized.json` | 同结构，`scorer_mode=discriminative`、`feedback_mode=selective`、`feedback_pool=history`、`max_seconds=600` | 优化参考配置，要求 `.env` 的 `RERANK_*` 完整 | `run.py --config exp/main/optimized.json`；`exp/README.md` 关于 50 条真实对照的说明指向它 |

`run.py` 的模块内顺序：`PROJECT_ROOT = Path(__file__).resolve().parents[2]`，先把 `<root>/src` 和 `<root>` 插入 `sys.path`，再 import `exp.common.config.load_config` 与 `exp.common.runner.run`。日志用 `logging.basicConfig`，级别 `INFO`，格式 `%(asctime)s %(levelname)s %(name)s：%(message)s`，符合 [CLAUDE.md 第 1、4 条](../../CLAUDE.md) 的中文输出约定；`main` 正常返回 0，任何异常统一 `logger.exception("实验入口运行失败")` 后返回 1（不抛栈给 shell）。

## 2. 命令行参数（逐个核对自 `run.py`）

| 参数 | 形式 | 落到哪里 | 说明 |
| --- | --- | --- | --- |
| `--config` | `Path`，默认与本文件同名的 `default.json` | `load_config` 的入口 | 相对路径按当前工作目录解析后再求绝对 |
| `--limit` | `int` | `config["limit"]` | 本次任务上限；`<= 0` 由 `exp.common.datasets.iter_task_inputs` 报「任务上限必须大于零」 |
| `--instance-id` | `action="append"`，可重复 | `run(config, instance_ids=set(...))` | 指定实例清单；空列表按 `None` 处理。清单模式下收尾会核对「实际运行实例 == 请求清单」 |
| `--evaluate` | `store_true` | `config["evaluation"] = True` | 在 `exp` 侧读取 `patch` 字段并离线构建 Gold、算指标；不加该开关时不读 patch |
| `--output` | `Path` | `config["output"] = str(args.output.resolve())` | 产物**父目录**；注意它是相对当前工作目录解析，而 JSON 里的相对 `output` 相对配置文件目录解析 |
| `--env` | `Path`，默认仓库根 `.env` | 第三个位置参数传给 `runner.run` → `create_localizer(env_path=...)` | 各模型角色的 API 配置所在 env 文件；规则模式仍然传但不会读取其内容 |
| `--scorer-mode` | `choices=("rule", "discriminative")` | `config["runtime"]["scorer_mode"]` | 规则排序或 API 判别式重排；`discriminative` 要求 env 的 `RERANK_*` 完整 |
| `--feedback-mode` | `choices=("off", "selective", "always")` | `config["runtime"]["feedback_mode"]` | 关闭生成调用／按需已读实体语义选择／门控消融 |
| `--max-operations` | `int` | `config["runtime"]["max_operations"]` | 任务级控制操作安全上限 |
| `--max-inspected-tokens` | `int` | `config["runtime"]["max_inspected_tokens"]` | 任务级唯一源码词法 token 上限 |

本入口**没有**的参数，别凭其他入口的经验臆造：`--split`、`--scorer-mode`／`--feedback-mode` 之外的运行开关（如 `--feedback-pool`、`--control-mode`、`--entity-search`、`--skeleton-selection`、`--fact-search`、`--gap-mode`、`--requirement-mode`、`--query-mode`、`--state-sharing`、`--preview-scope`）、`--set NAME=VALUE` 单变量覆盖、`--preflight`、`--shard-index/--shard-count`、`--label/--compare`。这些要么只能改 JSON，要么要去对应入口：`--set` 与 `--preflight` 属于 [`exp/benchmark/run.py`](../benchmark/run.py)，`--label/--compare` 属于 [`exp/optimization/run.py`](../optimization/run.py)。凡写进 `runtime` 的键与取值组合，合法性统一由 `exp.common.config.runtime_options` → `src/options.py` 的 `__post_init__` 检查，未知 runtime 键会把全部未知名一起列出。

## 3. 两份配置的实际内容

顶层键（两份相同，除 `output`）：

| 键 | 值 | 效果 |
| --- | --- | --- |
| `database` | `../../data/原始数据/repository_runtime_train_dev.sqlite3` | 修复前快照库，只读 |
| `tasks` | `../../data/原始数据/SWE-bench/jsonl/dev.jsonl` | 任务数据集（225 行） |
| `requirements` | `../../data/处理数据/需求处理数据-type/requirements_all.jsonl` | 已有需求，按规范化正文连接 |
| `split` | `"dev"` | 见下方「`split` 的实际效果」 |
| `limit` | `3` | 默认只跑前三行 |
| `output` | `../results/main` ／ `../results/optimized` | 产物父目录 |
| `evaluation` | `false` | 默认不打 Gold；`--evaluate` 打开 |
| `runtime` | 见下表 | 定位与预算参数 |

`runtime` 逐项（`default.json` / `optimized.json`，括号内是 `src/options.py` 的默认值）：

| 参数 | default | optimized | 参数 | default | optimized |
| --- | --- | --- | --- | --- | --- |
| `recall_limit` | 30 | 30 | `span_output_lines` | 100 | 100 |
| `inspect_batch` | 2 | 2 | `output_min_score` | 0.12 | 0.12 |
| `preview_lines` | 12 | 12 | `min_action_value` | 0.15 | 0.15 |
| `inspect_lines` | 80 | 80 | `target_roles` | `["SOURCE"]` | `["SOURCE"]` |
| `preview_candidates` | 4 | 4 | `scorer_mode` | `rule` | **`discriminative`** |
| `max_operations` | 80 | 80 | `control_mode` | `single_path` | `single_path` |
| `max_inspected_tokens` | 16000 | 16000 | `feedback_mode` | `off` | **`selective`** |
| `max_seconds` | 120 | **600** | `entity_search` | `true` | `true` |
| `file_output_k` | 5 | 5 | `feedback_pool` | 未写（默认 `history`） | `history` |
| `entity_output_k` | 10 | 10 | | | |
| `span_output_k` | 20 | 20 | | | |

由此可以确定地说：`default.json` 写出的 19 个 runtime 取值**恰好等于**数据类默认值，是显式固定而非覆盖；两份配置的实际差异只有 `scorer_mode`、`feedback_mode`、`max_seconds` 和产物目录四项，`feedback_pool` 只是把默认值写了出来。两份配置都**没有**启用 `skeleton_selection`、`fact_search`、`gap_mode`、`state_sharing`、`requirement_mode`、`query_mode`、`relation_mode`、`file_anchor_mode`、`gap_expand_mode`、`preview_scope`、`score_cache_mode`，全部取默认（关闭／现行行为）；`max_output_tokens` 也未写，取 `DEFAULT_OUTPUT_TOKENS = 8192`。

## 4. 数据输入的实际口径

以下三点已用本仓库真实文件跑过只读适配代码确认：

- **`split` 的实际效果**：`dev.jsonl` 的 225 行都**没有** `split` 字段，而 `iter_task_inputs` 只在「调用方给了 `split` 且该行自带 `split`」时才比较，所以这里的 `"dev"` 不构成过滤，`limit: 3` 取的是文件的前三行（`sqlfluff__sqlfluff-4764`、`sqlfluff__sqlfluff-2862`、`sqlfluff__sqlfluff-2336`）；换成自带 `split` 列的数据集时该项立即生效。
- **需求来源**：`requirements_all.jsonl` 的行只有 `task_id`、`problem_statement`、`requirements` 三键，**不含 `instance_id`**，因此 `RequirementIndex` 的实例表为空，注入完全走「规范化正文（所有空白折叠为单空格）匹配、多版本按 `task_id` 字典序取最小」这条路；上述三题分别拿到 3／4／3 条需求。需求文件缺失或正文不匹配时返回空列表，由 `src` 侧适配继续，不新增模型请求。
- **在线白名单**：`dev.jsonl` 的 225 行键集合完全一致，共 12 个键，除白名单外还带 `patch`、`test_patch`、`hints_text`、`FAIL_TO_PASS`、`PASS_TO_PASS`、`environment_setup_commit`、`created_at`、`version`，但 `TaskInput.online` 的键恰好只有 `instance_id`、`repo`、`base_commit`、`problem_statement`、`requirements` 五个；`patch` 只有在 `--evaluate`（即 `include_patch=True`）时作为 `gold_patch` 单独交付，且 Gold 一定在该任务定位完成之后才构建。

`evaluation` 打开后，若某任务完成但数据行缺 `patch`，`runner` 会把该条记为 `gold_status="error"`、`gold_error="评价模式缺少离线 patch 字段"`，预测仍保留；运行失败的任务不参与 Gold 构建。

## 5. 运行

```powershell
conda activate evident-agent
$env:PYTHONPATH='src;.'
python -B exp/main/run.py --limit 3 --evaluate
python -B exp/main/run.py --scorer-mode discriminative --limit 3 --evaluate
python -B exp/main/run.py --config exp/main/optimized.json --evaluate
python -B exp/main/run.py --instance-id sqlfluff__sqlfluff-4764 --evaluate --output exp/results/main
```

产物落在配置 `output`（或 `--output`）之下，每次新建 `<UTC时间戳>-<8位hex>` 独立目录，内含 `manifest.json`、`results.jsonl`、`summary.json`、`efficiency.json` 与 `traces/`；已存在的目录不会被覆盖，逐任务结果写一行 flush 一行。落盘与清单细节见 [`exp/common/README.md`](../common/README.md) 第 5、6 节，指标与效率口径见 [`exp/evaluation/README.md`](../evaluation/README.md)。规则模式（默认 `default.json`、且不加 `--scorer-mode`／`--feedback-mode`）不读取 `.env`、不发任何模型请求；`--scorer-mode discriminative` 与 `--feedback-mode selective／always` 才要求 env 中对应角色配置完整，模板见 [`.env.example`](../../.env.example)，契约见[模型 API 统一配置](../../docs/模型API统一配置-2026.10.4.md)。

验证改动是否破坏本入口：

```powershell
python -B -m unittest exp.tests.test_experiments exp.tests.test_api -q
python -B -m unittest discover -s exp/tests -t . -v
```

`run.py` 自带 `sys.path` 注入，因此单条命令不设 `PYTHONPATH` 也能起来；但 `python -B -m unittest discover -s exp/tests -t .` 依赖项目约定的 `PYTHONPATH='src;.'`，两条约定按 [根 README](../../README.md)「运行与验证」执行。2026-10-31 实测：`exp.tests.test_experiments` 与 `exp.tests.test_api` 共 28 项中 1 项失败（`test_api_experiment_loads_env_and_keeps_secrets_out_of_manifest` 的 `api.call_count > 0` 断言），全量 `exp/tests` 为 252 项、2 个导入错误、2 个失败；规则模式用例（`test_rule_experiment_does_not_require_env`，直接验证本目录 `default.json` 的 `rule` + `off` 组合不读 env）通过。失败原因未在本目录代码中确认，详见 [`exp/common/README.md`](../common/README.md) 第 10 节。

## 6. 边界与坑

- **数值不是正式成绩**：默认 `limit: 3` 只是快速回归，`exp/README.md` 明确 default.json 的数字是开发参考；正式对比要用 [`benchmark/lite.json`](../benchmark/lite.json)、`benchmark/verified.json` 或 `optimization` 的固定样本集，开发子集成绩不得与完整基准混用。
- **`--instance-id` 与 `--limit` 不要同时用**：清单校验要求「跑出的实例集合等于请求清单」，`--limit` 会提前截断迭代，从而触发「实际运行实例与请求清单不一致，不能把缺失任务当作完成」。
- **优化配置的生成成本不等于省成本**：`optimized.json` 采用 `feedback_mode=selective`，但 [`exp/README.md`](../README.md) 记录的 50 条真实对照没有触发跳过，不能据此宣称生成调用减少；`feedback_pool=history` 依赖候选决策记忆池，与 `current` 的对照另见历史轮次记录。
- **`--scorer-mode discriminative` 要求 RERANK 完整**：重排失败按 `exp/README.md` 的口径明确失败，不静默换模型；`selective` 的语义反馈失败只登记 `feedback_failures`，保留基础结果。
- 本入口不做输入预检、不做分片、不出对照报告：这些能力分别在 `benchmark/run.py --preflight`、`--shard-index/--shard-count` 与 `benchmark/report.py`、`optimization/run.py --compare`。
- `runtime` 里的 `target_roles` 只能取 `FileRole` 成员名（`SOURCE`／`TEST`／`DOC`／`CONFIG`／`SCHEMA`／`OTHER`）；换成非 `SOURCE` 会同时改变在线输出准入与离线 Gold 的文件范围，属实验设计变更，不是本地路径调整。
- 已知与本目录相邻的失效引用：[`exp/README.md`](../README.md) 把离线重评入口写成 `baseline/report.py`，而 `exp/baseline/` 现为空目录，`exp/tests/test_replay.py` 仍 import `exp.baseline.report` 因而报 `ModuleNotFoundError`（该状态已在 [`exp/reproduction/README.md`](../reproduction/README.md) 末节记录为「2 个导入错误、2 个失败」）。本入口不依赖该模块，`--evaluate` 走的是 `exp/evaluation` 的现行构造器。
