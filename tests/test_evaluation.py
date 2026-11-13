"""L9 评价层的纯函数测试。"""
from __future__ import annotations

import pytest

from src.evaluation.metrics import (recall_at_k, ndcg_at_k, file_mrr,
                                    multi_full_at_k)
from src.evaluation.report import mcnemar, exact_binom_two_sided, aggregate

PRED = [("a.py", "f1"), ("b.py", "g1"), ("c.py", "h1")]
TARGETS = [("a.py", "f1")]


@pytest.mark.pure
def test_recall_at_k():
    assert recall_at_k(PRED, TARGETS, 1) == 1.0
    assert recall_at_k(PRED, [("c.py", "h1")], 1) == 0.0
    assert recall_at_k(PRED, [("c.py", "h1")], 3) == 1.0


@pytest.mark.pure
def test_recall_empty_targets_is_zero_not_crash():
    """m=0 的题（只改配置的那 6 题）不参与函数级指标，返回 0 而非崩溃。"""
    assert recall_at_k(PRED, [], 10) == 0.0


@pytest.mark.pure
def test_recall_multi_target_partial():
    targets = [("a.py", "f1"), ("b.py", "g1"), ("z.py", "nope")]
    assert recall_at_k(PRED, targets, 2) == pytest.approx(2 / 3)


@pytest.mark.pure
def test_ndcg_perfect_at_rank1():
    assert ndcg_at_k(PRED, TARGETS, 1) == pytest.approx(1.0)


@pytest.mark.pure
def test_ndcg_zero_when_missed():
    assert ndcg_at_k(PRED, [("z.py", "x")], 3) == 0.0


@pytest.mark.pure
def test_ndcg_decays_with_rank():
    t = [("c.py", "h1")]
    a = ndcg_at_k(PRED, t, 1)
    b = ndcg_at_k(PRED, t, 3)
    assert a == 0.0 and b > 0.0


@pytest.mark.pure
def test_file_mrr():
    assert file_mrr(PRED, ["a.py"]) == 1.0
    assert file_mrr(PRED, ["c.py"]) == pytest.approx(1 / 3)
    assert file_mrr(PRED, ["z.py"]) == 0.0
    assert file_mrr(PRED, []) == 0.0


@pytest.mark.pure
def test_multi_full():
    two = [("a.py", "f1"), ("b.py", "g1")]
    assert multi_full_at_k(PRED, two, 1) == 0
    assert multi_full_at_k(PRED, two, 2) == 1
    assert multi_full_at_k(PRED, [], 5) == 0


@pytest.mark.pure
def test_exact_binom():
    assert exact_binom_two_sided(0, 0) is None
    assert exact_binom_two_sided(5, 5) == pytest.approx(2 / 32, abs=1e-6)
    assert exact_binom_two_sided(5, 10) == pytest.approx(1.0, abs=1e-6)


@pytest.mark.pure
def test_mcnemar_counts_discordant_only():
    a = [1, 1, 0, 0, 1]
    b = [0, 1, 1, 0, 1]
    r = mcnemar(a, b)
    assert r["a_only"] == 1
    assert r["b_only"] == 1
    assert r["both"] == 2
    assert r["neither"] == 1
    assert r["n_discordant"] == 2
    assert r["p_two_sided"] == pytest.approx(1.0, abs=1e-6)


@pytest.mark.pure
def test_mcnemar_rejects_length_mismatch():
    with pytest.raises(ValueError):
        mcnemar([1, 0], [1])


@pytest.mark.pure
def test_aggregate_uses_gold_total_as_denominator():
    per = {"t1": {"m": 2, "hits": {6: 1}},
           "t2": {"m": 0, "hits": {6: 0}},
           "t3": {"m": 1, "hits": {6: 1}}}
    agg = aggregate(per, ks=(6,))
    assert agg["gold_total"] == 3
    assert agg["ks"][6]["hits"] == 2
    assert agg["n_tasks"] == 3
