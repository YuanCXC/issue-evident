"""多查询拆解：把 issue 按自身结构切成几段，各自检索，再 RRF 融合。

## 来源与定位（必须与文档一致，不得含糊）

本模块实现的是**已发表方法的标准组件**，不是本法提出：

  · RRF 融合 —— Cormack 等 2009；
  · 查询改造 / 查询消减 —— IRBL 的既有主线（BLIZZARD 2018、IQLoc 2025、
    BRaIn 2025、Reformulate-Retrieve-Localize 2025、BoostNSift 2021）；
  · 把 bug report 拆成自包含单元 —— 已有实证研究（arXiv:2504.20911, 2025）；
  · 多查询 + RRF —— RAG-Fusion (arXiv:2402.03367, 2024)。

措辞纪律：只能说「采用并量化了多查询融合的效应」，
不得说「提出了多变体查询机制」。

## 两个切分档（读数不同，必须选对）

  level=section  title + 各 markdown section                K=10 43.28%
  level=full     上面两类 + code 块 + traceback + 反引号 + errors  K=10 42.20%

默认 section。理由：文档记录的 43.28% 是这一档，集成必须落在文档写的
那一档上，否则报告里的数与实际跑的东西对不上——这是第一版实现犯过的错：
代码写的是 full 档，注释里标的却是 section 的读数。

为什么 full 档更差：留一消融已量过——去掉 code 块 +0.00pp、
去掉 errors +0.54pp、去掉 traceback +0.54pp，即这三类子查询本身是噪声，
它们把 RRF 的票数摊薄了。

## 为什么只作用在函数层

候选窗口取的是函数序首次出现的文件，不读文件层排名。
故多查询必须作用在函数序上；单独重排文件层对候选窗口零影响
（已实测：seeds 前 6 覆盖 1 个文件，函数序前 6 覆盖 3 个文件）。
"""

from __future__ import annotations

import heapq
import re
from collections import Counter
from typing import List, Sequence, Tuple

from ..config.settings import RetrievalSettings
from ..ir.bm25 import BM25
from ..ir.fusion import rrf
from ..ir.text import tokenize_text

TICK = chr(96)
FENCE = TICK * 3

SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)
FENCE_RE = re.compile(FENCE + r"[a-zA-Z0-9_+-]*\n(.*?)" + FENCE, re.S)
TRACE_RE = re.compile(r'File "([^"]+)", line (\d+)(?:, in (\S+))?')
TICK_RE = re.compile(TICK + r"([^" + TICK + r"\n]{2,80})" + TICK)
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{2,}")
ERR_RE = re.compile(r"\b\w*(Error|Exception|Warning|Traceback)\b")

SECTION_MAX = 1200
CODE_MAX = 900
ERR_MAX = 900

LEVEL_SECTION = "section"
LEVEL_FULL = "full"
LEVELS = (LEVEL_SECTION, LEVEL_FULL)
DEFAULT_LEVEL = LEVEL_SECTION


def _sections(body: str) -> List[str]:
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
    for line in (body or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def split_queries(text: str, level: str = DEFAULT_LEVEL) -> List[Tuple[str, str]]:
    """切成 [(kind, qtext), ...]。kind 供留一消融与归因使用。

    **不含全文**：全文由调用方单独处理（single 臂用），
    这样「变长」与「拆解」才是两件事。

    **不去重**：去重等于改 RRF 权重（两条相同子查询各加一遍 = 权重 2），
    而已证加权是负向的。这是与 tune 脚本的已知差异，差 13/294 题。
    """
    if level not in LEVELS:
        raise ValueError("未知 level: %r，只接受 %s" % (level, LEVELS))
    body = text or ""
    subs: List[Tuple[str, str]] = []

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

    return [(kind, q) for kind, q in subs if q.strip()]


def rank_by_bm25(meta: Sequence, bm, qtext: str, top: int) -> List[tuple]:
    """单条查询对已建好的 BM25 索引打分，返回前 top 个 key。

    tie-break 与全仓函数序**必须一致**：(路径, 符号名) 字典序。
    不一致会让单查询臂与现行生产读数对不上，集成就没法验证。
    """
    terms = tokenize_text(qtext)
    if not terms or bm is None or not meta:
        return []
    sc = bm.score_query(terms)
    order = heapq.nsmallest(
        min(top, len(meta)),
        range(len(meta)),
        key=lambda i: (-sc[i], meta[i].path, meta[i].qname),
    )
    return [(meta[i].path, meta[i].qname) for i in order]


def rrf_lexi(rank_lists: Sequence[Sequence[tuple]], k: int = 60,
             top: int = 40) -> List[tuple]:
    """RRF 融合，**平局按 key 元组字典序**。

    为什么不能用 ir.fusion.rrf：那两个 RRF 的平局规则不同，且都已被历史读数
    锚定，谁都不能改：

      coverage004.rrf        平局走 Counter.most_common()，即插入序
                             -> 文件层四路融合用它（s0_paths 的历史读数）
      multiquery.rrf_merge   平局走 sorted(key=(-score, key))，即字典序
                             -> 多查询函数序用它（43.28% 的历史读数）

    两者在有平局时给出不同序。文件层用第一个、多查询用第二个，
    这是历史事实，不是我选的口径。混用会让多查询序与旧实现不同
    （已由逐位比对抓出：首个分歧出现在第 35 位）。
    """
    acc: dict = {}
    for lst in rank_lists:
        for pos, key in enumerate(lst, start=1):
            acc[key] = acc.get(key, 0.0) + 1.0 / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def fuse(subs: Sequence[Tuple[str, str]], meta: Sequence, bm,
         settings: RetrievalSettings = None, top: int = None) -> List[tuple]:
    """把子查询各自检索的结果融合成一个有序 key 列表。

    **必须用 rrf_lexi 而不是 ir.fusion.rrf**，理由见 rrf_lexi 的说明。
    """
    s = settings or RetrievalSettings()
    top = top or s.list_top
    lists = []
    for _kind, qtext in subs:
        lst = rank_by_bm25(meta, bm, qtext, top=top)
        if lst:
            lists.append(lst)
    if not lists:
        return []
    return rrf_lexi(lists, k=s.rrf_k, top=top)


def multi_order(single_order: Sequence[int], meta: Sequence, cnts: Sequence,
                text: str, keep_mask: Sequence[bool],
                settings: RetrievalSettings = None):
    """多查询模式下的函数序。返回 (order, info)。

    做法严格对齐实验臂，**包含它剔除测试文件这一点**：
      1. 只取非测试文件里的函数，在与单查询完全相同的 BM25 口径上打分；
      2. 每条子查询各取 LIST_TOP 名，RRF 融合；
      3. 融合头部 -> 未表态的非测试函数按单查询序补齐 -> 测试函数一律垫底。

    第 3 步的垫底是必要的：候选窗口取首现文件，若测试函数混在头部，
    窗口会被测试文件占满。
    """
    s = settings or RetrievalSettings()

    # **keep 必须按 single_order 的顺序，不能按语料序。**
    # 依据：尾部补齐用的是这个列表（未表态的非测试函数按单查询序补在后面）。
    # 早期版本写成 [i for i, ok in enumerate(keep_mask) if ok]，那是语料插入序，
    # 前 40 个融合结果仍然一致，从第 41 个开始全乱——已由逐位比对抓出。
    keep = [i for i in single_order if keep_mask[i]]
    sub_meta = [meta[i] for i in keep]
    if not sub_meta:
        return list(single_order), {"n_sub_queries": 0, "empty": True}

    sub_bm = BM25([cnts[i] for i in keep], [meta[i].n_tok for i in keep],
                  k1=s.bm25_k1, b=s.bm25_b)
    subs = split_queries(text, level=DEFAULT_LEVEL)
    fused = fuse(subs, sub_meta, sub_bm, settings=s, top=s.list_top)

    pos_in_keep = {(m.path, m.qname): j for j, m in enumerate(sub_meta)}
    seen = set()
    order: List[int] = []
    for key in fused:
        j = pos_in_keep.get(key)
        if j is None:
            continue
        i = keep[j]
        if i in seen:
            continue
        seen.add(i)
        order.append(i)
    n_fused = len(order)

    for i in keep:
        if i not in seen:
            seen.add(i)
            order.append(i)

    keep_set = set(keep)
    n_test = 0
    for i in single_order:
        if i not in keep_set:
            order.append(i)
            n_test += 1

    info = {"query_mode": "multi", "split_level": DEFAULT_LEVEL,
            "n_sub_queries": len(subs),
            "sub_kinds": dict(Counter(k for k, _ in subs)),
            "list_top": s.list_top, "rrf_k": s.rrf_k,
            "n_fused_head": n_fused, "n_functions": len(meta),
            "n_non_test": len(keep), "n_test_tail": n_test}
    return order, info