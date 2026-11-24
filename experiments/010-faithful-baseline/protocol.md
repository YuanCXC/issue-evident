# 010 忠实复现预注册协议（运行前冻结，事后不改）

> 日期：2026-11-15。状态：**已冻结**。
> 依据：[有源码底座选型与忠实复现流程](../../docs/archive/2026-11-15-有源码底座选型与忠实复现流程.md) §5 / §6。
> 本文件只写判据与停止规则，不写性能结论。结论必须放在实验之后。

## 1. 口径（S0 冻结）

| 项 | 值 |
|---|---|
| 真值口径 | S1 `(path, qname)`，`GOLD_KEY="S1"` 常量，逐字不动 |
| Micro 分母 | 372 |
| Macro / MAP / MRR / NDCG 分母 | 294 |
| 函数级 all-hit 分母 | 294 |
| 文件级分母 | 300 |
| `KS` | `(1,3,5,6,8,10,20)` |
| `HISTORICAL_KS` | `(6,8,10,20)` |
| 输出预算 | `top_k=10` |
| 主指标顺序 | function recall@10 → NDCG@10 → file MRR → 多函数完整覆盖@10 → 调用 / 词元 / 时间 |

## 2. 底座身份

- 冻结 commit `5ce5888b9f149beaace393957a55ea8ee46c9f71`，`baselines/agentless/upstream/<commit>/`。
- 27 个作者文件 sha256 与 `source.json` 零不匹配（S1 已执行并记录）。
- 作者源码**不修改**；适配只允许三处：① `PROJECT_FILE_LOC/{iid}.json` 注入结构；② `OPENAI_BASE_URL` 指向 siliconflow OpenAI 兼容端点；③ vendored 依赖路径加入 `sys.path`。
- 参数按 [config/reproduction.json](../../baselines/agentless/config/reproduction.json) 与 `README_swebench.md` 三段命令逐项对齐。

## 3. 闸门 G0–G3

| 闸门 | 测什么 | 通过判据 | 未过动作 |
|---|---|---|---|
| **G0 结构闸门** | 逐阶段差异表每行标源码行号；参数清单与 `README_swebench` 三段命令逐项对齐；冻结 commit + 每文件 sha256 | 差异表 100% 有行号；参数零遗漏；`source.json` 齐；27 文件 hash 零不匹配 | **停止**，不得进入任何模型调用 |
| **G1 零调用闸门** | 作者 `--mock` 模式跑通 300 题（第 1、2 段） | 逐题 `prompt_tokens` 有值；`loc_outputs.jsonl` 9 字段零缺失；0 error 行；逐题可断点续跑 | 修适配层，重跑 G1；不改作者算法 |
| **G2 消融方向闸门** | 同一 Qwen3-8B / 同一 embedding 下复现作者消融的**单调方向**（`combine --top_n` 1 / 3 / 5、`--compress` 开关、`--irrelevant` 开关） | 方向与论文一致（不要求绝对值相等） | 报告方向不一致，禁止谈改造 |
| **G3 同口径量级闸门** | 忠实实现（**不加任何本项目机制**）在本项目 S1 / 372 / K=10 口径下的 function recall@10 | 显著高于旧 0.3306，且落在作者 v1.5 官方发布参考量级（File MRR 0.724938 / Function Recall@10 0.496061 是 beta 自有口径，仅作量级参照，不作同口径目标） | 判定适配层有 bug，**禁止进入 S6** |

G1 的 `--mock` 定义来自作者 `FL.py`：跳过模型调用但仍写 `prompt_tokens`。因此 G1 是**零 API**，可在无凭据条件下先跑通链路。

**修订（2026-11-15，用户只读核查后冻结评分契约，覆盖 §3 G3 旧判据）**：用户核查确认当前 `compare.py` 的分数不能直接用于 G3 判定，逐条冻结如下，事后不改：

1. **题号对齐与失败分类**：正式评分前必须校验 300 个 `instance_id` 齐全且唯一；对每类行单列计数：`ok=True` 成功、`ok=False` 且 `error` 含 429/重试上限 = **请求失败**、其余异常 = **执行失败**、缺失 = **未完成**。请求失败与未完成**不得当作空预测**，不得进入任何指标分子/分母；Micro 固定 372、Macro/All-hit 固定 294、文件级固定 300 只在「全部 300 题为成功行」时成立，否则报告必须同时给出「已完成子集」与「全量对齐后」两套数，且**只有后者可进 G3**。`--resume` 只认 `ok=True` 行，失败行必须重跑。
2. **去重与 Top K**：`project()` 产出的 `(path,qname)` 序列按首次出现**去重**后再截取 Top K；`ranking.py` 主指标实现（用户拍板）**不改**，重复项在评分入口消除，避免 `AP@K>1` / `NDCG@K>1`。
3. **不预截断**：函数级预测保留完整序列（含第 11–20 位）交给 `evaluate_ranked`；`@20` 与全排名 MRR/MBMR 必须用完整序列计算，`pred[:10]` 只用于最终交付榜单展示。
4. **投影完整**：按作者 `preprocess_data.py:143-220` 支持 `function: Q`、`function: Class.method`、`class: Class.method`（含点号走方法分支）、当前类上下文内裸方法名、`variable:`（S1 无函数级目标，跳过并计数）、`line:`（无作者 span 工具，跳过并计数）。每类投影数落盘，跳过的如实计数，不得静默丢弃。
5. **File MRR 与效率**：文件级指标用独立 `pred_files` 榜（不是函数榜投影）；`compare.py` 补 `file_mrr` / `file_hit@K`。`reproduce_live.py` 落盘每次真实 API 的 `prompt_tokens` / `completion_tokens` / `latency_s` / `call_count` 及逐题 `wall_s`，否则效率指标缺原始记录，不得报告调用/词元/延迟。
6. **多函数子集**：All-hit@10 除 294 题全量外，**必须另报 63 道多函数题**上的 All-hit（231 道单函数题的 All-hit 退化为 hit，不能代表多函数定位能力）。
7. **G3 可执行判据**（替代旧的「显著高于 0.3306 / 落在参考量级」模糊表述）：
   - 主指标 = 全量 300 题对齐后、S1/372 分母的 **function Micro Recall@10**；
   - 对照 = 既有 `runs/locator/20261114T1530-p1-int2` 的真模型 P1 结果（同 S1/372/K=10），配对到**同题同 gold**；
   - 检验 = 逐题命中数的 **McNemar 精确二项检验**（`src/evaluation/report.py` 的 `mcnemar` / `exact_binom_two_sided`），单侧 α=0.05，方向为「忠实底座优于旧 P1」；
   - 通过 = Micro Recall@10 **≥ 0.3306 + 0.01**（用户「提高 1% 就是巨大进步」阈值）**且** McNemar `p<0.05`；
   - 未过 = G3 FAIL，禁止进入 S6；负结果如实收尾，不补跑、不调参、不改题单；
   - 作者 v1.5 官方参考（File MRR 0.724938 / Function Recall@10 0.496061）是 **beta 自有口径**，只作量级参照，**不作为 G3 目标或判据**。
8. **提前评分禁止**：批次未到「300 题全为 `ok=True`」之前，任何 `compare.py` 输出只标「过程快照 / 非正式」，不得写进结论节，不得用于 G3。

**修订（2026-11-15，源码级核对）**：本文 §2 与 `baselines/agentless/config/reproduction.json` 初稿把 `combine --top_n` 写成 `3`，误把 README 三段命令的「相关元素窗口 `top_n=3`」当成了「文件票投票融合的 `top_n`」。读 beta `exp/reproduction/native.py:173-174` 的 `run_agentless()` 确认：**combine 是 `top_n=5`（top-5 投票融合）**，`localize_function_from_compressed_files(files[:3], ...)` 才是 3 文件窗口。二者是独立参数，已分别记为 `FAITHFUL.combine_top_n=5` 与 `FAITHFUL.related_top_n=3`。此更正属 G0「参数零遗漏」的范围，旧表述作历史快照保留。

另据 `native.py:135-185`，作者真实整合顺序为：`localize()` → `localize_irrelevant()` → `EmbeddingIndex(filter_type=given_files, chunk_size=512)` → `combine_file_level(top_n=5)` → `localize_function_from_compressed_files(files[:3], temperature 0→1, keep_old_order=False, compress_assign=True)` 最多 5 次 → `locations()`；**不执行行定位 / 修复**。`framework.install()` 把 `llama_index` 的 `OpenAIEmbedding` / `OpenAI` 替换为统一账本角色，`bridge_modules()` 把 `make_model` 替换为统一 decoder，`scaffold()` 屏蔽 `datasets.load_dataset`。这些是忠实复现 G3 批次必须复用的适配机制，不得自行重写作者算法。

**修订（2026-11-15，G3 执行器决策）**：读完 beta `exp/reproduction/native.py` / `framework.py` / `transport.py` / `run.py` 后确认，beta 复现框架是**运行时注入式适配**，不是跑作者 CLI：

- `scaffold()` 用 `ast` 剥离作者 import 并屏蔽 `datasets.load_dataset`；
- `bridge_modules()` 把 `agentless.util.model.make_model` 换成统一账本 decoder；
- `framework.install()` 把 `llama_index` 的 `OpenAIEmbedding` / `OpenAI` 换成只读 API 角色；
- `run_agentless()` 依次调用 `localize()` → `localize_irrelevant()` → `EmbeddingIndex` → `combine(top_n=5)` → `localize_function_from_compressed_files(files[:3], temp 0→1, keep_old_order=False)` 最多 5 次 → `locations()`；**不执行行定位 / 修复**。
- `native.py` 依赖 `infra` / `src/repository` / `exp.common` 等 beta 自有基础设施，`run.py:22` 把 `ROOT/src`、`ROOT`、vendored deps 加入 `sys.path` 才能导入。

据此 G3 执行器**只读调用 beta 的 `run.py run --methods agentless` 协议运行**，不迁移、不改写其框架，不把 beta 历史性能数字带进本工作区作判据。边界：调用范围仅限本次 G3 忠实复现；凭据读本工作区 `.env`；产物落 `runs/early-probes/010-faithful-baseline/<时间戳>/`；完成后按本工作区 S1 口径由 `compare.py` 重评。若 beta 协议运行在本环境不可导入，则 G3 记 NOT_RUN 并停止，不自行重写作者算法。

**修订（2026-11-15，实测边界冲突，覆盖上段 G3 执行决策）**：实测 beta `exp/reproduction/upstream.py:31-35` 的 `inside()` 要求 `--output` 必须位于 **beta 仓库内**，`run.py:97/284/511/558` 均调用它；`--cohort lite300` 读 beta 自己的 `LITE300` 常量（`run.py:48`），`--env-file` 默认 beta `.env`（`run.py:657`）。本工作区对 beta 的授权是**只读源码**，且产物归位规则要求落在 `runs/early-probes/010-faithful-baseline/`。因此**不启动 beta `run.py` 真模型批次**：不写 beta 工作区、不改其 `inside()`、不迁移其框架。G3 在 `verdict.json` 如实记 **NOT_RUN**，`S6_allowed=false`。G0 / S2 / G1 / S5 桥均为零 API，不受此限。真模型批次须在「跨工作区产物边界」明确后另立批次，不借本次授权放宽。上段「产物落本工作区」的设想作废，作历史快照保留。

**修订（2026-11-15，用户纠正「源码已放本工作区，为什么还跨工作区」，覆盖上两段 G3 决策）**：用户指出作者源码已冻结在 `baselines/agentless/upstream/`，`data/`、`.env`、`runs/` 均在本工作区，「跨工作区」不是客观边界，而是我错误地把 beta 的 `run.py` 选作执行器所致。据此改为**本工作区自足执行**：

- `src/faithful/bridge.py` 运行时替换作者 import 的三个角色：`make_model` → 本工作区 `.env` 的 Qwen3-8B（作者 `OpenAIChatDecoder` 不变）、`llama_index.embeddings.openai.OpenAIEmbedding` → `SiliconflowEmbedding`（bge-m3）、`datasets.load_dataset` → 屏蔽；另替换 `request_chatgpt_engine` 为带超时与 429 退避上限的受控版本。
- `experiments/010-faithful-baseline/code/reproduce_live.py` 逐字对齐 beta `native.py:135-185` 的 `run_agentless()` 顺序，但输入/输出/凭据全在本工作区，运行时**不读 beta**。
- 上两段「调 beta run.py」「G3 NOT_RUN」「须明确跨工作区产物边界」的结论作废，作历史快照保留。
- 429 限流是实测约束（单次探针 HTTP 429）；原判为「非阻塞项」——**该判断已被实测推翻，见下条修订**。

**修订（2026-11-15，用户裁定停止，覆盖上条「429 非阻塞项」）**：`20261115T1205-live-full` 批次自 11:57 运行至约 15:5x（约 4 小时），在账号级 TPM 配额墙（`code 50602`）下仅推进 **42/300** 行，其中 **`ok=True` 4 行 / `request_failed` 38 行**，成功率约 9.5%；每题失败需走完 10/20/40/60/60/60 s 退避链（约 250 s），日志尾部停在 6/6 上限。用户裁定「停下吧，你这个绝对是不合理的」——**一个 90% 请求失败、烧近 4 小时配额的批次继续跑不合理**；已停止 python 进程（PID 36256）与后台 job `pwsh-559b73c36ba74da1`，确认无残留进程与 job。

由此产生三条硬约束（覆盖旧判断）：

1. **429 是阻塞项，不是可忽略的退避**：正式批次必须先探测配额可用（单次 LLM 探针 200 且非 429）才允许启动；配额不可用即不启动，不靠长退避硬扛。
2. **失败率熔断**：批次运行中若连续 N 题请求失败（预注册取 N=5）或累计失败率超过 20%，必须**自动停止**并报「配额阻塞」，不得继续消耗配额。当前 `reproduce_live.py` 无此闸门，须补。
3. **本批次终态**：42 行全部保留作证据，**不作正式结果、不进 G3**；G2/G3 记 **NOT_RUN**，`S6_allowed=false`。正式结果须在配额恢复后另立批次，用修好的 `--resume`（只认 `ok=True`）重跑，直到 300 题全 `ok=True` 才由新 `compare.py` 出唯一一次判定。旧批次加载的是旧脚本，其 `--resume` 会把失败行当已完成，**不得直接续用**。

上条「429 非阻塞项」作历史快照保留。

## 4. 详细流程 S0–S7

| 阶段 | 输入 | 产物 | 停止规则 |
|---|---|---|---|
| S0 | 既有评价协议 | 本文件 | 口径有争议即停 |
| S1 | beta 冻结源码 | `baselines/agentless/upstream/<commit>/` + hash 记录 | hash 不符即停 |
| S2 | `data/` 只读 SQLite 7823.2 MB + `runs/early-probes/002` 派生映射 | `runs/early-probes/010-faithful-baseline/<时间戳>/structures/{iid}.json` | 任一题结构缺失即停 |
| S3 | S1 源码 + S2 结构 | 三阶段 `loc_outputs.jsonl`、`rows.jsonl`、`run.log` | 内存越闸或错误率超阈即停 |
| S4 | S1–S3 产物 | `verdict.json`（G0–G3 逐项 PASS / FAIL + 证据路径） | **任一 FAIL 即停，不进入 S6** |
| S5 | S3 预测 + 既有 gold | `metrics.json` / `metrics.txt` / `per_task.jsonl` | 口径不一致即停 |
| S6 | 忠实实现 + 机制候选 | 等预算 / 等模型 / 等提示 / 等输出规则的对照臂 | 仅 S4 全过后允许；负结果如实收尾 |
| S7 | S5 / S6 产物 | `docs/archive/` 结论报告 | 结论节放在实验之后 |

## 5. 实现原理核对（G0 证据）

| 阶段 | 源码行号 | 关键机制 |
|---|---|---|
| 文件级 | `agentless/fl/FL.py:313`、`agentless/fl/localize.py:139-150` | prompt 要 ≤5 文件、`temperature=0`、`num_samples=1` |
| 结构层剔测试 | `agentless/fl/localize.py:127-128` | `filter_none_python()` + `filter_out_test_files()` |
| 无关文件夹 | `agentless/fl/FL.py:246`、`localize.py:61-72` | `--irrelevant` 由 LLM 产出不检索文件夹 |
| 检索 | `agentless/fl/retrieve.py:61-74`、`agentless/fl/Index.py:64-90` | `EmbeddingIndex`，`chunk_size=512`，`text-embedding-3-small` 元数据检查 |
| 合并 | `agentless/fl/combine.py:24-41` | **每来源先取前 `top_n` 再 `Counter.most_common()` 投票**；模型票先插、检索票后插 → 等票模型票优先 |
| 结构注入 | `agentless/util/preprocess_data.py:648-663` | `PROJECT_FILE_LOC/{iid}.json`，有则**不 git clone**，直接 `d["structure"]` |
| 结构格式 | `get_repo_structure/get_repo_structure.py:164-193` | 嵌套 dict：目录 → 文件名 → `{classes, functions, text}`；`parse_python_file()` 用 `ast` 抽类 / 方法 / 函数及行号 |
| 相关元素 | `agentless/fl/localize.py:171-215`、`FL.py:363-460` | `pred_files = found_files[:top_n]`（3 文件窗口）；`get_skeleton()` CST 压缩；`temperature=0` 失败升 1.0 重试最多 5 次；`extract_locs_for_files(..., keep_old_order)` |
| 超预算 | `agentless/fl/FL.py:402-418` | `num_tokens >= MAX_CONTEXT_LENGTH=128000` 时**从尾部逐文件丢弃** |
| 输出 | `README_swebench.md` `Structure of loc_outputs.jsonl` | 9 字段 |

六条与本项目旧实现的差异：① 作者剔测试在结构层，非新操作；② 窗口是 3 文件不是 15；③ 超预算丢**尾部**文件；④ 合并是 `Counter` 投票非 RRF；⑤ 相关元素只在 3 文件内产生，无全仓函数序；⑥ 骨架是 libcst CST 变换，三个 `*_lines` 参数共同决定可见面。

## 6. 成本与内存（AGENTS §7）

- S0–S2、G1（mock）：零 API、零模型、零重跑。
- G2 / G3：约 300 题 × 2 段生成 + embedding；按既往 575 次 / 8763 s 外推约 4 小时，TPM / RPM 限流下更久。起后台前再报实际量级。
- 内存：逐题载入快照 100–400 MB，297 个唯一快照累计可达十余 GB。强制 `w.close()` + `del` + `gc.collect()` + `memguard.watch()` + 逐题 `rows.jsonl` 落盘 + `--resume` + 每 10 题打印 RSS 与 `len(Pool._cache)`。

## 7. 停止规则（禁止事后放宽）

1. G0 未过：不进入任何模型调用。
2. G1 未过：只修适配层，不改作者算法。
3. G2 方向不一致：不谈改造。
4. G3 未立住：不进入 S6。
5. S6 负结果：不补跑、不调参、不改题单、不改本文件判据。
6. 不把外部 `evident-beta` 历史复现数字作为本工作区判据或创新论证材料。
