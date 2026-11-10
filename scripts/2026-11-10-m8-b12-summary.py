"""S2a_3 三臂结果汇总：从 tasks.jsonl 算 G-B2-1 ... G-B2-6。

协议 4.14.8 的判据顺序写死，本脚本按同一顺序输出。

用法：python scripts/2026-11-10-m8-b12-summary.py --run <dir>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

import importlib.util
spec = importlib.util.spec_from_file_location(
    "b12", ROOT / "scripts/2026-11-10-m8-b12-driver.py")
b12 = importlib.util.module_from_spec(spec)
sys.modules["b12"] = b12
spec.loader.exec_module(b12)


def load(d):
    p = Path(d) / "tasks.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    rows = load(a.run)
    arms = sorted({r["arm"] for r in rows})
    print("run:", a.run)
    print("rows:", len(rows), " arms:", arms)
    ok = [r for r in rows if r.get("status") == "ok"]
    by_arm_n = {x: sum(1 for r in ok if r["arm"] == x) for x in arms}
    print("ok:", len(ok), " by arm:", by_arm_n)
    print()
    summ = {"run": str(a.run), "n_rows": len(rows), "n_ok": len(ok),
            "n_ok_by_arm": by_arm_n}

    print("== 各臂绝对读数 ==")
    per_arm = {}
    for arm in arms:
        rs = [r for r in ok if r["arm"] == arm]
        tot = sum(r["n_pool_gold"] for r in rs)
        hit = sum(r["n_hit"] for r in rs)
        nz = [r for r in rs if r["n_pool_gold"] > 0]
        per_arm[arm] = {"n": len(rs), "n_with_pool_gold": len(nz),
                        "pool_gold": tot, "hit": hit,
                        "rate": round(hit / max(1, tot), 4)}
        print("  %-3s n=%3d you-pertai=%3d chi-nei-gold=%4d hit=%3d %.1f%%"
              % (arm, len(rs), len(nz), tot, hit, 100 * hit / max(1, tot)))
    summ["per_arm"] = per_arm
    print()

    print("== G-B2-5 divergence (check first) ==")
    if "B1" in arms and "B2" in arms:
        dv = b12.divergence(rows, "B1", "B2")
        summ["G_B2_5_divergence"] = dv
        print("  compared %d, divergent %d (%.1f%%)"
              % (dv["n_compared"], dv["n_divergent"], 100 * dv["divergence_rate"]))
        print("  threshold >= 30 -> %s"
              % ("PASS" if dv["n_divergent"] >= 30 else "FAIL(no-information)"))
    else:
        print("  (missing B1 or B2)")
    print()

    print("== G-B2-3 span / G-B2-4 fallback ==")
    b2 = [r for r in ok if r["arm"] == "B2"]
    if b2:
        n_pick = sum(len(r.get("picks") or []) for r in b2)
        n_span = sum(r.get("span_pass") or 0 for r in b2)
        n_fb = sum(1 for r in b2 if r.get("fallback"))
        span_rate = n_span / max(1, n_pick)
        fb_rate = n_fb / max(1, len(b2))
        summ["G_B2_3_span"] = {"picks": n_pick, "span_pass": n_span,
                               "rate": round(span_rate, 4)}
        summ["G_B2_4_fallback"] = {"n_tasks": len(b2), "n_fallback": n_fb,
                                   "rate": round(fb_rate, 4)}
        print("  span %d/%d = %.1f%%  PASS>=80%% -> %s"
              % (n_span, n_pick, 100 * span_rate,
                 "PASS" if span_rate >= 0.80 else "FAIL"))
        print("  fallback %d/%d = %.1f%%  PASS<=20%% -> %s"
              % (n_fb, len(b2), 100 * fb_rate,
                 "PASS" if fb_rate <= 0.20 else "FAIL"))
        why = defaultdict(int)
        for r in b2:
            for pk in (r.get("picks") or []):
                why[str(pk.get("span_why"))] += 1
        summ["G_B2_3_reasons"] = dict(why)
        print("  reasons:", dict(sorted(why.items(), key=lambda x: -x[1])[:6]))
    print()

    if "B2" in arms and "B1" in arms:
        print("== G-B2-1  B2 - B1 ==")
        c1 = b12.paired_compare(rows, "B1", "B2")
        summ["G_B2_1"] = c1
        print(json.dumps(c1, ensure_ascii=False, indent=1))
        print()
    if "B2" in arms and "B0" in arms:
        print("== G-B2-2  B2 - B0 ==")
        c2 = b12.paired_compare(rows, "B0", "B2")
        summ["G_B2_2"] = c2
        print(json.dumps(c2, ensure_ascii=False, indent=1))
        print()
    if "B1" in arms and "B0" in arms:
        print("== ref  B1 - B0 ==")
        c3 = b12.paired_compare(rows, "B0", "B1")
        summ["ref_B1_B0"] = c3
        print(json.dumps(c3, ensure_ascii=False, indent=1))
        print()
    tx = b12.paired_taxonomy(rows, "B2")
    summ["taxonomy"] = tx
    print("B2 wins:", tx["B2_wins"][:10])
    print("B1 wins:", tx["B1_wins"][:10])

    out = Path(a.run) / "summary.json"
    out.write_text(json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("->", out)


if __name__ == "__main__":
    main()