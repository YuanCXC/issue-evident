"""L9 新评价体系的纯函数单测。

④A：第一版只交付评价代码与单元测试，不产生新的性能结论。
本文件所有数据都是合成数据，不读 runs/、不建池、不调模型。
"""
from __future__ import annotations

import math

import pytest

from src.evaluation import ranking as R
from src.evaluation import metrics as M
from src.evaluation import report as P


# 用户 2026-11-14 给的算例：真实需要改 3 个函数，输出前 5 名。
# 正确函数 A、B、C；C 未进前 5。
PRED = [("a.py", "A"), ("x.py", "X"), ("b.py", "B"),
        ("y.py", "Y"), ("z.py", "Z")]
TARGETS = [("a.py", "A"), ("b.py", "B"), ("c.py", "C")]


@pytest.mark.pure
def test_frozen_ks_superset_of_historical_baseline():
    """①A：并集，历史基线 {6,8,10,20} 一字不动；K=6 对应生产预算。"""
    assert R.HISTORICAL_KS == (6, 8, 10, 20)
    assert R.KS == (1, 3, 5, 6, 8, 10, 20)
    assert set(R.HISTORICAL_KS) <= set(R.KS)
    assert 6 in R.KS


# ---------------------------------------------------------------- 用户算例

@pytest.mark.pure
def test_user_example_hit_recall_precision_allhit():
    """Hit@5=1, Recall@5=66.67%, Precision@5=40%, All-hit@5=0。"""
    assert R.hit_at_k(PRED, TARGETS, 5) == 1
    assert R.recall_at_k(PRED, TARGETS, 5) == pytest.approx(2 / 3)
    assert R.precision_at_k(PRED, TARGETS, 5) == pytest.approx(0.4)
    assert R.all_hit_at_k(PRED, TARGETS, 5) == 0


@pytest.mark.pure
def test_all_hit_becomes_one_when_all_targets_present():
    full = PRED + [("c.py", "C")]
    assert R.all_hit_at_k(full, TARGETS, 6) == 1
    assert R.all_hit_at_k(full, TARGETS, 5) == 0


@pytest.mark.pure
def test_ap_at_k_uses_min_m_k_denominator():
    """AP@5 归一化分母 min(m,K)=3；m>K 时上界必须是 1。"""
    # A@1 命中(prec 1.0)，B@3 命中(prec 2/3)；acc = 5/3；/3 = 5/9
    assert R.average_precision_at_k(PRED, TARGETS, 5) == pytest.approx(5 / 9)
    one = [("a.py", "A")]
    assert R.average_precision_at_k(one, TARGETS, 1) == pytest.approx(1.0)
    assert R.average_precision_at_k(PRED, TARGETS, 1) == pytest.approx(1.0)


@pytest.mark.pure
def test_ndcg_at_k_user_example():
    dcg = 1.0 / math.log2(2) + 1.0 / math.log2(4)      # rank 1 与 rank 3
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, 4))
    assert R.ndcg_at_k(PRED, TARGETS, 5) == pytest.approx(dcg / idcg)
    assert R.ndcg_at_k(PRED, TARGETS, 1) == pytest.approx(1.0)


@pytest.mark.pure
def test_mrr_at_k_and_full():
    assert R.mrr_at_k(PRED, TARGETS, 5) == pytest.approx(1.0)
    assert R.mrr_full(PRED, TARGETS) == pytest.approx(1.0)
    # 第一个 gold 在第 3 名：MRR@2 = 0（截断窗口内没命中），全排名 = 1/3
    shifted = [("x.py", "X"), ("y.py", "Y"), ("a.py", "A")]
    assert R.mrr_at_k(shifted, TARGETS, 2) == 0.0
    assert R.mrr_full(shifted, TARGETS) == pytest.approx(1 / 3)
    assert R.mrr_at_k(shifted, TARGETS, 3) == pytest.approx(1 / 3)


@pytest.mark.pure
def test_first_gold_rank_uses_none_for_miss():
    assert R.first_gold_rank(PRED, TARGETS) == 1
    assert R.first_gold_rank([("x", "X")], TARGETS) is None
    assert R.first_gold_rank(PRED, []) is None


@pytest.mark.pure
def test_mbmr_is_equal_weight_mean_not_auc():
    """B=(1,3,5,6,8,10,20)：Recall@1=1/3，其余 6 档都是 2/3。"""
    expect = (1 / 3 + 6 * (2 / 3)) / 7
    assert R.multi_budget_mean_recall(PRED, TARGETS) == pytest.approx(13 / 21)
    assert expect == pytest.approx(13 / 21)
    assert "mbmr" in R.evaluate_ranked(PRED, TARGETS).full
    # 不允许出现名为 auc 的函数冒充
    assert not hasattr(R, "recall_budget_auc")


@pytest.mark.pure
def test_evaluate_ranked_user_example():
    e = R.evaluate_ranked(PRED, TARGETS, iid="demo")
    assert e.m == 3 and e.evaluable is True
    d = e.per_k[5]
    assert d["hit"] == 1
    assert d["hits"] == 2
    assert d["recall"] == pytest.approx(2 / 3)
    assert d["precision"] == pytest.approx(0.4)
    assert d["all_hit"] == 0
    assert e.full["first_gold_rank"] == 1
    assert e.full["mrr_full"] == pytest.approx(1.0)
    assert "mbmr" in e.full
    dd = e.as_dict()
    assert "5" in dd["per_k"] and dd["evaluable"] is True


# ---------------------------------------------------------------- 不可评价样本

@pytest.mark.pure
def test_non_evaluable_returns_none_everywhere():
    """②修改A：6 道 m=0 的题不可评价，不记成功也不记失败。"""
    for fn in (R.hit_at_k, R.precision_at_k, R.recall_at_k,
               R.all_hit_at_k, R.average_precision_at_k, R.ndcg_at_k,
               R.mrr_at_k):
        assert fn(PRED, [], 5) is None, fn.__name__
    # 这三个不带 k 参数（全排名 / 全序列 / 全预算档）
    for fn in (R.mrr_full, R.first_gold_rank, R.multi_budget_mean_recall):
        assert fn(PRED, []) is None, fn.__name__
    e = R.evaluate_ranked(PRED, [])
    assert e.evaluable is False and e.m == 0
    assert e.per_k == {} and e.full == {}


@pytest.mark.pure
def test_parallel_caliber_invariant_with_metrics():
    """两套口径 m>0 数值一致、m=0 不同。防止有人静默覆盖同名函数。"""
    assert R.recall_at_k(PRED, TARGETS, 5) == pytest.approx(
        M.recall_at_k(PRED, TARGETS, 5))
    assert R.ndcg_at_k(PRED, TARGETS, 5) == pytest.approx(
        M.ndcg_at_k(PRED, TARGETS, 5))
    assert R.all_hit_at_k(PRED, TARGETS, 5) == M.multi_full_at_k(
        PRED, TARGETS, 5)
    # m=0：新协议 None（不可评价），V-2 锚点 0.0（未命中记 0）
    assert R.recall_at_k(PRED, [], 5) is None
    assert M.recall_at_k(PRED, [], 5) == 0.0
    import src.evaluation as EV
    assert EV.ranking is R and EV.metrics is M
    # 顶层摊平的是 V-2 锚点函数（metrics），新协议的 ranking.* 刻意不摊平
    assert EV.recall_at_k is M.recall_at_k
    assert EV.recall_at_k is not R.recall_at_k
    assert "ranking" in EV.__all__ and "metrics" in EV.__all__


# ---------------------------------------------------------------- 三口径聚合

@pytest.mark.pure
def test_aggregate_three_denominators():
    """Micro 372 类 / Macro 294 类 / All-hit 294 类 / 文件级 300 类。

    合成：3 道有效题（m=1,1,2，合计 4 个 gold）+ 2 道不可评价题。
    """
    rows = [
        R.evaluate_ranked(PRED, [("a.py", "A")], ks=(1, 5)).as_dict(),
        R.evaluate_ranked(PRED, [("a.py", "A")], ks=(1, 5)).as_dict(),
        R.evaluate_ranked(PRED, [("a.py", "A"), ("b.py", "B")],
                          ks=(1, 5)).as_dict(),
        R.evaluate_ranked(PRED, [], ks=(1, 5)).as_dict(),
        R.evaluate_ranked(PRED, [], ks=(1, 5)).as_dict(),
    ]
    agg = P.aggregate_ranked(rows, ks=(1, 5))
    d = agg["denominators"]
    assert d == {"micro_recall": 4, "macro_and_map": 3,
                 "function_all_hit": 3, "file_level": 5}
    assert agg["n_tasks_total"] == 5
    assert agg["n_evaluable"] == 3
    assert agg["n_non_evaluable"] == 2
    k5 = agg["per_k"][5]
    assert k5["hits"] == 4                       # 1 + 1 + 2
    assert k5["micro_recall"] == pytest.approx(1.0)
    assert k5["macro_recall"] == pytest.approx((1 + 1 + 1) / 3)
    assert k5["all_hit_rate"] == pytest.approx((1 + 1 + 1) / 3)
    assert k5["all_hit_count"] == 3
    assert "map" in k5 and "mrr_at_k" in k5 and "ndcg" in k5
    tbl = P.format_main_table(agg, ks=(5,))
    assert "分母" in tbl and "Micro Recall=4" in tbl and "不可评价 2 题" in tbl
    assert "Acc" not in tbl                     # ③C：Acc 已删除


@pytest.mark.pure
def test_aggregate_accepts_rankeval_objects_and_dicts_mixed():
    rows = [R.evaluate_ranked(PRED, TARGETS, ks=(5,)),
            R.evaluate_ranked(PRED, [], ks=(5,)).as_dict()]
    agg = P.aggregate_ranked(rows, ks=(5,), gold_total=3)
    assert agg["denominators"]["micro_recall"] == 3
    assert agg["n_evaluable"] == 1 and agg["n_non_evaluable"] == 1
    assert agg["per_k"][5]["hits"] == 2
    assert agg["per_k"][5]["micro_recall"] == pytest.approx(2 / 3)
    assert agg["full"]["mbmr"] is not None
    assert agg["full"]["mfr_hit_rate"] == pytest.approx(1.0)


@pytest.mark.pure
def test_all_hit_denominator_is_not_300():
    """回归锁：函数级 All-hit 分母必须是有效题数，不是全部题数。"""
    rows = [R.evaluate_ranked(PRED, TARGETS, ks=(5,)).as_dict()
            for _ in range(2)]
    rows.append(R.evaluate_ranked(PRED, [], ks=(5,)).as_dict())
    agg = P.aggregate_ranked(rows, ks=(5,))
    assert agg["denominators"]["function_all_hit"] == 2
    assert agg["denominators"]["file_level"] == 3
    assert agg["per_k"][5]["all_hit_rate"] == 0.0
    assert agg["per_k"][5]["all_hit_count"] == 0


# ---------------------------------------------------------------- 机制指标

@pytest.mark.pure
def test_inspection_recall_equals_recall_but_is_separate_entry():
    assert R.inspection_recall_at_b(PRED, TARGETS, 5) == pytest.approx(2 / 3)
    assert R.inspection_recall_at_b(PRED, TARGETS, 5) == pytest.approx(
        R.recall_at_k(PRED, TARGETS, 5))


@pytest.mark.pure
def test_distinct_files_and_top_file_share():
    same = [("a.py", "f1"), ("a.py", "f2"), ("a.py", "f3"), ("b.py", "g1")]
    assert R.distinct_files_at_b(same, 4) == 2
    assert R.top_file_share_at_b(same, 4) == pytest.approx(0.75)
    assert R.top_file_share_at_b(same, 2) == pytest.approx(1.0)
    assert R.distinct_files_at_b(same, 0) == 0
    assert R.top_file_share_at_b(same, 0) == 0.0


@pytest.mark.pure
def test_test_slot_share_requires_injected_predicate():
    head = [("a.py", "f1"), ("tests/test_a.py", "t1"),
            ("b.py", "g1"), ("tests/test_b.py", "t2")]
    assert R.test_slot_share_at_b(head, 4) is None        # 不猜、不近似
    is_test = lambda p: p.startswith("tests/")
    assert R.test_slot_share_at_b(head, 4, is_test) == pytest.approx(0.5)
    assert R.test_slot_share_at_b(head, 2, is_test) == pytest.approx(0.5)
    assert R.test_slot_share_at_b(head, 0, is_test) is None


# ---------------------------------------------------------------- 跨阶段

@pytest.mark.pure
def test_stage_retention_global_and_conditional():
    r = R.stage_retention([372, 300, 280, 160, 120], 372)
    s = r["stages"]
    assert s[0]["global_coverage"] == pytest.approx(1.0)
    assert s[0]["conditional_retention"] is None      # 第一阶段无上一阶段
    assert s[1]["global_coverage"] == pytest.approx(300 / 372)
    assert s[1]["conditional_retention"] == pytest.approx(300 / 372)
    assert s[2]["conditional_retention"] == pytest.approx(280 / 300)
    assert s[3]["conditional_retention"] == pytest.approx(160 / 280)
    assert s[4]["conditional_retention"] == pytest.approx(120 / 160)
    assert all(x["status"] == "已测" for x in s)


@pytest.mark.pure
def test_stage_retention_none_is_not_faked():
    """后两阶段无真实模型结果：标待端到端验证，条件率不得用相减补出。"""
    r = P.stage_report([372, 300, 280, None, None], 372)
    s = r["stages"]
    assert s[3]["status"] == "待端到端验证"
    assert s[4]["status"] == "待端到端验证"
    assert s[3]["global_coverage"] is None
    assert s[3]["conditional_retention"] is None
    assert s[4]["conditional_retention"] is None
    r2 = R.stage_retention([372, 300, None, 160], 372,
                           labels=("A", "B", "C", "D"))
    assert r2["stages"][3]["conditional_retention"] is None


@pytest.mark.pure
def test_stage_retention_rejects_length_mismatch():
    with pytest.raises(ValueError):
        R.stage_retention([372, 300], 372)


@pytest.mark.pure
def test_checked_to_final_uses_set_ops_not_subtraction():
    """最终输出未必是已读集合的子集，用集合运算单独报。"""
    checked = [("a.py", "A"), ("x.py", "X")]
    final = [("a.py", "A"), ("b.py", "B")]      # B 越出 checked，X 被丢
    out = R.checked_to_final_retention(checked, final, TARGETS)
    assert out["n_checked_gold"] == 1
    assert out["n_checked_gold_retained"] == 1
    assert out["rate"] == pytest.approx(1.0)
    assert out["final_not_subset_of_checked"] is True
    out2 = R.checked_to_final_retention(checked, [("x.py", "X")], TARGETS)
    assert out2["rate"] == pytest.approx(0.0)
    assert R.checked_to_final_retention([("x.py", "X")], final,
                                        TARGETS)["rate"] is None


# ---------------------------------------------------------------- 效率口径

@pytest.mark.pure
def test_efficiency_stub_does_not_fabricate_numbers():
    s = P.efficiency_stub()
    assert "仅检索阶段" in s["scope"]
    for key in ("tokens", "cost", "latency", "calls"):
        assert s[key]["status"] == "待端到端验证"
        assert not any(isinstance(v, (int, float)) for v in s[key].values())
    assert "不冒充完整系统成本" in s["peak_rss"]["status"]
