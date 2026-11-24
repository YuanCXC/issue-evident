# 040 S1 的 `consumer` 字段值不值得用：一次「白拿改进」的否证

> 状态：**已完成**。零运行、零模型调用。
> 结论：**不能用。它不是一个语义字段，是列表位置的重新编码。**

## 1. 起点：一个看起来白拿的漏洞

`curaloc.py:343-368` 的 `ranked_files()`：

```python
paths = sorted(evidence, key=lambda path: -len(evidence[path]))[:15]
```

只按**票数**排。而同一条投票里模型还给了两个字段：

| 字段 | 填充率 | 现状 |
|---|---:|---|
| `path` | 100% | 唯一被使用的字段 |
| `consumer` | **99.98%**（8282/8284） | 存进 `evidence`，**从未参与排序** |
| `reason` | 100% | 存进 `evidence`，**从未参与排序** |

`consumer` 在提示词里的语义是明确的：

> `consumer probability from 0 (defines shared behavior) to 1 (uses shared behavior)`

而 CuraLoc 自己在 S2 里把「defines behavior」当作最重要的角色
（`ROLE` 里的 `behavior_definer`）。所以 S1 排序丢弃这个信号，
看起来是白拿的改进。

## 2. 实测：提示词语义与模型行为完全相反

| 视角内位置 | consumer 中位数 |
|---|---:|
| 第 1 位 | 0.90 |
| 第 2 位 | 0.80 |
| 第 3 位 | 0.70 |
| 第 5 位 | 0.50 |
| 第 7 位 | 0.30 |
| 第 10 位 | 0.10 |

位置与 `consumer` 的 Pearson 相关：**−0.839**。
拟合关系近似 `consumer ≈ 0.9 − 0.1 × (位置 − 1)`。

**模型把 `consumer` 当成了置信度，而不是「消费者概率」。**
证据是 reason 文本与数值自相矛盾：

```
consumer=0.9  "from_file() is defined here, so changes to its parameters would affect ownership"
consumer=0.9  "Directly defines the separability_matrix function ..."
consumer=0.9  "Enforces the use of from_file() for config loading"
```

提示词说「0 = defines」，模型对「defines ...」给了 0.9。

## 3. 按两种语义各试一次

| 排序方向 | top-15 变化 | gold 净变化 | gold 名次变好 | 变差 |
|---|---:|---:|---:|---:|
| 升序（按提示词语义：低 = 定义） | 116/300 | −1 | 23 | **177** |
| 降序（按实测语义：高 = 相关） | 86/300 | −1 | 20 | 36 |

**两个方向都不好。** 升序（按文档语义）会造成 177 题名次变差。

## 4. `reason` 字段

| 分组 | reason 含「定义」语义的比例 |
|---|---:|
| gold 文件 | 87.4%（202/231） |
| 其余文件 | 60.5%（2521/4170） |
| 差 | **+27.0pp** |

**看似有区分力，实则不可用**：60.5% 的基线意味着超过一半的无关文件
reason 里也写着 "defines"。且 gold 只有 231 个，其余 4170 个，
用 reason 做 tie-break 会把 4170 个里的 60% 一并提升。

## 5. 判读

| 序 | 条件 | 实测 | 结果 |
|---|---|---|---|
| 1 | 同票组内 gold 的 consumer 比其余低 ≥ 0.10 | **高** 0.300（方向相反） | 不成立 |
| 2 | 差 0.05–0.10 | — | 不适用 |
| 3 | 差 < 0.05 | — | 不适用 |
| 4 | tie-break 后 top-15 变化 < 5% | 38.7% | tie-break 动得动 |

**按判据：consumer 无区分力（方向相反），不用于排序。**

## 6. 但这一轮挖出了一个真问题

既然 `consumer ≈ 0.9 − 0.1 × 位置`，就说明**模型自己在列表里排了序**。
而 CuraLoc 只数票、把顺序丢掉了。

同票组内：

| 分组 | 最小位置中位数 |
|---|---:|
| gold 文件 | **1.0**（n=209） |
| 其余文件 | **5.0**（n=4051） |

差 **−4.0**。模型把正确文件放在自己列表的第 1 位，
CuraLoc 却用「票数相同」把它和另外两个并列，再靠 dict 插入序随便排。

这条线索由 **041** 接续，那里检验「把票数优先换成模型顺序优先」值不值。

## 7. 已知边界

- `consumer == 0.9 − 0.1 × (位置−1)` 的精确命中率只有 8.0%，
  残差大部分是 −0.1 与 −0.2。故它不是位置的**确定函数**，
  而是「近似位置 + 噪声」，用精确公式替换不正确。
- 本脚本只用 300 题中 S1 返回 `ok` 的题，占比 100%（无丢失）。
- gold 文件只有 231 个被提名，其余 141 个 gold 文件模型根本没提到，
  本实验无法对它们做任何判断。

## 8. 复现

```bash
py -3.12 -W ignore::SyntaxWarning experiments/040-curaloc-consumer-signal/probe.py \
    --run-id 20261118-consumer300
```

## 9. 产物

- `runs/curaloc-base/040-curaloc-consumer-signal/20261118-consumer300/{summary.json,rows.jsonl}`
- 上游：`baselines/curaloc/runs/20261116T003720-siliconflow-lite300`（S1 原始回复）
- 后续：`experiments/041-curaloc-model-order/`（模型顺序值不值）
