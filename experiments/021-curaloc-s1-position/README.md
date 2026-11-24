# 021 准入集外真实函数的 S1 文件位置归因

> 状态：**预注册**。判据、口径、停止线在首次运行之前冻结；运行后只在 §8 追加读数，不回改判据。
> 边界：**零模型调用、零 embedding、不改 `src/`、不改 012/017/018/019/020**。
> 本轮**只做离线归因**，不提出任何新的 S1 算法。

## 1. 这一版要回答的唯一问题

020 给出一个数：372 个 gold 里 **106 个不在准入集**，且这 106 个所在文件的函数
**零个**进过准入集。020 的措辞是「瓶颈在 S1」。

用户 2026-11-17 指出这个措辞过强，并给出理由：CuraLoc 的 S1 到准入之间有三道**不同**的机关，

| 机关 | 具体形态 | 失败时应研究的环节 |
|---|---|---|
| ① 推荐列表 | 模型给 6–10 个/视角，合并去重后排序，**取前 15** | 文件检索与排序 |
| ② 文件窗口 | 只有前 `F=10` 个进 `admit()` | 窗口截断 |
| ③ 函数准入 | 前 `T=3` 个文件**全符号纳入**；第 4–10 个还要满足结构条件 | 函数准入规则 |

真实函数没进准入集，可能是三者中任何一个的后果。**把它们混成「S1 定位失败」会指错方向。**

> 故本轮只做一件事：**对 020 的 106 个准入集外 gold，统计它们所在文件在 S1 排序里的位置。**

四档（用户指定）：

| 档 | 位置 | 若集中在这里意味着 |
|---|---|---|
| A | 第 1–3 名 | **构造上不可能**（见 §2.2），出现即实现缺陷 |
| B | 第 4–10 名 | 瓶颈是**函数准入规则**，不该改文件排序 |
| C | 第 11–15 名 | 只是**窗口截断**，不必重做文件定位 |
| D | 第 15 名之后，或完全未被推荐 | **文件检索/排序**才是问题 |

同时记录每个目标**是否已被 BM25 池覆盖**——这是 019／020 反复确立的纪律：
被 BM25 拿到的东西不构成独立增量。

## 2. 口径（运行前冻结）

### 2.1 「位置」的定义必须唯一

`scoped_files` 就是 `ranked_files()` 的返回值，它的顺序**就是** S1 排序。故：

```
position(path) = index(path, scoped_files) + 1     # 1-based
```

**用落盘的 `scoped_files`，不重新跑 S1。** 理由：
1. 落盘列表是模型真实投票 + `file_neighbors` 扩展的结果，重跑无法复现；
2. 本轮边界是「零模型调用」，重放 S1 会引入不可控差异；
3. 012 的 `Rows` 已含该字段，300 题全有。

### 2.2 档 A 是构造上的空档（先写成断言，不写成读数）

`admit()` 的第 246–247 行：

```python
top = set(paths[:T])                      # 前 3 个文件
for path in paths[:F]:                    # 前 10 个
    all_symbols = path in top or bool(self.file_imports[path] & top)
```

`paths[:T]` 的文件**无条件全部符号纳入**。所以：

> **若某 gold 的函数在准入集外，它所在的文件绝不可能是第 1–3 名。**

这不是经验发现，是 `admit()` 的直接推论。故：

- 若档 A 出现任何一条，**判实现缺陷并停止**（A1 断言）。
- 档 A 的读数恒为 0 **不得**作为「S1 没在这些题上出错」的证据。

### 2.3 档 D 必须再分两类

用户把「第 15 名之后」与「完全未被推荐」并成一档，但两者含义不同：

| 子档 | 定义 | 含义 |
|---|---|---|
| **D1 截断** | 模型**提名过**该文件，但在去重排序后落在 >15 | 排序问题，窗口放宽可能救回 |
| **D2 未提名** | 模型 3 个视角都没提这个文件 | 检索问题，放宽窗口无效 |

`ranked_files()` 先按「被几个视角提名」降序排，再 `[:15]` 截断。故 D1 存在的前提是
模型投票的不同文件数 > 15。**020 已实测：118/300 题的模型投票数 > 15，最大 30。**
所以 D1 不是空档，必须单列。

`file_neighbors()` 的扩展（最多 8 个、每个种子最多 2 个）也会往 `scoped_files` 里加文件。
这些文件**模型没提名过**，但它们仍可能排进前 15。故判定顺序是：

```
若 path ∈ scoped_files        → 按 index+1 落档 A/B/C
否则若 path ∈ 模型提名的文件集 → D1（截断）
否则                          → D2（未提名）
```

注意：被 `file_neighbors` 扩展进来但排在 >15 的文件，属于 D1 还是 D2 有歧义。
**本轮的取法：`file_neighbors` 的产物只可能出现在 `scoped_files` 里，不会出现在
「模型提名集」里，故它若不进 scoped_files 就无法判定来源——记为 D2，并在 §8 报出这类数量。**

### 2.4 分母：只算「该 gold 的文件里，函数没进准入集」

020 的 `unadmitted_gold` 定义是「gold key 的所有归属 sid 都不在准入集」。
本轮沿用，不重新定义。**关键**：一个 gold 的文件可能进在前 10，但该函数因结构条件没被准入
（`all_symbols` 为 False 且 `connected(sid)` 不碰 top）。这正是档 B。

### 2.5 与 020 的读数必须对得上

本轮必须复现 020 的 `unadmitted_gold = 106`。若不等，**先查差异再报读数**——
019 的事故（同一 run-id 混入旧口径行）就是这样发生的。

## 3. 断言（任一失败判实现缺陷，停止）

| 断言 | 内容 |
|---|---|
| A1 | 档 A（第 1–3 名）必须为 **0**。出现即 `admit()` 推论被违反，实现有错 |
| A2 | 本轮复现的 `unadmitted_gold` 总数必须等于 020 的 **106** |
| A3 | `position()` 必须能从落盘 `scoped_files` 确定性复算；抽样 5 题人工核对 |
| A4 | 档 B 的每个 gold，其文件必须在 `scoped_files[:10]` 内，且该函数确实 `∉ admitted` |
| A5 | 四档计数之和必须等于该题 `unadmitted_gold`；不得有落不进任何档的 gold |
| A6 | 模型提名集必须能复算：抽 3 题，从落盘 `requests.jsonl` 的 S1 回复重新解析，核对提名文件集 |

A1 是「构造推论」的守卫，A5 是「分档完备」的守卫，A6 防「提名集解析错了导致 D1/D2 颠倒」。

## 4. 判据（运行前冻结）

本轮**不判成败**，只产出分布。但必须按下面的规则**解读**，不得在读数出来前预设结论：

| 序 | 情形 | 解读 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | 档 B ≥ 50% | **瓶颈是函数准入规则**，不该改文件排序 |
| 3 | 档 C + D1 ≥ 50% | **瓶颈是窗口截断**，放宽窗口可能救回，无需重做检索 |
| 4 | 档 D2 ≥ 50% | **瓶颈是文件检索/排序**，才轮到换 S1 |
| 5 | 无单一档 ≥ 50% | 缺陷分散，**按档分别报告**，不得合并成「S1 不行」 |
| 6 | 某档 < 5 条 | 该档标注「量太小，不作结论」 |

第 6 条是 018／020 的教训：小样本上不判方向，只报数。

**无论结果如何，本轮不提出新的 S1 算法。** 用户已明确这一点。

## 5. 已知风险（不掩盖）

1. **106 个 gold 分散在约 87 题**（020 的 `mechanism300` 跑出 87 题有准入集外 gold）。
   若某档只有个位数，按 §4 第 6 条只报数。
2. **`scoped_files` 含 `file_neighbors` 扩展的文件。** 位置含义因此混合了
   「模型排的」与「结构扩展加的」。D1/D2 的判定要按 §2.3 的顺序，
   且扩展文件的归类有歧义，须在读数里如实标注数量。
3. **gold 的 key→sid 映射仍有 2 例未映射**（020 §8.6，0.54%）。本轮沿用同一映射规则，
   不重新引入新的歧义来源。
4. **不重跑 S1。** 若落盘 `scoped_files` 与当时的排序有出入（例如 `file_neighbors`
   的迭代顺序依赖 set 顺序），本轮无法发现。A3 的抽样核对只能覆盖 5 题。

## 6. 样本、成本与运行

- 题集：020 的 `20261117-lite300` 里 `unadmitted_gold > 0` 的题（约 87 题）。
- 只读：SQLite 快照、`runs/early-probes/002` 的 snapshot 映射与题面、012 基线的 `rows.jsonl`
  与 `requests.jsonl`、`runs/009` 的池缓存。gold 只用于分档计数。
- **成本预估（AGENTS §7 规则 5）**：单题只建 `Repository` + 一遍 `admit()`，
  020 实测同类操作 13.4 s/题 → 87 题约 **20 分钟**。闸门 1800 MiB。
- 内存纪律：`memguard.watch(1800)`、逐题 `check()`、逐题 `del repo` ＋ `gc.collect()`、
  逐题追加 `rows.jsonl`，可断点续跑，`REQUIRED_FIELDS` 校验。
- 产物：`runs/s1-file-selection/021-curaloc-s1-position/<批次名>/`。

## 7. 运行命令

```powershell
py -3.12 experiments/021-curaloc-s1-position/position.py --run-id <批次名> --limit 5
py -3.12 experiments/021-curaloc-s1-position/position.py --run-id <批次名> --limit 87
```

## 8. 读数（运行后追加）

### 8.1 断言

| 断言 | 结果 |
|---|---|
| A1（档 A 必须为 0） | **0**，`admit()` 推论成立 |
| A2（与 020 的 106 对得上） | **106 = 106**，完全一致 |
| A3（位置可从落盘 `scoped_files` 复算） | 通过 |
| A4（档 B 文件在前 10 内） | 18/18 通过 |
| A5（四档之和 = `unadmitted_gold`） | 87/87 通过 |
| A6（提名集可复算） | 87/87 通过，无解析失败 |

A2 的适用范围已修正：`--limit 5` 的冒烟上曾报 `a2_matches_020=false`，那是把
「样本不全」当成了「口径不一致」。断言必须自带适用范围（`a2_applicable`）。

### 8.2 四档分布（87 题，106 个准入集外 gold，`20261117-s1pos`）

| 档 | 位置 | 数量 | 占比 | BM25 池已覆盖 |
|---|---|---:|---:|---:|
| **A** | 第 1–3 名 | **0** | 0.0% | — |
| **B** | 第 4–10 名 | **18** | 17.0% | 10 |
| **C** | 第 11–15 名 | **5** | 4.7% | 2 |
| **D1** | 提名过但被 `[:15]` 截断 | **1** | 0.9% | 1 |
| **D2** | **模型完全未提名** | **82** | **77.4%** | 43 |

所有五档合计 106，与 020 逐位一致。**A 为 0 是构造推论，不是经验发现**，
不得当作「S1 在这些题上没出错」的证据。

### 8.3 三档的逐条核对

**档 B（18 条，函数准入规则失败）** —— 文件进了前 10，函数仍没被准入。
全部 18 条的两个准入条件实测如下：

| 条件 | 成立条数 |
|---|---:|
| `file_imports[path] & paths[:3]` 非空 | **0 / 18** |
| `connected(sid) & paths[:3]` 非空 | **0 / 18** |
| 该 gold 在 BM25 池内 | 10 / 18 |

**18 条无一例外，两个条件都不成立。** 这正是 `admit()` 的第二个分支——
第 4–10 名文件必须 `file_imports & top` 或 `connected(sid) & top` 才纳入。
两个都不成立，函数被排除。**档 B 是函数准入规则的精确失败，不是文件排序问题。**

逐条（`位置` 为文件在 `scoped_files` 中的 1-based 名次）：

| 题 | 位置 | 文件::函数 |
|---|---:|---|
| `django__django-14580` | 4 | `django/db/migrations/serializer.py::TypeSerializer.serialize` |
| `matplotlib__matplotlib-23964` | 4 | `lib/matplotlib/backends/backend_ps.py::RendererPS.draw_text` |
| `pylint-dev__pylint-5859` | 4 | `pylint/checkers/misc.py::EncodingChecker.open` |
| `pytest-dev__pytest-5413` | 4 | `src/_pytest/_code/code.py::ExceptionInfo.__str__` |
| `sphinx-doc__sphinx-8506` | 4 | `sphinx/domains/std.py::Cmdoption.handle_signature` |
| `django__django-13315` | 5 | `django/forms/models.py::apply_limit_choices_to_to_formfield` |
| `scikit-learn__scikit-learn-14092` | 5 | `sklearn/neighbors/nca.py::NeighborhoodComponentsAnalysis._validate_params` |
| `sphinx-doc__sphinx-11445` | 5 | `sphinx/util/rst.py::prepend_prolog` |
| `django__django-13448` | 6 | `django/db/backends/base/creation.py::BaseDatabaseCreation.create_test_db` |
| `sphinx-doc__sphinx-10325` | 6 | `sphinx/ext/autodoc/__init__.py::Documenter.filter_members.is_filtered_inherited_member` |
| `sphinx-doc__sphinx-10325` | 6 | `sphinx/ext/autodoc/__init__.py::exclude_members_option` |
| `django__django-11905` | 7 | `django/db/models/lookups.py::IsNull.as_sql` |
| `django__django-12125` | 8 | `django/db/migrations/serializer.py::TypeSerializer.serialize` |
| `django__django-14411` | 8 | `django/contrib/auth/forms.py::ReadOnlyPasswordHashWidget.get_context` |
| `matplotlib__matplotlib-25311` | 9 | `lib/matplotlib/offsetbox.py::DraggableBase.__init__` |
| `matplotlib__matplotlib-25311` | 9 | `lib/matplotlib/offsetbox.py::DraggableBase.on_motion` |
| `sympy__sympy-15346` | 9 | `sympy/simplify/trigsimp.py::_futrig` |
| `django__django-12184` | 10 | `django/urls/resolvers.py::RegexPattern.match` |

**档 C（5 条，窗口截断）** —— 文件排在第 11–15，`paths[:F]` 直接不要：

| 题 | 位置 | 文件 | 池 |
|---|---:|---|---|
| `django-11815` | 15 | `migrations/serializer.py::EnumSerializer.serialize` | 否 |
| `django-14999` | 11 | `migrations/operations/models.py::RenameModel.database_forwards` | 是 |
| `django-17087` | 11 | `migrations/serializer.py::FunctionTypeSerializer.serialize` | 否 |
| `psf__requests-2148` | 12 | `models.py::Response.iter_content.generate` | 否 |
| `sympy-14817` | 11 | `pretty.py::PrettyPrinter._print_MatAdd` | 是 |

**档 D1 只有 1 条**：`django-11910` 的 `MigrationAutodetector.generate_altered_fields`，
文件被模型提名过但排在 15 名之外。

### 8.4 D2 不是解析口径造成的假象（已核）

| 检查 | 结果 |
|---|---|
| D2 中 `nominated=True` 的条数 | **0** |
| D2 中 `in_scoped=True` 的条数 | **0** |
| D2 分布在多少个不同的文件 | **53**（不是少数大文件主导） |
| D2 中 BM25 池已覆盖 | 43 / 82（52.4%） |

53 个文件里最多的是 `django/db/models/fields/__init__.py`（8 次），
其余分散。**D2 是「模型三个视角都没有提到这个文件」，不是「提到了被挤掉」。**

### 8.5 与 S1 结构的关系

| 量 | 值 |
|---|---:|
| 模型提名文件数 > 15 的题 | 48 / 87 |
| `scoped_files` 长度 > 10 的题 | 62 / 87 |

即：模型平均每视角给 10 个（实测 3 视角合计 10–30 个，不是提示词要求的 6–10），
合并后常超 15，`[:15]` 确实在截断。但**被截断的只有 1 条 gold**（D1），
说明截断不是主要损失来源。

## 9. 判定

### 9.1 按预注册 §4 执行

| 序 | 条件 | 实测 | 结果 |
|---|---|---|---|
| 1 | 任一断言失败 | 全通过 | 通过 |
| 2 | 档 B ≥ 50% | **17.0%** | 未触发 |
| 3 | 档 C + D1 ≥ 50% | 5.7% | 未触发 |
| 4 | **档 D2 ≥ 50%** | **77.4%** | **触发** |
| 5 | 无单一档 ≥ 50% | — | 不适用 |
| 6 | 某档 < 5 条 | C=5、D1=1 | D1 标注「量太小，不作结论」 |

### 9.2 结论

**瓶颈是文件检索/排序，不是窗口截断，也不是函数准入。**

这个结论比 020 的「瓶颈在 S1」精确了一层，也修正了它的粗糙之处：

1. **77.4% 的准入集外 gold，其文件根本没被模型提名。**
   82/106 条，分布在 53 个不同文件里，不是大文件特性，也不是解析口径造成的。
   **换 S1 的文件检索/排序是对的方向。**
2. **窗口截断几乎不是问题。** 档 C + D1 合计只有 6 条（5.7%）。
   虽然 48/87 题的模型提名数超过 15、`[:15]` 确实在截断，
   但截断掉的 gold 只有 1 条。**放宽 `F=10` 或 15 截断，收益上限是 6 条。**
3. **函数准入规则的失败是真实但次要的。** 档 B 18 条（17.0%），
   且 18/18 都满足 `file_imports_top=False` 且 `connected_to_top=False`——
   这是 `admit()` 第二个条件的精确失败。但只占 17%。
4. **用户的三分法是对的，且比例明确。** 若按「S1 文件定位 / 窗口 / 准入规则」
   分责：文件定位 **81.1%**（D1+D2 = 83）、窗口 **4.7%**（C）、准入 **17.0%**（B）。

### 9.3 必须随结论一起读的边界

1. **D2 的 82 条里，43 条 BM25 池已覆盖。** 这意味着「模型没提名」不等于
   「这个文件在仓里不可检索」——纯词面检索能拿到一半以上。
   故「换 S1」不等于「换成一个更强的检索器就能解决」；
   还需要解释「为什么模型在知道 issue 的情况下仍然没提到它」。
2. **档 A 恒为 0 是构造性的，本轮完全无法评估 S1 在前 3 名上的表现。**
   要评估那部分，必须换一个不依赖 `admit()` 的起点定义。
3. **D1/D2 的划分依赖「模型提名集」的解析。** 该解析在 300 题上 100% 成功（A6），
   但若模型在 `reason` 里提到文件名而 `path` 字段没写，本轮不会计入提名。
   这是一个已知的、方向单一的漏计（会把 D1 误算成 D2），实际影响很小（D1 本就只有 1 条）。
4. **本轮没有提出、也没有评估任何新的 S1 算法。** 用户明确要求只做分布分析。
   82 条 D2 说明「有活干」，但**不能说这 82 条一定可被某个算法救回**——
   它们中有 43 条连词面检索都已覆盖，说明问题可能在「文件级排序」而非「文件级召回」。

### 9.4 对下一步的含义

用户设定：「等这四档数据出来，再决定 S1 究竟需要替换哪个机制。」

数据支持的决定是：**研究与 S1 文件检索/排序相关的那一环（81.1%），
不要动窗口（4.7%），函数准入（17.0%）留作次要分支。**

但 9.3 第 1 条必须一起读：82 条里一半已被 BM25 覆盖，
所以下一个问题不是「如何召回更多文件」，而是
**「模型为什么在读过 issue 之后，仍然没有提名一个词面检索就能排进前 200 的文件」**。
这个问题不解决，换任何检索器都只是在同一个 D2 池子里换排序。

## 10. 复现

```powershell
py -3.12 experiments/021-curaloc-s1-position/position.py --run-id 20261117-s1pos --limit 90
```
