# 045 模型一路的提示词形态：三视角 vs 单列表

> 状态：**完成**（299/300 有效，1 题 `ServiceBlocked`）。
> 起因是用户 2026-11-19 的方案：「四路 + 模型一路，模型一路可以用类似三视角合一的方式。」
> 边界：**只改提示词形态，同模型、同上下文、同视图选择逻辑**；不改检索、不改 012–044。

## 1. 要拆掉的是措辞，不是模型判断

043 已证明「四路 + 模型一路」显著优于纯四路（297 vs 268，p<0.0001）。
**但 043 的模型提名来自 012 的三视角回复**，提示词里明确写着
`ownership` / `execution` / `enforcement` 这三个词。

那三个词本身是 CuraLoc 的创新。故本轮问：

> **提示词换成一条列表，效果会不会掉？**

## 2. 两条臂

| 臂 | 提示词形态 | 来源 |
|---|---|---|
| `T_perspectives` | 三视角，各 6–10 个 + `consumer` + `reason` | 012 已落盘，零新调用 |
| `S_single` | 一条有序列表，10 个，只要 `path` + 短 `reason` | 本轮新跑 |

`S_single` 的提示词**不出现任何视角词汇**，且去掉 `consumer`（040 已证它是
位置的重新编码）。

三处刻意的差别，逐条写明：

| # | 差别 | 理由 |
|---|---|---|
| 1 | 不再分三组，只要一条有序列表 | 三视角是要删掉的东西 |
| 2 | 不再要 `consumer` 概率 | 040：Pearson −0.839，与提示词语义相反 |
| 3 | `reason` 限 12 词以内 | 012 的 `MAX_OUTPUT["files"]=2304` 是按三视角设计的；单列表若每条写长句，10 条就 `finish_reason=length` |

**可比性前提**：`S_single` 沿用 012 同一套视图选择逻辑（`min(views, key=estimate)`、
溢出后退全路径、再退分组），否则输入规模不同，对比不成立。

## 3. 读数

运行 `20261118-singlelist300`：300 题，299 有效（1 题 `ServiceBlocked`），
同模型 `Qwen/Qwen3-8B`、`temperature=0.3`、上下文 28672。用时 12,263 s，
峰值 RSS 388 MiB。

| 臂 | `gold_admitted` | `complete` | 准入符号 | 提名中位 |
|---|---:|---:|---:|---:|
| `T_perspectives` | **297** | **233** | 164,913 | 12 |
| `S_single` | 288 | 228 | 165,690 | 9 |

**逐 gold McNemar：** T 独有 18，S 独有 9，净 **−9**，p = **0.1221**。
**逐题 `complete`：** T 独有 14，S 独有 9，净 **−5**，p = **0.4049**。

## 4. 判定

| 序 | 条件（运行前冻结） | 实测 | 结果 |
|---|---|---|---|
| 1 | p < 0.05 且 `S` 更好 | p=0.1221，S 更差 | 未触发 |
| 2 | p < 0.05 且 `S` 更差 | p ≥ 0.05 | 未触发 |
| 3 | p ≥ 0.05 | **命中** | **两者等效：单列表可用** |

**采用单列表。** 理由不是「它更好」，是「它等效，而三视角是别人的创新」。

这与 043 的另一条读数同向：模型路内部怎么排几乎无差别（并集序 vs 票数序
p=1.0000，三视角并集 vs 仅 `ownership` p=0.2891）。

## 5. 必须一起读的边界

1. **−9 的方向对三视角有利，虽不显著。** 不能说「单列表更好」，
   只能说「在 299 题上测不出差异」。若追求最大覆盖，`T_perspectives` 的 297 更高。
2. **`S_single` 的提名中位只有 9，`T` 是 12。** 单列表明确要求「恰好 10 个」，
   模型有时给不满；三视角是「每视角 6–10」，总数可到 30。
   故 `S` 的第 5 路榜更短，RRF 里单票权重更高——这是形态差别的副产物，不是提示词质量。
3. **1 题 `ServiceBlocked` 不计入对比。** 299 题配对，`gold` 仍按 372 计。
4. **只测了提示词形态，没测「模型是否真在做语义推断」。** 039 只否定了词面提取
   （7.3%），语义推断仍是空白。

## 6. 复现

```powershell
py -3.12 experiments/045-curaloc-model-prompt/run.py --run-id 20261118-singlelist300
py -3.12 experiments/045-curaloc-model-prompt/analyse.py --run-id 20261118-singlelist300
```

`run.py`：300 次生成调用，约 3.4 h（含硅基流动限流退避），逐题落盘可续跑。
`analyse.py`：零调用，但需重建 299 个 `Repository`（约 10 s/题，约 50 min）。

## 7. 产物

| 项 | 位置 |
|---|---|
| 生成脚本 | `experiments/045-curaloc-model-prompt/run.py` |
| 分析脚本 | `experiments/045-curaloc-model-prompt/analyse.py` |
| 逐题回复 | `runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/requests.jsonl` |
| 逐题读数 | `runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl` |
| 汇总 | `runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/summary.json` |
| 检验 | `runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/analysis.json` |
