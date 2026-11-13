"""L1 BM25 逐位一致性测试。

判据：同一批文档、同一批查询，src.ir.BM25 与 coverage004.BM25 的
score_query 输出**逐位相等**（浮点用 == 而非近似：两边是同一算式、
同一运算顺序，应当完全一致；若不等说明我改动了运算顺序）。
"""
from __future__ import annotations

import pytest

from src.ir import BM25, tokenize_text
from collections import Counter

DOCS_TEXT = [
    "def parse_config(path): read the file and return dict",
    "class ConfigParser: handles ini and yaml formats",
    "def load_data_from_csv(file_path, delimiter): returns rows",
    "the quick brown fox jumps over the lazy dog",
    "parse parse parse repeated term weighting test",
    "",
]

QUERIES = [
    ["parse", "config"],
    ["csv", "load"],
    ["the"],
    ["nonexistentterm"],
    [],
    ["parse", "parse", "parse"],
    ["config", "parser", "ini"],
]


def _build(docs_text):
    docs, lengths = [], []
    for t in docs_text:
        toks = tokenize_text(t)
        docs.append(Counter(toks))
        lengths.append(len(toks))
    return docs, lengths


@pytest.mark.pure
@pytest.mark.parametrize("q", QUERIES)
def test_score_query_matches_legacy(q, legacy):
    cov = legacy.import_module("coverage004")
    docs, lengths = _build(DOCS_TEXT)
    mine = BM25(docs, lengths).score_query(q)
    theirs = cov.BM25(docs, lengths).score_query(q)
    assert mine == theirs, "BM25 分数不一致：q=%r\n mine=%r\n theirs=%r" % (q, mine, theirs)


@pytest.mark.pure
def test_idf_matches_legacy(legacy):
    cov = legacy.import_module("coverage004")
    docs, lengths = _build(DOCS_TEXT)
    assert BM25(docs, lengths).idf == cov.BM25(docs, lengths).idf


@pytest.mark.pure
def test_avgdl_matches_legacy(legacy):
    cov = legacy.import_module("coverage004")
    docs, lengths = _build(DOCS_TEXT)
    assert BM25(docs, lengths).avgdl == cov.BM25(docs, lengths).avgdl


@pytest.mark.pure
def test_empty_corpus_does_not_crash():
    bm = BM25([], [])
    assert bm.avgdl == 1.0
    assert bm.score_query(["x"]) == []


@pytest.mark.pure
def test_idf_always_positive():
    """idf 采用 log(1 + ...)，恒正。若改成经典形式会产生负分，
    那会让「出现在几乎所有文档里的词」倒扣分，与历史读数全部不符。"""
    docs, lengths = _build(["common term"] * 10 + ["rare unique"])
    bm = BM25(docs, lengths)
    assert all(v > 0 for v in bm.idf.values())


@pytest.mark.pure
def test_top_k_tiebreak_is_deterministic():
    docs, lengths = _build(["alpha", "alpha", "alpha"])
    bm = BM25(docs, lengths)
    a = bm.top_k(["alpha"], 2)
    b = bm.top_k(["alpha"], 2)
    assert a == b
    assert a == [0, 1], "同分时按下标升序"
