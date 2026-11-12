"""多查询拆解：把 issue 按自身结构切成几段，各自检索，再 RRF 融合。

## 来源与定位（必须与文档一致，不得含糊）

本模块实现的是**已发表方法的标准组件**，不是本法提出：

  · RRF 融合 —— Cormack 等 2009；
  · 查询改造 / 查询消减 —— IRBL 的既有主线（BLIZZARD 2018、IQLoc 2025、
    BRaIn 2025、Reformulate-Retrieve-Localize 2025、BoostNSift 2021）；
  · 把 bug report 拆成自包含单元 —— 已有实证研究（arXiv:2504.20911, 2025）；
  · 多查询 + RRF —— RAG-Fusion (arXiv:2402.03367, 2024)。

文档口径见 docs/design/2026-11-09-约束证据动作闭环预注册协议.md §4.26 / §4.27。
**措辞纪律**：只能说「采用并量化了多查询融合的效应」，不得说「提出了多变体查询机制」。

## 两个切分档（读数不同，必须选对）

同一套融合算法，切分范围不同，读数差 1.08pp。两档都有 §4.26 的实测出处：

| level | 切什么 | §4.26 对应臂 | K=10 | 出处 |
|---|---|---|---:|---|
| `"section"` | title + 各 markdown section | `rrf_section` | **43.28%** | multiquery-mechanism.py |
| `"full"` | 上面两类 + code 块 + traceback + backticks + errors 行 | `rrf_sub` | 42.20% | multiquery-bm25.py |

**默认 `"section"`**，理由：§4.26 记录的标题读数 43.28% 是这一档，
文档里的 +6.99pp / p=0.0059 也是这一档。集成必须落在文档写的那一档上，
否则报告里的数与实际跑的东西对不上——这是我在第一版实现里犯的错：
代码写的是 "full" 档，docstring 里标的却是 "section" 的读数。

**为什么 "full" 档更差**：§4.25 的留一消融已经量过——去掉 code 块 +0.00pp、
去掉 errors +0.54pp、去掉 traceback +0.54pp，即这三类子查询本身就是**噪声**。
它们把 RRF 的票数摊薄了。

## 实测效应（294 题 / 372 gold，K=10，零模型调用）

  single       36.29%
  section      43.28%   +6.99pp，p=0.0059，44 赢 / 21 输
  full         42.20%
  剔除 title   −6.99pp（p=0.0001）；剔除 code 块 +0.00pp

## 为什么只能接在函数层

`build_candidates` 用 `allf`（全仓函数序）的首次出现顺序取窗口文件，
**不读 s0_paths**。故多查询必须作用在 `Pool.functions` 的排序上；
单独重排 s0_paths 对候选窗口零影响（已实测：seeds 前 6 覆盖 1 个文件，
allf 前 6 覆盖 3 个文件）。
"""
from __future__ import annotations

import heapq
import re
from collections import Counter, defaultdict

TICK = chr(96)
FENCE = TICK * 3

SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)
FENCE_RE = re.compile(FENCE + r"[a-zA-Z0-9_+-]*\n(.*?)" + FENCE, re.S)
TRACE_RE = re.compile(r'File "([^"]+)", line (\d+)(?:, in (\S+))?')
TICK_RE = re.compile(TICK + r"([^" + TICK + r"\n]{2,80})" + TICK)
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{2,}")
ERR_RE = re.compile(r"\b\w*(Error|Exception|Warning|Traceback)\b")

LIST_TOP = 40
"""每条子查询各取前多少名参与融合。§4.25 已证 10/20/80 都不优于 40。"""

RRF_K = 60
"""RRF 平滑常数。Cormack 原文取 60，§4.25 已证 k=10/20/100 都不优于 60。"""

SECTION_MAX = 1200
CODE_MAX = 900
ERR_MAX = 900


def _sections(body: str):
    """按 markdown 标题切段。返回 [chunk, ...]，不含标题行本身。"""
    out = []
    pos = 0
    for m in SECTION_RE.finditer(body):
        if m.start() > pos:
            c = body[pos:m.start()].strip()
            if c:
                out.append(c)
        nxt = SECTION_RE.search(body, m.end())
        end = nxt.start() if nxt else len(body)
        c = body[m.end():end].strip()
        if c:
            out.append(c)
        pos = end
    if pos < len(body):
        t = body[pos:].strip()
        if t:
            out.append(t)
    return out


def title_of(body: str) -> str:
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


LEVEL_SECTION = "section"
LEVEL_FULL = "full"
LEVELS = (LEVEL_SECTION, LEVEL_FULL)
DEFAULT_LEVEL = LEVEL_SECTION


def split_queries(text: str, level: str = DEFAULT_LEVEL):
    """切成 [(kind, qtext), ...]。kind 供留一消融与归因使用。

    **不含全文**：全文由调用方单独处理（single 臂用），
    这样「变长」与「拆解」才是两件事。

    level="section"（默认）：只有 title + 各 markdown section。
        对应 §4.26 的 rrf_section 臂，43.28%。
    level="full"：再追加 code 块 / traceback / backticks / errors 行。
        对应 multiquery-bm25.py 的 rrf_sub 臂，42.20%，更差。
    """
    if level not in LEVELS:
        raise ValueError(f"未知 level: {level!r}，只接受 {LEVELS}")
    body = text or ""
    subs = []

    first = title_of(body)
    if first:
        subs.append(("title", first))

    for chunk in _sections(body):
        subs.append(("section", chunk[:SECTION_MAX]))

    if level == LEVEL_FULL:
        for m in FENCE_RE.finditer(body):
            code = m.group(1).strip()
            if code:
                subs.append(("code", code[:CODE_MAX]))

        tb = [m.group(3) for m in TRACE_RE.finditer(body) if m.group(3)]
        if tb:
            subs.append(("traceback", " ".join(dict.fromkeys(tb))))

        ticks = [t.strip() for t in TICK_RE.findall(body) if IDENT_RE.search(t)]
        if ticks:
            subs.append(("backticks", " ".join(dict.fromkeys(ticks))))

        errs = [ln.strip() for ln in body.splitlines() if ERR_RE.search(ln)]
        if errs:
            subs.append(("errors", " ".join(dict.fromkeys(errs))[:ERR_MAX]))

    # **不去重**。§4.26 的 rrf_section 臂（multiquery-mechanism.py）就没去重，
    # 只有 tune 脚本去重。两边差 13/294 题，差的就是「完全相同的段被合并」。
    #
    # 为什么去重会改变结果：两条完全相同的子查询产生两份逐位相同的列表，
    # RRF 把它们各加一遍，等价于给这条查询权重 2。去重等于改了权重，
    # 而 §4.25 已证加权是负向的（2x / 3x 都更差）。
    #
    # 空查询不在这里剔除：fuse 内部按 `if lst:` 过滤，空 token 的查询
    # 本来就会产生空列表。
    return [(kind, q) for kind, q in subs if q.strip()]


def rank_by_bm25(meta, bm, tokenize, qtext, top: int = LIST_TOP):
    """单条查询对一个已建好的 BM25 索引打分，返回前 top 个 key。

    tie-break 与 pool.py 的全仓函数序**必须一致**：(路径, 符号名) 字典序。
    不一致会让「单查询臂」与现行生产读数对不上，集成就没法验证。
    """
    terms = tokenize(qtext)
    if not terms or bm is None or not meta:
        return []
    sc = bm.score_query(terms)
    order = heapq.nsmallest(
        min(top, len(meta)),
        range(len(meta)),
        key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]),
    )
    return [(meta[i]["path"], meta[i]["qname"]) for i in order]


def rrf_merge(rank_lists, k: int = RRF_K, top: int = LIST_TOP):
    """Reciprocal Rank Fusion。权重全 1（§4.25 已证加权更差）。"""
    acc = defaultdict(float)
    for lst in rank_lists:
        for pos, key in enumerate(lst, 1):
            acc[key] += 1.0 / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def fuse(subs, meta, bm, tokenize, top: int = LIST_TOP):
    """把子查询各自检索的结果融合成一个有序 key 列表。"""
    lists = []
    for _kind, qtext in subs:
        lst = rank_by_bm25(meta, bm, tokenize, qtext, top=top)
        if lst:
            lists.append(lst)
    if not lists:
        return []
    return rrf_merge(lists, top=top)
