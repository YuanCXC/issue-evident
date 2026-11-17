# beta 定位器底座（用户自有方法）

- 来源：`E:\Code_Personal\Subject\evident-beta`（用户本人自研，同机另一工作区）
- 迁入依据：用户 2026-11-17「beta 是我自己设计的流程，完全不用担心抄袭」→ 授权范围**设计与代码可复用，含复制进本工作区**，记入 `AGENTS.md` §5 第三次授权。
- 迁入内容：`src/`（43 个 py + 7 个 README）、`exp/{common,benchmark,evaluation,main}/`（18 个 py），字节级原样，不改内部文件。
- 未迁入：`exp/research/`（100+ 个研究目录）、`exp/results/`（历史运行产物）、`exp/tests/`。

## 目录

| 目录 | 内容 |
|---|---|
| `src/` | 冻结的定位器实现：`repository` / `retrieval` / `search` / `inspection` / `ranking` / `infra` 六个包 |
| `exp/` | 运行入口与评价：`common`（runner/manifest/config）、`benchmark`（cohort/shard）、`evaluation`（gold/metrics）、`main`（单配置入口） |
| `configs/` | 本工作区口径的配置：`lite300.json`（正式）、`smoke.json`（小样本） |
| `inputs/` | `requirements_merged.jsonl`（7.05 MB，sha256 `6eed0dcd…451396`）。**来源不可追溯**——beta 自己的 `exp/common/protocol.py:14` 写「原生成记录丢失，来源无法独立追溯」，本工作区也没有它的生成器。入库仅为保证可复跑 |
| `runs/` | 运行产物；本目录不入版本控制 |

## 运行

依赖 `bm25s==0.2.3` 与 `PyStemmer`（`import Stemmer`），本工作区的 `py -3.12` 缺这两个包；用 beta 自己的 conda 环境：

```powershell
$py = 'D:\Virtual_Envs\Conda_Envs\evident-agent\python.exe'

# 预检：只校验输入，不调模型
& $py baselines/beta-localizer/exp/benchmark/run.py `
    --config baselines/beta-localizer/configs/lite300.json --preflight

# 分片运行（3 片，每片 100 题）
& $py baselines/beta-localizer/exp/benchmark/run.py `
    --config baselines/beta-localizer/configs/lite300.json `
    --shard-index 0 --shard-count 3
```

`--env` 默认指向工作区根 `.env`，内容与本工作区一致（已核对 sha256 相同）。

## 与 CuraLoc 的口径差异（读数不得混算）

| 维度 | beta | CuraLoc |
|---|---|---|
| 文件选择 | **无 S1**，issue 抽 cue 直接全仓检索 | 模型选 10–15 文件 → `admit()` |
| 候选生成 | 19 个算子 | BM25 + 图邻域 |
| 读取预算 | `max_inspected_tokens=16000`、`inspect_lines=80` | 60 行主窗口、`shown_symbols` 中位 8.5 块 |
| 算子预算 | `max_operations=80`、`max_seconds=600` | 无算子概念 |
| 重排调用 | **bge-reranker-v2-m3，300 题共 16,203 次（中位 53/题，最多 96）** | **0 次**（BM25 本地） |
| LLM 调用 | 300 题共 367 次（中位 1/题） | 300 题共 1,055 次（3.5/题：files 398 + plan 342 + rank 315） |
| gold 定义 | `patch` 推 `GoldEntity(path, symbol, start_line)` | `(path, qname)`，372/294 |
| 模型 | `THUDM/GLM-4-9B-0414` + `bge-m3` + `bge-reranker-v2-m3` | `Qwen/Qwen3-8B` |

## 状态边界

1. **本底座已可运行**：2026-11-17 用 `configs/smoke.json` 跑通，提交的 3 题全部完成、`summary.json` 与 `efficiency.json` 正常产出（`entity_recall@10 = 0.5`、`file_recall@5 = 0.667`）。该批产物已删除，不可恢复；复跑约 4 min/题。
2. **未做 Lite300 全量。** 全量约 4.3 h 墙钟 + 16,203 次重排调用；用户 2026-11-17 因「重排调用实在太多」决定**不换底座**，全量未启动。
3. **不替换 CuraLoc。** 工作区底座仍是 CuraLoc（`experiments/012-curaloc/`）。本目录是并列的备选底座，供后续对照。
4. **读数不作创新论证依据。** beta 的历史读数（`iteration42-*`）与本目录的复现读数都不进主表；引用时须标注模型、预算、gold 定义三项差异。
