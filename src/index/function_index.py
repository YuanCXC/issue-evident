"""全仓函数级 BM25 排序。

## 语料构造（不可改）

每个函数单元的语料 = tokenize_text(qname) * qname_repeat + 函数体词元。
函数名重复 2 次是刻意的：一个函数叫 computeSeparabilityMatrix 时，
名字里的 separability 比正文里偶然出现一次更该被重视。

排序键 = (-score, path, qname)。**三级 tie-break 全部必须**：
只用分数排序时，同分函数在不同运行中的相对顺序取决于 dict 迭代序，
无法逐位复现历史读数。

## 与文件层的关系

本索引的输出 functions 是全仓函数序，它同时是两件事的来源：
  · W2 窗口  = 这个序里**首次出现**的前 N 个不同文件；
  · 读序(global) = 窗口内函数按 s0_rank 排序。
故改这里的排序会同时改动窗口与读序，两个效应会混在一起。
做消融时要注意这一点：W2 的定义就绑定在这个序上。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Sequence

from ..config.settings import RetrievalSettings
from ..ir.bm25 import BM25
from ..ir.text import slice_tokens, tokenize_text
from .file_index import is_test_path


@dataclass
class FunctionRecord:
    """一个函数的索引记录。字段与旧实现一致，便于逐位比对。"""

    path: str
    qname: str
    start: int
    end: int
    n_tok: int
    s0_rank: int = 0
    score: float = 0.0
    in_file_rank: int = 0

    def key(self) -> tuple:
        return (self.path, self.qname)

    def as_dict(self) -> dict:
        return {"path": self.path, "qname": self.qname,
                "start": self.start, "end": self.end,
                "n_tok": self.n_tok, "s0_rank": self.s0_rank,
                "score": self.score, "in_file_rank": self.in_file_rank}


class FunctionIndex:
    """全仓函数索引。构造一次，可反复查询。"""

    def __init__(self, units_by_path: Dict[str, List[dict]],
                 line_cache: Dict[str, list],
                 settings: RetrievalSettings = None):
        self.units_by_path = units_by_path
        self.line_cache = line_cache
        self.s = settings or RetrievalSettings()

    def build_corpus(self):
        """构造 (meta, counters)。空词元函数被跳过（无法被 BM25 检索到）。"""
        meta: List[FunctionRecord] = []
        cnts: List[Counter] = []
        for path, ul in self.units_by_path.items():
            rows = self.line_cache.get(path)
            if not rows:
                continue
            for u in ul:
                st, en = u.get("start_line"), u.get("end_line")
                if not st or not en:
                    continue
                body = slice_tokens(rows, st, en)
                qn = u.get("qualified_name") or u.get("symbol") or ""
                toks = tokenize_text(qn) * self.s.qname_repeat + body
                if not toks:
                    continue
                meta.append(FunctionRecord(path=path, qname=qn,
                                           start=st, end=en, n_tok=len(toks)))
                cnts.append(Counter(toks))
        return meta, cnts

    def build(self, q_terms: Sequence[str]) -> List[FunctionRecord]:
        """打分并排序，返回全仓函数序（已填 s0_rank / score / in_file_rank）。

        **返回值与内部状态的区分（这是本类最容易踩的坑）**：
          返回的 list     = 按 BM25 排好序的记录（调用方看这个）
          self.meta       = **语料顺序**的记录（插入序，不排序）
          self.counters   = 与 self.meta **同下标对齐**的词频
          self.order      = 排序名次 -> 语料下标的映射

        为什么必须保留语料顺序：多查询要在子集上重建 BM25，
        子集的 keep 掩码、counters、meta 三者必须同下标。
        早期版本只存排序后的列表，导致 cnts[i] 与 meta[i] 错位，
        多查询排序与旧实现完全不同（已由逐位比对抓出）。
        """
        meta, cnts = self.build_corpus()
        if not meta:
            self.meta, self.counters, self.order = [], [], []
            self.bm25 = None
            return []
        bm = BM25(cnts, [m.n_tok for m in meta],
                  k1=self.s.bm25_k1, b=self.s.bm25_b)
        sc = bm.score_query(q_terms)
        order = sorted(range(len(meta)),
                       key=lambda i: (-sc[i], meta[i].path, meta[i].qname))
        seen: Counter = Counter()
        for pos, i in enumerate(order, start=1):
            m = meta[i]
            m.s0_rank = pos
            m.score = sc[i]
            seen[m.path] += 1
            m.in_file_rank = seen[m.path]
        self.meta = meta
        self.counters = cnts
        self.order = order
        self.bm25 = bm
        self.q_terms = list(q_terms)
        return [meta[i] for i in order]

    def ranked(self) -> List[FunctionRecord]:
        """按当前排序返回记录（build 之后可用）。"""
        return [self.meta[i] for i in getattr(self, "order", [])]

    def multi_ranked(self, text: str, settings: RetrievalSettings = None):
        """多查询模式下的排序，返回 (ranked_records, info)。

        与 multiquery.multi_order 的关系：这里负责把语料顺序的 meta 与
        single_order 传对，避免调用方自己拼装时错位。
        """
        from .multiquery import multi_order
        s = settings or self.s
        order, info = multi_order(getattr(self, "order", []), self.meta,
                                  self.counters, text,
                                  [not is_test_path(m.path) for m in self.meta],
                                  settings=s)
        return [self.meta[i] for i in order], info

    def subset_index(self, keep_mask: Sequence[bool]):
        """在子集上重建 BM25，返回 (sub_meta, sub_bm25)。

        **必须重建**，不能拿全集索引去查子集：score_query 返回长度为全集 N
        的数组，而子集下标只有 0..len(keep)-1，直接复用会让第 j 个子集函数
        读到第 j 个全集函数的分数——完全错位。

        重建代价很小：tokenize 已在 build_corpus 做过并缓存在 counters 里，
        这里只做 postings 与 idf 的聚合计。
        """
        meta = getattr(self, "meta", None)
        cnts = getattr(self, "counters", None)
        if meta is None or cnts is None:
            raise RuntimeError("先调用 build() 再取子集索引")
        keep = [i for i, ok in enumerate(keep_mask) if ok]
        sub_meta = [meta[i] for i in keep]
        if not sub_meta:
            return [], None
        sub_bm = BM25([cnts[i] for i in keep], [meta[i].n_tok for i in keep],
                      k1=self.s.bm25_k1, b=self.s.bm25_b)
        return sub_meta, sub_bm