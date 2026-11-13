"""BM25 打分器。

## 与标准 BM25 的唯一差别：没有查询词权重

score_query 对词集去重后累加，重复词不额外加权。这与 coverage004.py 一致，
是本项目 001-007 全部读数的共同底座。

## idf 形式

采用 log(1 + (N - df + 0.5)/(df + 0.5))，恒正，避免高词频词产生负分。
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Sequence


class BM25:
    """倒排索引 + BM25 打分。

    构造开销 O(总词元数)；打分开销 O(查询词数 × 平均 posting 长度)。
    """

    def __init__(self, docs: Sequence[Dict[str, int]],
                 lengths: Sequence[int],
                 k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.N = len(docs)
        self.lengths = list(lengths)
        self.avgdl = (sum(self.lengths) / self.N) if self.N else 1.0

        postings: Dict[str, List[tuple]] = {}
        for i, c in enumerate(docs):
            for t, tf in c.items():
                postings.setdefault(t, []).append((i, tf))
        self.postings = postings
        self.idf = {t: math.log(1 + (self.N - len(v) + 0.5) / (len(v) + 0.5))
                    for t, v in postings.items()}

    def score_query(self, q_terms: Iterable[str]) -> List[float]:
        """对全部文档打分。返回长度为 N 的分数列表。"""
        scores = [0.0] * self.N
        k1, b, avgdl, L = self.k1, self.b, self.avgdl, self.lengths
        for t in set(q_terms):
            p = self.postings.get(t)
            if not p:
                continue
            idf = self.idf[t]
            for i, tf in p:
                scores[i] += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * L[i] / avgdl))
        return scores

    def top_k(self, q_terms: Iterable[str], k: int,
              tiebreak=None) -> List[int]:
        """返回按分数降序的前 k 个下标。

        tiebreak(i) 提供同分时的确定性次序；不给则按下标升序。
        排序口径必须稳定，否则同一输入两次运行会产生不同序，
        历史读数就无法逐位复现。
        """
        sc = self.score_query(q_terms)
        if tiebreak is None:
            order = sorted(range(len(sc)), key=lambda i: (-sc[i], i))
        else:
            order = sorted(range(len(sc)), key=lambda i: (-sc[i], tiebreak(i)))
        return order[:k]
