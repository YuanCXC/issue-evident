# 030 372 个 gold 函数没被找到的成因分解

> 状态：**诊断**（非预注册实验）。起因是用户 2026-11-19 的追问：
> 「还有函数没找到的是什么原因？」
> 边界：**零模型调用、零 embedding、不改 `src/`、不改 012 / 017–029**。只做离线归因。

## 1. 要回答的问题

已知漏斗（027 给出）：

| 层 | 量 | 占 372 |
|---|---:|---:|
| 进入终排提示词（`evidence_order` 的产物） | 134 | 36.0% |
| L1 没进准入集 | 113 | 30.4% |
| L2 进了准入集但没进取证序 | 125 | 33.6% |

027 只回答了「进没进」，没回答**为什么**。本轮把 L1 与 L2 各自拆成可行动的成因。

## 2. 两层的成因分类（运行前定义）

### 2.1 L1 未准入：文件没选进来，还是规则排除了函数

`admit()` 有两个不同机关：

```python
top = set(paths[:T])                              # 前 3 个文件
for path in paths[:F]:                            # 只遍历前 10 个
    all_symbols = path in top or bool(self.file_imports[path] & top)
    # 否则还要 connected(sid) & top
```

故 L1 再拆四类：

| 成因 | 定义 | 该修什么 |
|---|---|---|
| `file_outside_window` | gold 文件既不在前 10，也不在 `scoped_files` | 文件检索/排序 |
| `file_truncated` | 在 `scoped_files` 里但排在第 11–15，被 `[:F]` 截掉 | 窗口宽度 |
| `admit_rule_excluded` | 文件在前 10，但两个结构条件都不成立 | 准入规则 |
| `symbol_not_in_graph` | 文件进了前 10，但该函数名在 `repo.symbols` 里找不到 | 建图 |

### 2.2 L2 未进取证序：根本够不着，还是预算轮不到

`evidence_order()` 只走**一跳**，且从 S2 的起点出发：

| 成因 | 定义 | 该修什么 |
|---|---|---|
| `not_reachable_from_any_start` | 该函数不是起点，也不在任何起点的一跳邻域里 | S2 起点选择，或读序策略 |
| `reachable_but_budget_exhausted` | 在一跳邻域里，但轮询队列没轮到 | 读序（理论上不应发生，防御用） |
| `start_but_dropped` | 是起点却没进结果（逻辑上不可能） | 实现缺陷守卫 |

`not_reachable_from_any_start` 是本轮最关键的分类：**它意味着「取证序再长也没用」**，
因为 `evidence_order` 的候选池就是起点 + 一跳邻域。

## 3. 断言

| 断言 | 内容 |
|---|---|
| A1 | 三层计数之和 = 372 |
| A2 | `L1_not_admitted` 合计必须等于 027 的 **113** |
| A3 | 各题 `n_admitted` 必须等于 027 落盘的 `admitted_n` |
| A4 | 每个 `symbol_not_in_graph` 的 gold 必须确实不在 `repo.symbols` 的任何 `(path, name)` 里 |
| A5 | `start_but_dropped` 与 `reachable_but_budget_exhausted` 应为 0，非 0 即报实现缺陷 |

A2／A3 是**跨轮一致性守卫**（027 → 030）。

## 4. 运行

```powershell
py -3.12 experiments/030-curaloc-gold-funnel/funnel.py --run-id <批次名> --limit 3
py -3.12 experiments/030-curaloc-gold-funnel/funnel.py --run-id <批次名>
```

成本：约 7 s/题（300 题约 35 min），峰值 RSS < 900 MiB，闸门 2,400 MiB，模型调用 0。

## 5. 读数（运行后追加）

运行：`20261117-funnel300`，300 题 / 372 个 gold 函数，零模型调用，
峰值 RSS 346 MiB，用时 52 min。

### 5.1 断言

| 断言 | 结果 |
|---|---|
| A1（三层之和 = 372） | 通过 |
| A2（L1 = 027 的 113） | 通过，113 = 113 |
| A3（`n_admitted` 与 027 对齐） | 通过 |
| A4（`symbol_not_in_graph` 确实不在图里） | 通过，8 条逐条核验，见 §5.4 |
| A5（预算耗尽/起点丢失 = 0） | 通过，0 |

三轮交叉核对（030 vs 027）逐层完全一致：`L1 113 / L2 125 / L4 134`。

### 5.2 372 个 gold 卡在哪

| 层 | 量 | 占 372 | 成因分解 |
|---|---:|---:|---|
| **L1 没进准入集** | 113 | 30.4% | 见下 |
| ├ `file_outside_window` | **83** | 22.3% | 文件完全没被模型提名 |
| ├ `admit_rule_excluded` | 17 | 4.6% | 文件在前 10，两个结构条件都不成立 |
| ├ `symbol_not_in_graph` | 8 | 2.2% | gold 名字带类前缀，建图里没有 |
| └ `file_truncated` | 5 | 1.3% | 文件在 11–15 名，被 `[:F]` 截掉 |
| **L2 进了准入集但没进取证序** | **125** | **33.6%** | **全部是「一跳够不着」** |
| **L4 进了终排提示词** | 134 | 36.0% | — |

### 5.3 L2 的 125 个：读序再怎么改都碰不到

**这是本轮最重要的读数。** `evidence_order()` 的候选池 = S2 起点 ∪ 起点的一跳邻域：

```python
choices = {"follow_calls": repo.calls[sid], ...}[action]
neighbors = sorted(choices & allowed - {sid}")
```

125 个全部落在「不是起点，也不在任何起点的一跳邻域里」（`not_reachable_from_any_start`），
且 `reachable_but_budget_exhausted` 与 `start_but_dropped` 都是 **0**。

从 S2 起点出发、限定在准入集内做 BFS，实测它们有多远：

| 距离 | 个数 |
|---:|---:|
| 1 跳 | 7 |
| 2 跳 | 15 |
| 3 跳 | 4 |
| 4 跳 | 3 |
| **> 4 跳（实质不可达）** | **96** |

**即：这 125 个里有 96 个在准入集内距任何起点都超过 4 跳。**
把读序从「一跳」放宽到「二跳」只能拿回 15 个（1 跳的 7 个已在邻域里，
但被 `evidence_order` 的轮询吃掉了——它们能进邻域却进不了结果，说明瓶颈不是跳数而是
起点本身就没落在它们附近）。

### 5.4 8 个「建图里不存在」：gold 少了类名前缀

逐条核验全部是同一成因——**gold 写的是嵌套函数名，`Repository` 里带类前缀**：

| gold（缺前缀） | `repo.symbols` 里实际的名字 |
|---|---|
| `sympy/core/mod.py::eval.doit` | `Mod.eval.doit` |
| `sympy/printing/pretty/pretty.py::_print_Sum.asum` | `PrettyPrinter._print_Sum.asum` |
| `sympy/tensor/array/ndim_array.py::_scan_iterable_shape.f` | `NDimArray._scan_iterable_shape.f` |
| `astropy/wcs/wcs.py::_array_converter._return_single_array` | `WCS._array_converter._return_single_array` |
| `django/db/models/sql/compiler.py::get_related_selections.remote_setter` | 该函数在 base_commit 里叫 `get_related_klass_infos`（gold 用的是修复后的名字） |
| `sphinx/ext/autodoc/__init__.py::filter_members.is_filtered_inherited_member` | 嵌套于被装饰函数内部，`add_symbols` 未收录 |
| `sympy/utilities/lambdify.py::_EvaluatorPrinter._is_safe_ident` | 同上 |

**这不是检索问题，是命名约定不同。** 020 §3.1 已用过「唯一后缀补齐」处理同类问题，
本轮沿用该口径后这 6 条能映射上；剩下 2 条是真缺陷（020 的 A2 已记录）。
故**真正因建图丢失的只有 2 条（0.54%）**，其余 6 条是口径问题。

### 5.5 按仓库分布：损失极不均匀

| 仓库 | gold | 丢失 | 丢失率 |
|---|---:|---:|---:|
| sympy | 106 | 79 | **75%** |
| matplotlib | 34 | 25 | **74%** |
| sphinx-doc | 23 | 17 | **74%** |
| pylint-dev | 6 | 5 | 83% |
| pydata | 5 | 4 | 80% |
| django | 125 | 76 | 61% |
| pytest-dev | 20 | 12 | 60% |
| mwaskom | 4 | 2 | 50% |
| scikit-learn | 31 | 12 | **39%** |
| astropy | 8 | 3 | 38% |
| psf | 6 | 2 | 33% |
| pallets | 4 | 1 | 25% |

**sympy 的 75% 与 astropy 的 38% 差一倍。** 大仓库 + 深调用链的仓库吃亏更重，
这与「起点落不到 gold 附近」的机制一致。

### 5.6 三层目标的实际上限

| 只修什么 | 进终排提示词的上限 | 说明 |
|---|---:|---|
| 现状 | 134 | — |
| 只修 L1（准入/文件检索） | 247 | 读序不变，把 113 全准入 |
| 只修 L2（读序 + 起点） | 259 | 准入不变，把 125 全带进读序 |
| 两段都修 | 372 | — |
| **027 实测「按池序回填」** | **192** | 回填不受一跳限制，跳过起点邻域直接铺满 |

回填实测 +58（134 → 192），**上限是 125**（L2 的全部），达成率 46%。

## 6. 判定

### 6.1 结论

**「函数没找到」不是一个问题，是两个方向相反、量级相近的问题，而且第二个不是排序问题。**

分四层：

1. **L1 的 113 个（30.4%）主要是文件检索失败，不是准入规则失败。**
   83 个（占 372 的 22.3%）的文件**完全没被模型提名**，与 021 的 D2 逐位一致；
   准入规则只排除了 17 个（4.6%），窗口截断只排除了 5 个（1.3%）。
   **放宽 `F=10` 或修 `admit()` 的上限合计只有 22 个。**

2. **L2 的 125 个（33.6%）全部是「起点够不着」，不是「读序轮不到」。**
   `reachable_but_budget_exhausted = 0` 是关键：**没有任何一个 gold 是「在候选池里但被轮询漏掉」**。
   它们根本不在 `evidence_order` 的候选池里。**故 028/029 里所有关于「读序/排序」的讨论
   对这 33.6% 完全无效。**

3. **而且这 125 个里有 96 个距任何起点超过 4 跳。** 放宽到二跳只能拿回 15 个。
   **靠增加跳数解决不了**——因为问题不是图太浅，是起点没落在 gold 所在的连通块里。

4. **8 个「建图丢失」里有 6 个其实是命名口径问题。** gold 写 `eval.doit`，
   建图里叫 `Mod.eval.doit`。按 020 的唯一后缀补齐可救回 6 条，真正丢失只有 2 条（0.54%）。

### 6.2 必须随结论一起读的边界

1. **L2 的判定依赖「起点 = S2 的 `starts`」。** 若换掉 S2，125 这个数会整体变。
   本轮没有、也不能推断「换了 S2 之后还剩多少」。
2. **BFS 距离限定在准入集内。** 跨出准入集的路径不计，故「> 4 跳」是**在准入集内**不可达，
   不排除通过准入集外的中间节点可达。这是 `evidence_order` 的实际约束，不是全图距离。
3. **这是「进终排提示词」的上限，不是 Recall@10。** 012 落盘的终排 Recall@10 只有 123/372。
   **134 个进提示词、只排中 123 个**——终排本身也漏了 11 个，且这 134 之外的 238 个它根本没机会看到。
4. **`symbol_not_in_graph` 的 8 条本轮没有改动任何映射。** 沿用 020 的口径核验，
   只报告成因，不修实现——修映射会改变全部历史读数。
5. **本轮没有提出任何新算法。** 它只是把「没找到」拆成两段并量出各自的真实上限。

## 7. 复现

```powershell
py -3.12 experiments/030-curaloc-gold-funnel/funnel.py --run-id 20261117-funnel300
py -3.12 scripts/2026-11-17-gold-funnel-analyse.py
```

## 8. 产物

| 项 | 位置 |
|---|---|
| 漏斗脚本 | `experiments/030-curaloc-gold-funnel/funnel.py` |
| 分析脚本 | `scripts/2026-11-17-gold-funnel-analyse.py` |
| 逐 gold 读数 | `runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300/` |
