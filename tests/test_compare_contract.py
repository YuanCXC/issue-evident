# -*- coding: utf-8 -*-
"""compare.py 评分契约的纯函数单测（合成数据，不读 runs/、不调模型）。"""
from __future__ import annotations
import json
import sys
from pathlib import Path
import pytest

import importlib.util
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_spec = importlib.util.spec_from_file_location(
    "compare", ROOT / "experiments" / "010-faithful-baseline" / "code" / "compare.py")
C = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(C)
from src.config.faithful import FAITHFUL
from src.evaluation import ranking as R
from src.faithful.attempts import request_failure_limit_reached


def test_dup_prediction_ap_ndcg_never_exceed_one_after_dedup():
    pred = [("a.py", "A"), ("a.py", "A")]
    t = [("a.py", "A")]
    assert R.average_precision_at_k(pred, t, 2) == pytest.approx(2.0)  # 未去重确实坏
    assert R.ndcg_at_k(pred, t, 2) > 1.0
    dedup = C.dedup(pred)
    assert R.average_precision_at_k(dedup, t, 2) <= 1.0
    assert R.ndcg_at_k(dedup, t, 2) <= 1.0


def test_project_covers_author_loc_formats():
    related = {"a.py": ["function: f1", "function: Cls.m",
                        "class: Cls.m2", "class: Cls", "m3",
                        "variable: v", "line: 12"]}
    pred, counts = C.project(related)
    assert ("a.py", "f1") in pred
    assert ("a.py", "Cls.m") in pred
    assert ("a.py", "Cls.m2") in pred
    assert ("a.py", "Cls.m3") in pred  # 当前类上下文内裸方法
    assert counts["variable_skipped"] == 1
    assert counts["line_skipped"] == 1
    assert counts["class_context"] == 1


def test_no_pretruncation_full_sequence_preserved():
    pred = [("a.py", "f%d" % i) for i in range(22)]
    dedup = C.dedup(pred)
    assert len(dedup) == 22  # 不截到 10
    rec = R.evaluate_ranked(dedup, [("a.py", "f15")], ks=FAITHFUL.ks)
    assert rec.per_k[20]["hit"] == 1  # @20 能看到第 16 位
    assert rec.per_k[10]["hit"] == 0


def test_file_metrics_uses_independent_file_rank():
    fm = C.file_metrics(["a.py", "b.py", "a.py"], ["a.py", "c.py"], ks=(1, 3, 5))
    assert fm["file_mrr"] == pytest.approx(1.0)
    assert fm["file_hit_at_k"]["1"] == 1


def test_g3_thresholds():
    assert C.G3_BASELINE + C.G3_DELTA == pytest.approx(0.3406)


def test_resume_preserves_attempt_history_but_counts_latest_success_once():
    failed = {"instance_id": "a", "ok": False}
    success = {"instance_id": "a", "ok": True}
    b_failed = {"instance_id": "b", "ok": False}
    assert C.index_attempts([failed, b_failed, failed, success]) == (
        {"a": success, "b": b_failed}, ["a"], [])
    assert C.index_attempts([failed, success, failed, success]) == (
        {"a": success}, ["a"], ["a"])


def test_g3_uses_exact_right_tail_of_same_task_pairs():
    baseline = {f"task-{i}": 0 for i in range(FAITHFUL.macro_denominator)}
    records = [
        {"iid": iid, "m": 1, "per_k": {"10": {"hit": int(i < 5)}}}
        for i, iid in enumerate(baseline)
    ]
    result = C.evaluate_g3(records, baseline, 0.35)
    assert result["paired_n"] == 294
    assert result["p_one_sided"] == 1 / 32
    assert result["status"] == "PASS"
    with pytest.raises(ValueError, match="配对"):
        C.evaluate_g3(records[:-1], baseline, 0.35)


@pytest.mark.parametrize(("attempted", "failed", "streak", "stopped"), [
    (1, 1, 1, True),
    (5, 1, 1, False),
    (29, 6, 2, True),
    (30, 5, 4, False),
    (30, 5, 5, True),
])
def test_request_failure_limit(attempted, failed, streak, stopped):
    assert request_failure_limit_reached(attempted, failed, streak) is stopped

