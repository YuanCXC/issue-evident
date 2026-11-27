"""129 汇总：从已落盘的 rows.jsonl 计算起点筛选、两臂证据覆盖与诊断。零模型调用。

用法：
  python scripts/2026-11-27-s3-value-flow-summary.py --dir runs/s3-function-locator/129-value-flow-binding/<ts>-evidence
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()
    d = Path(args.dir)
    if not d.is_absolute():
        d = ROOT / d
    rows = [json.loads(l) for l in (d / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    ok = [r for r in rows if r["bindable"]]

    def keys(r, name):
        return {tuple(x) for x in r.get(name) or []}

    out = {
        "experiment": "129-value-flow-binding",
        "tasks": len(rows),
        "gold": sum(r["n_gold"] for r in rows),
        "screen": {
            "bindable": len(ok),
            "no_unique_anchor": sum(1 for r in rows if r["n_unique_anchor"] == 0),
            "no_single_point": sum(1 for r in rows
                                   if r["n_unique_anchor"] and not r["bindable"]),
            "start_median": sorted(len(r.get("starts") or []) for r in rows)[len(rows) // 2],
            "start_total": sum(len(r.get("starts") or []) for r in rows),
            "kind_counts": {},
        },
        "cell": {},
        "diag": {},
    }
    kc = Counter()
    for r in rows:
        for s in r.get("starts") or []:
            kc[s["kind"]] += 1
    out["screen"]["kind_counts"] = dict(kc)

    ok_gold = sum(r.get("gold_in_window") or 0 for r in ok)
    out["bindable_window_gold"] = ok_gold
    wg_path = d / "window_gold.json"
    if wg_path.exists():
        wg = json.loads(wg_path.read_text(encoding="utf-8"))
        out["window_gold_all"] = sum(v["window_gold"] for v in wg.values())
        out["window_gold_nonbindable"] = sum(
            v["window_gold"] for i, v in wg.items()
            if i in {r["iid"] for r in rows if not r["bindable"]})
    else:
        out["window_gold_all"] = sum(r.get("gold_in_window") or 0 for r in rows)
    for arm in ("A", "B"):
        out["cell"][arm] = {
            "n_func": sum(r["arms"][arm]["n_func"] for r in ok),
            "n_lines": sum(r["arms"][arm]["n_lines"] for r in ok),
            "func_median": sorted(r["arms"][arm]["n_func"] for r in ok)[len(ok) // 2]
            if ok else 0,
            "miss127_covered": sum(len(r[f"{arm}_miss127_covered"]) for r in ok),
            "miss127_verified": sum(len(r[f"{arm}_miss127_verified"]) for r in ok),
            "missbm25_covered": sum(len(r[f"{arm}_missbm25_covered"]) for r in ok),
            "missbm25_verified": sum(len(r[f"{arm}_missbm25_verified"]) for r in ok),
            "tasks_any_miss127": sum(1 for r in ok if r[f"{arm}_miss127_covered"]),
        }
    out["cell"]["B"]["n_verified_func"] = sum(r["arms"]["B"]["n_verified"] for r in ok)
    out["cell"]["B"]["n_change_func"] = sum(r["arms"]["B"]["n_change"] for r in ok)
    out["cell"]["B"]["n_unknown"] = sum(len(r["arms"]["B"]["unknown"]) for r in ok)
    uc = Counter()
    for r in ok:
        for u in r["arms"]["B"]["unknown"]:
            uc[u[1].split(":")[0]] += 1
    out["cell"]["B"]["unknown_kinds"] = dict(uc)

    a_only = b_only = both = neither = 0
    for r in ok:
        A = keys(r, "A_miss127_covered")
        Bc = keys(r, "B_miss127_covered")
        if A and Bc:
            both += 1
        elif Bc:
            b_only += 1
        elif A:
            a_only += 1
        else:
            neither += 1
    out["miss127_targets"] = {"A_only_task": a_only, "B_only_task": b_only,
                              "both_task": both, "neither_task": neither}
    a_t = {(r["iid"], tuple(k)) for r in ok for k in r["A_miss127_covered"]}
    b_t = {(r["iid"], tuple(k)) for r in ok for k in r["B_miss127_covered"]}
    bv_t = {(r["iid"], tuple(k)) for r in ok for k in r["B_miss127_verified"]}
    out["miss127_by_target"] = {
        "A": len(a_t), "B": len(b_t), "B_verified": len(bv_t),
        "both": len(a_t & b_t), "A_only": len(a_t - b_t), "B_only": len(b_t - a_t),
    }
    out["b_new_targets"] = [{"iid": i, "key": list(k)} for i, k in sorted(bv_t - a_t)]
    out["b_lost_targets"] = [{"iid": i, "key": list(k)} for i, k in sorted(a_t - bv_t)]

    # 诊断：漏选目标是否沿普通调用边可达（前向 6 跳、不设函数数上限）
    out["diag"] = {
        "miss127_total": sum(len(r.get("miss127") or []) for r in ok),
        "miss127_reachable_6hop": sum(r["diag"]["miss127_reachable"] for r in ok),
        "tasks_with_reachable_miss": sum(1 for r in ok
                                         if r["diag"]["miss127_reachable"]),
        "start_in_miss127_tasks": sum(1 for r in ok if r["diag"]["start_in_miss127"]),
        "start_in_hit127_tasks": sum(1 for r in ok if r["diag"]["start_in_hit127"]),
        "reach_n_median": sorted(r["diag"]["reach_n"] for r in ok)[len(ok) // 2]
        if ok else 0,
    }
    # 起点所在函数本身是漏选目标的题数（起点即答案）
    out["diag"]["start_is_miss127_target_tasks"] = sum(
        1 for r in ok for s in r.get("starts") or []
        if tuple(s["key"]) in keys(r, "miss127"))

    (d / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
