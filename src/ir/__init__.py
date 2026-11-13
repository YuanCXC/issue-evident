"""L1 基础检索原语：分词、BM25、RRF。

**纯函数，零 IO，零副作用，零项目内依赖。**

本层是重写后唯一要求「逐位复现历史读数」的算法层：
001-007 的全部排序都建立在 tokenize_text / BM25 / rrf 这三个实现上。
因此这里不是重新设计，而是把既有实现原样收编并加上测试。

来源：experiments/004-full-coverage-necessity/code/coverage004.py L57-115。
收编而非 import，是为了让 src 不依赖 experiments/（实验目录可被清理）。
"""

from .text import (tokenize_text, tokenize_lines, slice_tokens,
                   norm_ws, STOPWORDS)
from .bm25 import BM25
from .fusion import rrf, rrf_weighted, reciprocal_rank

__all__ = [
    "tokenize_text", "tokenize_lines", "slice_tokens", "norm_ws", "STOPWORDS",
    "BM25",
    "rrf", "rrf_weighted", "reciprocal_rank",
]
