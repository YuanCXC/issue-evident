# Q2 信号抽取说明（features_text.jsonl / features_source.jsonl）

- 实验：`experiments/002-multi-target-census/README.md` §4（候选信号）
- 代码：`experiments/002-multi-target-census/code/signals.py`
- 产物目录：`runs/early-probes/002/20261108T0117-mtcensus/`
- 运行时间：2026-11-08（本地时区）
- 本文档只记录**特征定义、正则原文、实测耗时、覆盖率、失败样例**；信号与目标数 `m` 的相关性判定属 Q2 判据（§5）的事，不在本文档内。

---

## 1. 产物

| 文件 | 行数 | 覆盖 | 族 | 是否需要扫快照 | 实测耗时 |
|---|---|---|---|---|---|
| `features_text.jsonl` | 2294 | test split 全量 | T / R / F / M | 否（纯文本） | **1.4 s** |
| `features_source.jsonl` | 300 | Lite validated 300 | C / H（+ M 的快照比对分支） | 是 | **11.9 min** |

两份文件都以 `iid` 为键，一题一行，字段名固定（见 §2、§3）。`features_source.jsonl` 里同时有 C/H 与 M 的比对分支，是因为 M 族在 README §4 的取得方式是「正则 + 与快照路径比对」，只有拿到快照路径集合才能算。

---

## 2. T / R / F / M 四族（`features_text.jsonl`，2294 行）

### 2.0 公共预处理

1. 换行归一：`\r\n`、`\r` → `\n`。
2. **HTML 注释屏蔽**（`RE_HTML_COMMENT`）：`<!-- ... -->` 整段替换为等行数空行。原因是 astropy / django 的 issue 模板把 `Steps to Reproduce` 之类的提示写在 HTML 注释里（例如 `astropy__astropy-13438` 的 `<!-- ### Steps to Reproduce ... -->`），不屏蔽会把模板样板误计成要求，且 R-4 会把整段模板当「复现步骤段」。
   - 例外的例外：`t_n_chars` 与 `t_n_nonempty_lines` 用**未屏蔽**的原始正文，保证长度类信号是「issue 实际给的字符量」。

```
RE_HTML_COMMENT  <!--.*?-->
```

### 2.1 T 族（文本长度）

| 字段 | 定义 | 取得方式 |
|---|---|---|
| `t_n_chars` | issue 正文字符数（原始正文，含模板注释） | `len(ps)` |
| `t_n_nonempty_lines` | 非空行数（`line.strip()` 为真） | 逐行 |
| `t_n_code_blocks` | 围栏代码块对数 = `floor(``` 行数 / 2)` | `RE_FENCE` |
| `t_n_paragraphs` | 空行分隔的非空段落数 | `PARA_SPLIT` |

正则在先、字段含义在后，逐条可核：

```
RE_FENCE      ^```
PARA_SPLIT    \n[ \t]*\n
```

- `^```  ` 用 `re.M` 匹配行首围栏；每对围栏算 1 个代码块，落单的围栏（未闭合）被 `//2` 丢掉。
- 段落切分要求「空行」，行内单换行不算断段。

### 2.2 R 族（显式行为要求条数）

| 字段 | 定义 |
|---|---|
| `r_n_req_sentences` | 含情态/期望词（必须、应该、must、should、expected、expect、expects）的**句子**数 |
| `r_n_modal_hits` | 情态/期望词的**出现次数**（不按句子去重） |
| `r_n_bullets` | `-` / `*` / `+` 列表项条数 |
| `r_n_numbered` | `1.` / `1)` 编号条目条数 |
| `r_n_step_items` | 步骤/复现段头之后、到下一个 Markdown 标题之前的编号/列表条目条数 |
| `r_step_sections` | 命中步骤/复现段头的段数（用于诊断 R-4 是否触发） |

```
RE_MODAL       \b(?:must|should|expected|expects?)\b|必须|应该
RE_SENT_SPLIT  [.!?\u3002\uff01\uff1f]+|\n+
RE_BULLET      ^\s{0,3}[-*+][ \t]+\S
RE_NUMBERED    ^\s{0,3}\d+[.)][ \t]+\S
RE_STEP_HEAD   (?:steps?\s+to\s+reproduce|to\s+reproduce|how\s+to\s+reproduce|reproduc\w+|复现|步骤|重现)
RE_HEADING     ^\s{0,3}#{1,6}\s+\S
RE_STEP_ITEM   ^\s{0,3}(?:\d+[.)]|[-*+])[ \t]+\S
```

- 句子切分先按 `.!?`（含全角 `。！？`）与换行断开，再在句内找 `RE_MODAL`。
- `RE_MODAL` 的 `\b` 边界是为了不掉进 `shoulder`、`mustard` 这类词；中文不加 `\b`。
- R-4 的段头判定是**整行包含**（`search`，不是 `match`），段内条目用 `RE_STEP_ITEM`（`match`，仅行首）；段结束条件是遇到 Markdown 标题（`RE_HEADING`）或文件结束。
- `reproduc\w+` 同时吃掉 `reproduce` / `reproduced` / `reproducible` / `reproduction`。

### 2.3 F 族（现象计数）

| 字段 | 定义 |
|---|---|
| `f_n_traceback` | `Traceback` 出现次数 |
| `f_n_error_colon` | 「异常类名 + 冒号」出现次数（`TypeError:`、`Foo.BarError:`、`Error:`、`Exception:`） |
| `f_n_exception` | `Exception` 出现次数 |
| `f_n_code_fences` | 围栏行数（**不除以 2**，与 `t_n_code_blocks` 互为奇偶校验） |

```
RE_TRACEBACK     \bTraceback\b
RE_ERROR_COLON   \b(?:[A-Za-z_][\w.]*(?:Error|Exception)|Error|Exception)\s*:
RE_EXCEPTION     \bException\b
RE_FENCE         ^```
```

- `RE_TRACEBACK` 刻意只匹配裸词 `Traceback`，因为 SWE-bench 的 issue 里既有 `Traceback (most recent call last)` 也有只写 `Traceback:` 的片段；更严格的版本（要求括号后缀）会漏掉后者。
- `RE_ERROR_COLON` 要求冒号紧跟类名，避免把叙述句「we raised an error …」里的裸 `error` 计进去。

### 2.4 M 族（模块线索）

| 字段 | 定义 |
|---|---|
| `m_n_py_paths` | issue 提及的 `.py` 路径**去重数**（分隔符 `\` `/` 都认，归一化为 `/`） |
| `m_n_py_path_mentions` | 同上但**不去重**（含重复提及次数） |
| `m_n_dotted_uniq` | `module.function` 形态标识符（≥2 段点号）去重数 |
| `m_n_dotted_total` | 同上不去重 |

```
RE_PY_PATH  (?<![\w./%\\-])(?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])+[\w.-]+\.py\b|(?<![\w./%\\-])[\w.-]+\.py\b
RE_DOTTED   \b[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+\b
```

- `RE_PY_PATH` 的左侧否定断言 `(?<![\w./%\\-])` 是防「路径中间截断」：不加它时 `c:\Users\...\flatten.py` 会被从 `3A/Users/...`（URL 转义 `%3A` 的尾巴）开始匹配，产出假路径（实测 `matplotlib__matplotlib-25772` 的 18 个「路径」全是被 `%3A` 污染的半截串）。加了 `%` 与 `\\` 到否定集后该题归零，符合「issue 并没有给出仓库内路径」的事实。
- 盘符前缀 `(?:[A-Za-z]:[\\/])?` 允许匹配 Windows 绝对路径，然后由 `extract_py_paths` 归一化：`\`→`/`，去掉盘符前缀与前后 `./`，便于与快照的仓库相对路径做比对。
- `RE_DOTTED` 用 `NON_CODE_SUFFIX` 黑名单剔掉文件后缀形态（`foo.py`、`x.json`、`a.b.md` 等），避免和 `RE_PY_PATH` 重复计数。
- **注意**：`RE_DOTTED` 极难被文件系统验证，实测最大 1035（`pydata__xarray-3637` 的栈回溯里全是 `IPython.core.*`），参见 §6 的可靠性讨论。

---

## 3. C / H 两族（`features_source.jsonl`，300 行）

### 3.0 分词器（与 001 逐字一致）

直接复制 `experiments/001-cross-granularity-complementarity/code/complementarity.py` 的 `tokenize_text` / `WORD` / `CAMEL` / `STOP`（**复制，不 import、不改那个文件**），保证跨实验可比：

```
WORD   [A-Za-z_][A-Za-z_0-9]*
CAMEL  [A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+
```

切词流程：`WORD` 匹配标识符 → 按 `_` 拆 → 每段按 `CAMEL` 拆驼峰 → 小写 → 长度 ≥2 且不在 `STOP` 才保留。`STOP` 表 81 词，含英文虚词、Python 关键字与 `true/false/none` 等，与 001 相同。

### 3.1 快照访问与耗时

- 连接串：`file:...sqlite3?mode=ro&immutable=1`（只读 + immutable），全流程只有一个连接。
- `(repo, base_commit) → snapshot_id`：对 `snapshots` 表全表扫**一次**，2174 条存内存（`{...}` 字典），后续每题 O(1) 查。
- 每题 2 条 SQL，都按 `snapshot_id` 走索引，**不做** `payload_json` 的 `json_extract` 全库扫描：

```sql
-- 1) py 文件及其内容
SELECT m.path, f.payload_json FROM snapshot_file_memberships m
  JOIN file_versions f ON f.file_version_id=m.file_version_id
 WHERE m.snapshot_id=? AND m.path LIKE '%.py';

-- 2) 该快照全部 function/method 单元
SELECT m.path, e.payload_json FROM snapshot_file_memberships m
  JOIN evidence_units e ON e.file_version_id=m.file_version_id
 WHERE m.snapshot_id=? AND m.path LIKE '%.py'
   AND e.unit_type IN ('function','method');
```

内存策略：先取出全部 py 文件 payload，再逐文件 `json.loads` 取 `content` 并分词，算完该文件的贡献后把条目置 `None` 释放，故峰值是 O(文件数 + 最大单文件) 而非 O(全仓文本)。

**实测耗时**（`features_source.jsonl` 全部 300 题的 `timing` 字段汇总）：

| 阶段 | 合计 | 均值 | 最大 |
|---|---|---|---|
| `fetch_files_s`（取 py 文件 + 内容） | 10.4 s | 0.03 s | 0.07 s |
| `fetch_units_s`（取 function/method 单元） | 19.5 s | 0.06 s | 0.13 s |
| `scan_s`（分词 + 单元交集 + IDF/熵） | 669.4 s | 2.23 s | 5.36 s |
| **单题 wall**（含写盘） | **713.7 s** | **2.38 s** | 5.60 s |

**总时长 11.9 分钟**（300 题），远低于「> 60 分钟须报 Lead」的红线，未缩样。

跑前基准（3 题 + 12 repo 各 1 题）估算：12 repo 抽样均值 0.93 s/题 → 预估 4.7 min；实际 2.38 s/题 → 11.9 min。低估原因是抽样点集中在 astropy/matplotlib 段，而 django（114 题，2.40 s/题）与 sympy（77 题，4.46 s/题）在后段占比高，且 sympy 单题 `scan` 达 5 s（20927 个 function/method 单元 + 2.8 M 字符文本）。

分仓库实测：

| repo | 题数 | 合计 s | 均值 s |
|---|---|---|---|
| sympy/sympy | 77 | 343.8 | 4.46 |
| django/django | 114 | 273.2 | 2.40 |
| scikit-learn/scikit-learn | 23 | 31.9 | 1.39 |
| matplotlib/matplotlib | 23 | 29.2 | 1.27 |
| astropy/astropy | 6 | 10.8 | 1.80 |
| sphinx-doc/sphinx | 16 | 10.3 | 0.65 |
| pytest-dev/pytest | 17 | 6.5 | 0.38 |
| pylint-dev/pylint | 6 | 3.5 | 0.58 |
| pydata/xarray | 5 | 2.6 | 0.52 |
| mwaskom/seaborn | 4 | 1.2 | 0.30 |
| psf/requests | 6 | 0.5 | 0.08 |
| pallets/flask | 3 | 0.3 | 0.10 |

### 3.2 C 族（候选竞争度）

| 字段 | 定义 |
|---|---|
| `n_issue_terms` | issue 正文分词后的**去重**词项数（`set(tokenize_text(problem_statement))`） |
| `n_fn_units_total` | 该快照里可测的 function/method 单元数（有 `start_line`/`end_line` 且所属文件有内容） |
| `n_fn_units_no_span` | 有单元但无行区间 / 所属文件无内容，无法判断交集的单元数 |
| **`c_hit_units`** | 与 issue 词项有 ≥1 交集的 function/method 单元数 |
| **`c_hit_max_file_share`** | `c_hit_units` 中同一文件贡献的最大占比 = `max(每文件命中数) / c_hit_units` |
| `c_hit_file_spread` | 有命中的文件数（诊断用，判断命中是否被少数文件垄断） |
| `n_py_files` | 该快照的 py 文件数 |

单元词项 = `tokenize_text(qualified_name 或 symbol)` ∪ 该单元行区间内每一行的 `tokenize_text`。行区间是 `[start_line, end_line]` **闭区间**，1 基，与 `evidence_units` 语义一致。

### 3.3 H 族（查询聚焦度）

| 字段 | 定义 |
|---|---|
| `h_idf_entropy` | issue 词项在 function/method 单元文档集合上的 **IDF 加权熵**（见下） |
| `h_idf_entropy_norm` | `h_idf_entropy / log(k)`，`k` 为 df>0 的词项数；k≤1 时取 0 |
| `h_n_terms_df_pos` | 在快照单元里 df>0 的 issue 词项数 |
| **`h_fn_hit_ratio`** | 能命中 ≥1 词函数的比例 = `c_hit_units / n_fn_units_total` |

> **共线声明（建模必读）**：`h_fn_hit_ratio` 与 `c_hit_units / n_fn_units_total` 是**完全相同的量**（`signals.py` 里就是同一行除法算出来的），实测 300/300 题**逐位相等**（max |diff| = 0.0）。二者**不得同时入模**：P1 的 Spearman ρ 会得出同一个值（不构成独立证据），P2 的多变量模型会因完全共线给出虚高的特征重要性。取其一即可；本文档 §6 第 4 条给出保留建议。

IDF 用与 001 相同的 BM25 式子（`N` = 单元数，`df` = 含该词的单元数）：

```
idf(t) = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
H      = -Σ_t  (idf(t) / Σ idf) * ln(idf(t) / Σ idf)      -- 对 df(t)>0 的 issue 词项求和
```

**熵的取值含义**：词项 IDF 分布越均匀，熵越高（归一化后接近 1）；某几个词项 IDF 极高（只在极少数函数里出现，即「罕见词」）时熵降低。实测归一化熵范围 `0.9396 ~ 0.9927`，几乎恒为高值——见 §6。

### 3.4 M 族补充分支（需快照）

README §4 对 M 族的取得方式写的是「正则 + 与快照路径比对」，故在 source 阶段补了比对分支：

| 字段 | 定义 |
|---|---|
| `m_n_py_paths_in_snapshot` | issue 提及的 `.py` 路径中，能在快照 py 路径集合里**对上**的数量（exact + suffix 去重口径） |
| `m_n_py_paths_exact` | 与快照路径**完全相等**的数量 |
| `m_n_py_paths_suffix` | 不完全相等、但以 `/<提及路径>` 结尾的数量（issue 常只写 `wcsapi/fitswcs.py` 而快照里是 `astropy/wcs/wcsapi/fitswcs.py`） |
| `m_n_py_paths_basename` | 只按**文件名**能对上的数量（最宽松口径） |

比对只在已取到的 `path` 列表上做集合判定，**不额外查库**。

---

## 4. 六族实测分布

### 4.1 T / R / F / M（2294 题，`features_text.jsonl`）

| 字段 | min | p25 | median | p75 | max | 零值率 |
|---|---|---|---|---|---|---|
| `t_n_chars` | 35 | 605 | 1100 | 2029 | 57124 | 0.0% |
| `t_n_nonempty_lines` | 1 | 8 | 20 | 41 | 752 | 0.0% |
| `t_n_code_blocks` | 0 | 0 | 0 | 2 | 14 | 53.0% |
| `t_n_paragraphs` | 1 | 2 | 3 | 10 | 138 | 0.0% |
| `r_n_req_sentences` | 0 | 0 | 1 | 2 | 16 | 43.1% |
| `r_n_modal_hits` | 0 | 0 | 1 | 2 | 16 | 43.1% |
| `r_n_bullets` | 0 | 0 | 0 | 0 | 55 | 86.9% |
| `r_n_numbered` | 0 | 0 | 0 | 0 | 28 | 97.5% |
| `r_n_step_items` | 0 | 0 | 0 | 0 | 11 | 96.1% |
| `r_step_sections` | 0 | 0 | 0 | 0 | 4 | 79.1% |
| `f_n_traceback` | 0 | 0 | 0 | 0 | 6 | 84.2% |
| `f_n_error_colon` | 0 | 0 | 0 | 1 | 41 | 74.2% |
| `f_n_exception` | 0 | 0 | 0 | 0 | 14 | 98.1% |
| `f_n_code_fences` | 0 | 0 | 0 | 4 | 28 | 52.9% |
| `m_n_py_paths` | 0 | 0 | 0 | 0 | 21 | 76.0% |
| `m_n_py_path_mentions` | 0 | 0 | 0 | 0 | 200 | 76.0% |
| `m_n_dotted_uniq` | 0 | 1 | 3 | 7 | 1035 | 13.4% |
| `m_n_dotted_total` | 0 | 1 | 5 | 11 | 1107 | 13.4% |

非零覆盖率（全量 2294 / Lite 300）：`t_n_chars` 100/100%，`t_n_code_blocks` 47.0/51.7%，`r_n_req_sentences` 56.9/56.0%，`r_n_bullets` 13.1/11.0%，`r_n_numbered` 2.5/0.7%，`r_n_step_items` 3.9/2.0%，`f_n_traceback` 15.8/21.3%，`f_n_error_colon` 25.8/34.3%，`f_n_exception` 1.9/2.3%，`m_n_py_paths` 24.0/28.7%，`m_n_dotted_uniq` 86.6/81.7%。

### 4.2 C / H（300 题，`features_source.jsonl`）

| 字段 | min | p25 | median | p75 | max | 零值率 |
|---|---|---|---|---|---|---|
| `n_issue_terms` | 7 | 35 | 53 | 77 | 435 | 0% |
| `n_fn_units_total` | 616 | 7492 | 24230 | 27300 | 42560 | 0% |
| `n_fn_units_no_span` | 0 | 0 | 0 | 0 | 0 | 100% |
| `n_py_files` | 75 | 891 | 1376 | 2624 | 2757 | 0% |
| `c_hit_units` | 405 | 5635 | 10810 | 17310 | 30550 | 0% |
| `c_hit_max_file_share` | 0.0144 | 0.0207 | 0.0323 | 0.0629 | 0.3457 | 0% |
| `c_hit_file_spread` | 46 | 461 | 942 | 1294 | 1544 | 0% |
| `h_idf_entropy` | 1.683 | 3.426 | 3.818 | 4.194 | 5.400 | 0% |
| `h_idf_entropy_norm` | 0.9396 | 0.9794 | 0.9828 | 0.9853 | 0.9927 | 0% |
| `h_fn_hit_ratio` | 0.0537 | 0.446 | 0.638 | 0.798 | 0.9635 | 0% |
| `m_n_py_paths_in_snapshot` | 0 | 0 | 0 | 0 | 4 | 81.7% |
| `m_n_py_paths_exact` | 0 | 0 | 0 | 0 | 4 | 94.3% |
| `m_n_py_paths_suffix` | 0 | 0 | 0 | 0 | 4 | 87.3% |
| `m_n_py_paths_basename` | 0 | 0 | 0 | 0 | 11 | 78.0% |

无缺失值：0 条 `error`，0 条 `null`。`n_fn_units_no_span` 全为 0 —— 该快照里所有 py function/method 单元都有可用行区间，没有「无法判断交集」的退化单元。

---

## 5. 失败样例与已知薄弱点（逐条可对照，不许删）

### 5.1 R-4 的散文误触发（已缓解，未根除）

`RE_STEP_HEAD` 里含 `reproduc\w+`，会命中散文中「I couldn't reproduce」「Here is an example to reproduce this issue」这类句子，把其后到下一个 Markdown 标题之间的所有列表项都算进 `r_n_step_items`。

屏蔽 HTML 注释后，散文式命中不影响模板样板（实测「长度 >120 且非标题行」的散文式段头命中数为 48 行，屏蔽注释前后同为 48 —— 说明模板注释里的 `Steps to Reproduce` 是被 `strip_html_comments` 挡住的**另一类**误触发，不是这一类）；典型残留：

| iid | 触发片段 |
|---|---|
| `astropy__astropy-14539` | `I suspect the handling of VLAs is the culprit here as I couldn't reproduce the bug without using at least one VLA column.` |
| `django__django-11423` | `I encountered an issue with GenericRelations. Here is an example to reproduce this issue: ...` |
| `django__django-11555` | `During testing I discovered a strange bug ... You can find the full write up as ...` |
| `django__django-11559` | 同上（同一段文字的两个 issue） |

影响有限：`r_n_step_items` 零值率 96.1%，非零只有 90 题，误触发最多把个别题的该值抬高 1–3。**口径未在跑后调整**（README §4 要求跑前写死、跑后不增删），此处只登记。

### 5.2 R-4 把「环境信息」当步骤条目

`sphinx-doc__sphinx-8020` 与 `sphinx-doc__sphinx-9309` 的 `r_n_step_items` 实测都是 11（`r_step_sections=1`，即两个相邻段头只算了一次），但把条目打印出来看，其中相当一部分是**环境元数据**而不是复现步骤：

| iid | 计入的条目（节选） |
|---|---|
| `sphinx-doc__sphinx-8020` | `- OS: Linux - Ubuntu 20.04`、`- Python version: 3.8.3`、`- Sphinx version: 3.1.2`、`- Sphinx extensions:` + 7 条 `  - sphinx.ext.*`（子列表） |
| `sphinx-doc__sphinx-9309` | `- Observe linkcheck reporting a broken link:`、`- OS: macOS 11.3.1`、`- Python version: 3.8.10 and 3.9.5`、`- Sphinx extensions: none`、`- Extra tools: any common web browser` |

即 `RE_STEP_ITEM` 只判断「行首是 `-`/`*`/`+`/编号」，**不区分该行是步骤还是环境/版本信息**，嵌套子列表（`  - sphinx.ext.autodoc`）也一并计入。这是 R-4 的固有粗粒度，`r_n_step_items` 因此系统性偏高；本轮未加环境行过滤（属跑后调口径，禁止）。`r_n_step_items` 零值率 96.1%，受影响的是那 90 道非零题。

### 5.3 F-3 `Exception` 与 F-2 高度不重叠

`f_n_exception` 零值率 98.1%（只有 43 题命中），而 `f_n_error_colon` 零值率 74.2%。两者交叉：**561 题** `f_n_exception==0` 但 `f_n_error_colon>0`。原因：绝大多数 issue 写的是具体异常子类（`TypeError:`、`ValueError:`、`KeyError:`），只有极少数直接写 `Exception`。故 `f_n_exception` 作为独立信号在 300 题尺度上**接近恒 0，判别力极弱**（见 §6）。

### 5.4 M-1 路径在 Lite 300 上大量为 0

`m_n_py_paths` 零值率 76.0%（全量）/ 71.3%（Lite 300），去重后中位数 0、最大 21。多数 issue 不提任何仓库内 `.py` 路径。加上「与快照比对」分支后：能对上 ≥1 条的只有 **55/300 题**，按文件名对上也只有 **66/300 题**。

极端样例 `pylint-dev__pylint-7080`：`m_n_py_path_mentions=200`，去重 6 个 —— 因为 issue 里贴了一大段 pylint 自己的输出，每条消息都重复同一个路径（`src\gen\about.py:2:0: ...`）。**「提及次数」被日志型正文严重放大，不应作为强度信号使用。**

### 5.5 M-2 点号标识符不可验证

`m_n_dotted_uniq` 最大 1035（`pydata__xarray-3637`），内容是 IPython 栈回溯里的 `IPython.core.completer`、`IPython.core.completerlib` 等第三方模块路径，与本仓库目标函数无关。中位数只有 3，p90 为 14，故该信号**被少量超长栈回溯题主导**。原始计数未做截断（截断属阈值调整，不在本轮授权范围内）。

### 5.6 无 `no_snapshot` / `no_text` / `empty_query_terms` 失败

300 题全部命中快照（`snapshots` 表 2174 条覆盖 Lite 300 的 12 个 repo、300 个 `(repo, base_commit)` 组合，零缺失）；全部有非空 `problem_statement` 与 ≥7 个 issue 词项。`features_text.jsonl` 2294 题全部有非空正文（`t_ok` 全为 `true`，`t_n_chars` 最小 35）。

---

## 6. 在 300 题尺度上可能不可靠的信号（供 §5 P1 判定时预先知情）

以下判断**只基于本文件的分布统计**，不下「与 m 无关」的结论（那是 P1 的事）：

1. **`f_n_exception`**：非零仅 1.9%（43/2294），Lite 300 上 2.3%。接近常量，几乎无方差可利用。
2. **`r_n_numbered`**（非零 2.5%）、**`r_n_step_items`**（3.9%）、**`r_step_sections`**（20.9% 但中位数 0）：三者近零方差，且 R-4 有 §5.1 的散文误触发。在 300 题上大概率退化为「几乎全 0」的伪信号。
3. **`h_idf_entropy_norm`**：范围 `0.9396 ~ 0.9927`，标准差 0.0060 —— 数值上**几乎恒定**，可以预见在 300 题上与任何标签都不会有可观的相关（方差太小）。`h_idf_entropy`（未归一化）随 `k`（命中词项数）变化，标准差大一些，但实际上主要由 issue 词表大小驱动，与「聚焦度」的语义已有偏离。
4. **`h_fn_hit_ratio` 与 `c_hit_units/n_fn_units_total` 完全同值**（300/300 题 `|diff| < 1e-12`）。两者是**同一个量算了两遍**，多变量模型里不能同时进入（共线）。C 族应保留 `c_hit_units`（绝对规模）与 `c_hit_max_file_share`（集中度），H 族保留熵与比例，但需注意这一重复。
5. **`m_n_py_paths` / `m_n_py_path_mentions`**：76% 为 0，Lite 300 上 71% 为 0；且 `mentions` 被日志型正文放大到 200（§5.4）。与快照比对后仅 18.3% 的题能对上 ≥1 条。**「几乎全 0」的判断成立**，作为连续特征作用有限，最多当二值指示用。
6. **`m_n_dotted_uniq` / `m_n_dotted_total`**：虽然非零率 86.6%，但中位数 3、p90 14、max 1035 —— **重尾**。未做 log 变换或截断，线性模型会被 `pydata__xarray-3637`（1035）这类栈回溯题的单点主导。
7. **`c_hit_units` / `n_fn_units_total` / `n_py_files`**：这三个量都随仓库规模增长（sympy 20927 单元 vs psf/requests 616 单元，差 34 倍），**跨仓库不可比**。若 P1/P2 不按仓库归一化，仓库身份会混入信号。本轮未做归一化（属模型设计，不在特征抽取授权内），仅在此登记。
8. **`t_n_chars` 与 `r_n_modal_hits` 相关 0.237**（Pearson，2294 题）：R 族与 T 族并不独立，`r_n_modal_hits` 有相当部分是长度的函数。这可能让 P2/P3 里「按 issue 长度分箱取中位数」这一最简启发式（§5 P3 的对照组）比预期强。

---

## 7. 红线执行记录（可复核）

| 约束 | 执行方式 |
|---|---|
| 禁读 `patch` / `test_patch` / `FAIL_TO_PASS` / `PASS_TO_PASS` | `test.jsonl` 用 `json.loads(..., object_pairs_hook=_filter_pairs)` 在**解析阶段**按白名单 `{instance_id, repo, base_commit, version, problem_statement, hints_text}` 过滤；禁用键不进入 Python 内存。读入后另有 `assert not (set(d) & FORBIDDEN_KEYS)` 自检，2294 行全部通过（未触发）。全程未打印、未计数、未 debug 输出这四个键。 |
| 只允许输入 problem_statement + 修复前快照源码 + evidence_units / imports / attributes | 特征只依赖 `problem_statement`、`snapshots`（repo/base_commit → snapshot_id）、`snapshot_file_memberships`、`file_versions.payload_json.content`、`evidence_units`（`unit_type`、`start_line`、`end_line`、`qualified_name`、`symbol`）。`imports` / `attributes` 本轮未用（C/H 的冻结定义不需要它们）。未读取 `patch` 派生的任何量。 |
| DB 只读 | `sqlite3.connect("file:...?mode=ro&immutable=1", uri=True)`，单连接，进程结束即关。 |
| 只走 snapshot_id / file_version_id 索引，不扫 payload_json | 每条 SQL 都以 `m.snapshot_id=?` 起头，JOIN 走 `snapshot_file_memberships` 主键与 `idx_runtime_evidence_file_version` / `idx_runtime_membership_file_version`。无 `json_extract`，无 `file_versions` 全表扫。 |
| 不碰 `experiments/001-*` / `runs/early-probes/001/`，不杀进程 | 只**读** 001 的 `complementarity.py` 以复制分词器（复制而非 import，未写入该目录）。全程未启动或终止任何 python 进程（本条要求的「不运行或终止任何 python 进程」指不干扰另一窗口的 001 任务；本任务自己的脚本由本会话启动，未 touch 001 的进程）。 |
| 不执行仓库代码、不装依赖、不联网 | 只做文本正则与 SQL 读取，无 `subprocess`、无 `eval(compile(...))`。 |
| 不自行缩样 | 全量 2294 + 全量 300，无 `--limit`。 |

---

## 8. 复现命令

```bash
cd E:/Code_Personal/Subject/evident

# T/R/F/M，全量 2294，约 1.4 s
python experiments/002-multi-target-census/code/signals.py --stage text

# C/H（含 M 快照比对分支），Lite 300，约 11.9 min
python experiments/002-multi-target-census/code/signals.py --stage source

# 单题耗时基准（不写正式产物）
python experiments/002-multi-target-census/code/signals.py --stage bench --limit 3 --outdir scratch/q2
```

`--stage text` 无条件覆盖 `features_text.jsonl`；`--stage source` 无条件覆盖 `features_source.jsonl`；`--stage bench` 只写 `bench_source.jsonl` 到 `--outdir`。

---

## 9. 字段清单（校验用）

`features_text.jsonl`（21 字段）：
`iid, repo, t_n_chars, t_n_nonempty_lines, t_n_code_blocks, t_n_paragraphs, r_n_req_sentences, r_n_modal_hits, r_n_bullets, r_n_numbered, r_n_step_items, r_step_sections, f_n_traceback, f_n_error_colon, f_n_exception, f_n_code_fences, m_n_py_paths, m_n_py_path_mentions, m_n_dotted_uniq, m_n_dotted_total, t_ok`

`features_source.jsonl`（20 字段，含嵌套 `timing` 4 子字段）：
`iid, repo, snapshot_id, n_issue_terms, n_fn_units_total, n_fn_units_no_span, n_py_files, c_hit_units, c_hit_max_file_share, c_hit_file_spread, h_idf_entropy, h_idf_entropy_norm, h_n_terms_df_pos, h_fn_hit_ratio, m_n_py_paths_in_snapshot, m_n_py_paths_exact, m_n_py_paths_suffix, m_n_py_paths_basename, timing{fetch_files_s, fetch_units_s, scan_s}, wall_s`
