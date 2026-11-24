# 027 CuraLoc 与 beta 的差距分解

## 1. 实验定义

回答一个问题：在同一 300 题、同一 372 个 gold 上，CuraLoc 展示给终端排序器 133 个真实函数，而 beta 的候选池含 247、实际检查 177、终排前 10 含 186。这 63 个的差距落在哪一层？

设计见 [差距分解设计](../../docs/design/2026-11-17-CuraLoc与beta差距分解.md)。零模型调用，不改任何一侧的实现。beta 侧只读已归档的 `iteration42-lite-span` 产物（`candidate_retrieved` / `candidate_inspected` 事件与 `rankings.functions`）。

| 臂 | 含义 |
|---|---|
| `admitted` | CuraLoc 的准入池（`Repository.admit()`） |
| `ordered` | CuraLoc 的取证序（`evidence_order()`，即 `final_prompt` 的实际输入） |
| `beta_pool` | beta 的 `candidate_retrieved` 去重（`kind=ENTITY` 且有 `symbol`） |
| `beta_insp` | beta 的 `candidate_inspected` 去重 |
| `beta_top10` | beta 的 `rankings.functions[:10]` |

## 2. 运行

```powershell
py -3.12 scripts/2026-11-17-curaloc-vs-beta-decompose.py --run-id 20261117-lite300
py -3.12 scripts/2026-11-17-curaloc-fill-budget.py --run-id 20261117-fill300
```

前者落盘每题的池/取证序/beta 三层，后者测「取证序读完后按池序回填」的反事实。约 9.5 s/题，300 题各约 47 min，峰值 RSS < 1.5 GiB。两个脚本都逐题落盘，中断可按 `rows.jsonl` 续跑。

运行产物在 `runs/curaloc-base/027-curaloc-vs-beta-decompose/<批次名>/`。

## 3. 读数

### 3.1 全量（读到底，无上下文约束）

| 层 | gold | 占 372 |
|---|---:|---:|
| `beta_pool` | 247 | 66.4% |
| `curaloc_admitted` | 259 | 69.6% |
| `beta_insp` | 177 | 47.6% |
| `beta_top10` | 186 | 50.0% |
| `curaloc_ordered` | 134 | 36.0% |

**CuraLoc 的池比 beta 大 12 个（259 vs 247）。** 差距不在候选生成。

### 3.2 截断曲线

| K | ordered | admitted | beta_pool | beta_insp |
|---:|---:|---:|---:|---:|
| 4 | 108 | 37 | 63 | 66 |
| 8 | 123 | 66 | 82 | 106 |
| 12 | 127 | 92 | 97 | 130 |
| 16 | 129 | 105 | 103 | 155 |
| 24 | 130 | 121 | 111 | 172 |
| 32 | 130 | 129 | 128 | 173 |
| 64 | 133 | 164 | 179 | 177 |

`ordered` 到 K=16 就饱和（129/372 = 34.7%），再往后几乎不涨。`admitted` 在 K=64 时才 164。

### 3.3 上下文没被用完

`evidence_order()` 产出的取证序中位 **8 块**（行内 `ordered_n`：min 1、med 8、max 278），`rank` 阶段提示词中位 token 仅 **3,878**，而上下文上限 28,672。**约 86% 的上下文是空着的。**

把上限设为无穷大、只喂 `final_prompt` 原序：4,891 块全部装得下（`ordered_blocks == shown_unbounded`）。**没有截断**——限制来自取证序本身太短，不是上下文。

### 3.4 池序回填

取证序读完后按准入池顺序继续填：

| 预算块 | 纯 ordered | 回填后 | beta_insp |
|---:|---:|---:|---:|
| 8 | 123 | 135 | 106 |
| 12 | 127 | 150 | 130 |
| 16 | 129 | 157 | 155 |
| 32 | 130 | 173 | 173 |

`fill` 是反事实重建，`20261117-fill300` 是实测。**两者逐题零不一致**（40 题交叉核对，`mismatches: 0`），实测 133 → **192**（35.8% → 51.6%），块数 4,064 → 28,475（13.5 → 94.9/题）。

### 3.5 池内 gold 读不完

| 读数 | 值 |
|---|---:|
| 池内 gold | 259 |
| 没进 `ordered`（读不到） | **125（48.3%）** |
| 有遗漏的题 | 99 / 300 |
| beta 同向读数 | 70 / 247（28.3%） |

读取效率：CuraLoc **51.7%**、beta **71.7%**。

## 4. 判断

- **候选池不是瓶颈。** CuraLoc 的 259 比 beta 的 247 还多 12。026 之后把池继续扩大的方向，收益上限已经用掉。
- **瓶颈是「池里有什么」到「实际读什么」这一步。** CuraLoc 只读 51.7% 的池内 gold，beta 读 71.7%；且 CuraLoc 的取证序中位仅 8 块，上下文用了不到 15%。
- **不换底座也能补上大半。** 单纯按池序回填到上下文上限，133 → 192，超过 beta 的 177。这一步不需要 beta 的任何代码。

## 5. 边界

1. **回填不等于端到端。** 192 是「进终排提示词的函数数」，不是 Recall@10。块数从 13.5 涨到 94.9，终排提示词变长 7 倍，模型能否在 95 个块里挑对前 10 完全未测。
2. **beta 侧读自归档产物，口径不同。** beta 的 `iteration42-lite-span` 用 `THUDM/GLM-4-9B-0414` + `bge-reranker-v2-m3`，`max_inspected_tokens=16000`、`max_operations=80`、`inspection_lines=80`；CuraLoc 用 `Qwen/Qwen3-8B`、60 行窗口。两者 gold 定义已对齐到本工作区 372，但「读到」的含义不完全一致：beta 的 `candidate_inspected` 是按区间读，CuraLoc 是整函数窗口。
3. **回填顺序是池序，不是质量序。** 池序来自 `admit()` 的遍历顺序（文件名次 × 文件内定义顺序），没有语义信号。它能涨 59 个只说明「多读有用」，不说明「读得对」。
4. **192 的上限已在池内。** 池内共 259，理论上限 259；要再往上只能改候选生成，而候选生成已经不是瓶颈。

## 6. 产物

| 项 | 位置 |
|---|---|
| 差距分解脚本 | `scripts/2026-11-17-curaloc-vs-beta-decompose.py` |
| 回填预算脚本 | `scripts/2026-11-17-curaloc-fill-budget.py` |
| 三层逐题读数 | `runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300/` |
| 回填实测 | `runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-fill300/` |
| 授权 | 用户 2026-11-17 明确「beta 是我自己设计的流程，完全不用担心抄袭」，已记入 `AGENTS.md` §5 |
