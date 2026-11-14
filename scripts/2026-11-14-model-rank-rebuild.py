# -*- coding: utf-8 -*-
"""精确重建模型流程的任意-K 排序（int2 离线，零成本）。

single_round 第 10 步：ranked = st.rank(list(eng.cands))[:output.top_k]
排序键预注册：(-support, +counter, -unresolved_linked, +s0_rank, +path, +qname)

details.jsonl 的 interim.func_states / constraints 存了重建所需的全部状态：
  func_states[i] = {path, qname, s0_rank, status, read, judged, linked, weak_linked, claims}
  constraints    = [{cid, ...}]

用 K=10 的重建结果与真实 rows.pred 逐位对照；一致才允许外推到 K>10。
不调模型、不重跑、不读 patch/test_patch/FAIL_TO_PASS。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation import gold as G

BASE = ROOT / "runs/locator/20261114T1530-p1-int2"
ROWS = BASE / "rows.jsonl"
DETAILS = BASE / "details.jsonl"
OUT = BASE / "budget-scan"
OUT.mkdir(parents=True, exist_ok=True)

KS = [1, 3, 5, 6, 8, 10, 15, 20, 30, 40, 60, 100, 200, 400]
NL = chr(10)
V_RESPONSIBLE = "responsible"
V_NOT_RESPONSIBLE = "not_responsible"


def load_jsonl(path):
    out = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if d.get("iid"):
                out[d["iid"]] = d
    return out


def rebuild(im, plan_ok=True):
    """从 interim 重建完整排序。返回 (有序键列表, 诊断)。

    plan_ok=False 时走 single_round.py:176-182 的 bm25_order 兜底分支：
    pred = plan_c.ordered[:top_k]，即 candidate_keys 序，不经过 st.rank，
    也不含 pool_floor。此类题 func_states 仍被写出，但不是排序依据。
    """
    if plan_ok is False:
        cand = [tuple(k) for k in (im.get("candidate_keys") or [])]
        return cand, {"branch": "bm25_order", "n_func_states": len(im.get("func_states") or []),
                      "n_constraints": 0, "n_unresolved": 0, "n_responsible_funcs": 0}
    cons = im.get("constraints") or []
    corder = [c.get("cid") for c in cons]
    fstates = im.get("func_states") or []

    # cov(cid): 是否存在任一函数的 claims 里 verdict=responsible 且 cid 匹配
    covered = set()
    for fs in fstates:
        for cl in (fs.get("claims") or []):
            if cl.get("verdict") == V_RESPONSIBLE:
                covered.add(cl.get("cid"))
    unresolved = set(c for c in corder if c not in covered)

    keys = []
    for fs in fstates:
        path = fs.get("path")
        qname = fs.get("qname")
        s0 = fs.get("s0_rank") if fs.get("s0_rank") is not None else 10 ** 9
        claims = fs.get("claims") or []
        support = sum(1 for cl in claims if cl.get("verdict") == V_RESPONSIBLE)
        counter = sum(1 for cl in claims if cl.get("verdict") == V_NOT_RESPONSIBLE)
        linked = set(fs.get("linked") or [])
        weak = set(fs.get("weak_linked") or [])
        unresolved_linked = len(linked & unresolved) + len(weak & unresolved)
        rk = (-support, counter, -unresolved_linked, int(s0), path or "", qname or "")
        keys.append(((path, qname), rk))
    keys.sort(key=lambda x: x[1])
    return [k for k, _ in keys], {
        "branch": "st.rank",
        "n_func_states": len(fstates), "n_constraints": len(corder),
        "n_unresolved": len(unresolved), "n_responsible_funcs": sum(
            1 for fs in fstates
            if any(cl.get("verdict") == V_RESPONSIBLE for cl in (fs.get("claims") or []))),
    }


def rate(n, d):
    return round(n / d, 6) if d else None


def main():
    rows = load_jsonl(ROWS)
    details = load_jsonl(DETAILS)
    gold_map = G.load_gold(iids=list(rows.keys()))
    common = sorted(i for i in rows if i in details and i in gold_map)
    gold_total = sum(len(gold_map[i].targets) for i in common)
    n_evaluable = sum(1 for i in common if gold_map[i].targets)

    exact = 0
    mismatch = []
    micro = {k: 0 for k in KS}
    hit_tasks = {k: 0 for k in KS}
    diag = Counter()
    per_task = []

    for iid in common:
        gt = gold_map[iid]
        tset = set(tuple(t) for t in gt.targets)
        im = details[iid].get("interim") or {}
        true_pred = [tuple(p) for p in (rows[iid].get("pred") or [])]
        plan_ok = (rows[iid].get("report") or {}).get("plan_ok")
        rebuilt, d = rebuild(im, plan_ok=plan_ok)
        diag["branch_" + str(d.pop("branch"))] += 1
        for k, v in d.items():
            diag[k] += v

        # 逐位验证 K=10
        if rebuilt[:10] == true_pred[:10]:
            exact += 1
        else:
            mismatch.append({
                "iid": iid, "rebuilt_head": [list(x) for x in rebuilt[:10]],
                "true_head": [list(x) for x in true_pred[:10]],
            })

        for k in KS:
            h = len(tset & set(rebuilt[:k]))
            micro[k] += h
            if len(tset) > 0 and h > 0:
                hit_tasks[k] += 1
        per_task.append({
            "iid": iid, "m": len(tset),
            "n_rebuilt": len(rebuilt),
            "exact_k10": rebuilt[:10] == true_pred[:10],
            "rebuilt_k6_hits": len(tset & set(rebuilt[:6])),
            "rebuilt_k10_hits": len(tset & set(rebuilt[:10])),
            "rebuilt_k20_hits": len(tset & set(rebuilt[:20])),
            "rebuilt_k100_hits": len(tset & set(rebuilt[:100])),
            "true_k10_hits": len(tset & set(true_pred[:10])),
        })

    curve = []
    for k in KS:
        curve.append({
            "K": k,
            "model_rebuilt_micro_recall": rate(micro[k], gold_total),
            "hits": micro[k],
            "hit_rate_294": rate(hit_tasks[k], n_evaluable),
        })

    result = {
        "meta": {
            "source": "int2 offline exact rebuild of st.rank (no model, no rerun)",
            "rank_key": "(-support, +counter, -unresolved_linked, +s0_rank, +path, +qname)",
            "n_aligned_tasks": len(common),
            "gold_total": gold_total, "n_evaluable": n_evaluable,
            "micro_denominator": gold_total, "hit_denominator": n_evaluable,
            "KS": KS,
            "k10_exact_match_tasks": exact,
            "k10_exact_match_rate": rate(exact, len(common)),
            "n_mismatch": len(mismatch),
            "verdict": ("PASS 逐位一致，允许外推 K>10（plan_ok=False 走 bm25_order 兜底，其余走 st.rank）"
                        if exact == len(common)
                        else "FAIL 逐位不一致，禁止外推"),
            "diag_totals": dict(diag),
        },
        "k_curve": curve,
        "mismatch_samples": mismatch[:10],
    }
    (OUT / "model-rank-rebuild.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "rebuild-per-task.jsonl").write_text(
        NL.join(json.dumps(x, ensure_ascii=False) for x in per_task) + NL,
        encoding="utf-8")

    print("逐位验证 K=10：%d/%d 完全一致，判定=%s" % (
        exact, len(common), result["meta"]["verdict"]))
    print("诊断合计：%s" % dict(diag))
    print("")
    print("模型流程精确重建 · 任意 K 的 Micro Recall（分母 %d）：" % gold_total)
    for r in curve:
        print("  K=%3d  Micro Recall=%.4f  命中=%3d  Hit@K=%.4f" % (
            r["K"], r["model_rebuilt_micro_recall"], r["hits"], r["hit_rate_294"]))
    if mismatch:
        print("")
        print("不一致样例（前 3）：")
        for m in mismatch[:3]:
            print("  %s  rebuilt=%s  true=%s" % (
                m["iid"], m["rebuilt_head"][:3], m["true_head"][:3]))
    print("")
    print("写出：model-rank-rebuild.json / rebuild-per-task.jsonl")


if __name__ == "__main__":
    main()
