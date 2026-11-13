"""L1 RRF 逐位一致性测试。"""
from __future__ import annotations

import pytest

from src.ir import rrf, reciprocal_rank
from src.ir.fusion import rrf_weighted, merge_with_tail

LISTS = [
    (["a", "b", "c", "d"], ["b", "d", "a", "c"]),
    (["x", "y"], ["y", "x"]),
    (["a"], []),
    ([], []),
    (["a", "b", "c"], ["c", "b", "a"], ["b", "a", "c"]),
]


@pytest.mark.pure
@pytest.mark.parametrize("rankings", LISTS)
def test_rrf_matches_legacy(rankings, legacy):
    cov = legacy.import_module("coverage004")
    mine = rrf(rankings)
    theirs = cov.rrf(rankings)
    assert mine == theirs, "RRF 不一致：%r -> %r vs %r" % (rankings, mine, theirs)


@pytest.mark.pure
def test_rrf_k_sensitivity_matches_legacy(legacy):
    """k 是预注册值 60；这里验证在其它 k 上也与旧实现一致。"""
    cov = legacy.import_module("coverage004")
    rankings = LISTS[4]
    for k in (10, 20, 60, 100):
        assert rrf(rankings, k=k) == cov.rrf(rankings, k=k), k


@pytest.mark.pure
def test_reciprocal_rank_values():
    assert reciprocal_rank(1, 60) == pytest.approx(1 / 61)
    assert reciprocal_rank(60, 60) == pytest.approx(1 / 120)


@pytest.mark.pure
def test_rrf_preserves_all_items():
    rankings = LISTS[4]
    out = rrf(rankings)
    expected = set()
    for r in rankings:
        expected |= set(r)
    assert set(out) == expected


@pytest.mark.pure
def test_rrf_is_deterministic():
    assert rrf(LISTS[4]) == rrf(LISTS[4])


@pytest.mark.pure
def test_weighted_matches_unweighted_when_weights_all_one():
    rankings = LISTS[4]
    assert rrf_weighted(rankings, [1.0] * len(rankings)) == rrf(rankings)


@pytest.mark.pure
def test_merge_with_tail():
    assert merge_with_tail(["a", "b"], ["b", "c", "d"]) == ["a", "b", "c", "d"]
    assert merge_with_tail([], ["x"]) == ["x"]
    assert merge_with_tail(["a"], []) == ["a"]
