"""文件级检索：四路打分 + RRF 融合。

## 四路及其动机

  R1 内容 BM25      文件全文分词后的 BM25。最直接的词面证据。
  R2 路径 BM25 x3   路径分词后词频乘 3。issue 里常直接点名文件
                    （如 "in astropy/io/ascii/rst.py"），路径命中是强信号。
  R3 符号命中数     issue 词集与文件内符号名（函数/类名）的交集计数。
                    捕捉"issue 提到了某个函数名但正文没重复它"的情况。
  R4 PRF            取 R1 前 5 个文件的 idf 高词扩展查询后再打一次。
                    缓解 issue 用词与代码用词不一致。

## 为什么是 RRF 而不是加权求和

已实测加权更差（2x / 3x 都变差）。RRF 只看名次不看分数，
四路的分数尺度差异（BM25 分数 vs 计数）天然不干扰。

## 测试文件判定

is_test_path 是**唯一实现**，全系统复用它。多查询、读序、候选构造
都必须调这里，不得各写一份——判定不同会让两条链路的读数不可比。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from ..config.settings import RetrievalSettings
from ..ir.bm25 import BM25
from ..ir.fusion import rrf
from ..ir.text import tokenize_text
from collections import Counter

ROUTE_CONTENT = "content"
ROUTE_PATH = "path"
ROUTE_SYMBOL = "symbol"
ROUTE_PRF = "prf"
ROUTES = (ROUTE_CONTENT, ROUTE_PATH, ROUTE_SYMBOL, ROUTE_PRF)


def is_test_path(path: str) -> bool:
    """测试文件判定。**全系统唯一实现**，必须与历史实验逐字一致。

    规则（路径级，不看函数名）：
      1. 任一路径段是 test / tests / testing；
      2. 文件名以 test_ 开头、以 _test.py 结尾、等于 test.py、或以 conftest 开头。

    为什么是路径级而不是名字级：函数名里含 test 的可能是被测对象本身
    （如 tester 类的方法），而测试文件里的函数几乎一定是测试代码。
    实测 gold 落在测试文件的数量为 0/372，故剔除不会丢真目标。
    """
    parts = (path or "").split("/")
    if any(x in ("test", "tests", "testing") for x in parts[:-1]):
        return True
    base = parts[-1]
    return (base.startswith("test_") or base.endswith("_test.py")
            or base == "test.py" or base.startswith("conftest"))


@dataclass
class FileRanking:
    """文件级检索结果。保留每路的原始名次，便于事后归因。"""

    paths: List[str] = field(default_factory=list)
    """融合后的文件序（即 W1 的来源）。"""

    s0_rank_of: Dict[str, int] = field(default_factory=dict)
    """路径 -> 名次（1-based）。"""

    routes: Dict[str, List[str]] = field(default_factory=dict)
    """每路的原始有序路径列表。可用于复核单路贡献。"""

    def top(self, k: int) -> List[str]:
        return self.paths[:k]


class FileIndex:
    """四路融合的文件索引。构造一次可反复查询。"""

    def __init__(self, paths: Sequence[str], line_cache: Dict[str, list],
                 counters: Sequence[Counter], lengths: Sequence[int],
                 imports: Dict[str, List[str]] = None,
                 units_by_path: Dict[str, List[dict]] = None,
                 settings: RetrievalSettings = None):
        self.paths = list(paths)
        self.line_cache = line_cache
        self.counters = list(counters)
        self.lengths = list(lengths)
        self.imports = imports or {}
        self.units_by_path = units_by_path or {}
        self.s = settings or RetrievalSettings()
        self._idx = {p: i for i, p in enumerate(self.paths)}

    def build(self, q_terms: Sequence[str]) -> FileRanking:
        """跑四路并融合。返回 FileRanking。"""
        qset = set(q_terms)
        s = self.s

        # ---------- R1 内容 BM25 ----------
        bm1 = BM25(self.counters, self.lengths, k1=s.bm25_k1, b=s.bm25_b)
        sc1 = bm1.score_query(q_terms)
        r1 = sorted(range(len(self.paths)), key=lambda i: (-sc1[i], i))

        # ---------- R2 路径 BM25（词频 x3）----------
        pc = [Counter(tokenize_text(p)) for p in self.paths]
        bm2 = BM25([Counter({t: 3 * c for t, c in x.items()}) for x in pc],
                   [max(1, 3 * sum(x.values())) for x in pc],
                   k1=s.bm25_k1, b=s.bm25_b)
        sc2 = bm2.score_query(q_terms)
        r2 = sorted(range(len(self.paths)), key=lambda i: (-sc2[i], i))

        # ---------- R3 符号命中 ----------
        sym = [0.0] * len(self.paths)
        for path, ul in self.units_by_path.items():
            i = self._idx.get(path)
            if i is None:
                continue
            for u in ul:
                toks = set(tokenize_text(u.get("qualified_name")
                                         or u.get("symbol") or ""))
                sym[i] += len(toks & qset)
        r3 = sorted(range(len(self.paths)), key=lambda i: (-sym[i], i))

        # ---------- R4 PRF ----------
        prf = list(q_terms)
        extra: Counter = Counter()
        for i in r1[:5]:
            for t, c in self.counters[i].items():
                if t in qset or t not in bm1.idf:
                    continue
                extra[t] += bm1.idf[t] * c
        prf.extend(t for t, _ in extra.most_common(10))
        sc4 = bm1.score_query(prf)
        r4 = sorted(range(len(self.paths)), key=lambda i: (-sc4[i], i))

        # ---------- 融合 ----------
        fused = rrf([r1, r2, r3, r4], k=s.rrf_k)
        paths = [self.paths[i] for i in fused]
        return FileRanking(
            paths=paths,
            s0_rank_of={p: i + 1 for i, p in enumerate(paths)},
            routes={
                ROUTE_CONTENT: [self.paths[i] for i in r1],
                ROUTE_PATH: [self.paths[i] for i in r2],
                ROUTE_SYMBOL: [self.paths[i] for i in r3],
                ROUTE_PRF: [self.paths[i] for i in r4],
            })
