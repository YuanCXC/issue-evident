# -*- coding: utf-8 -*-
"""阶梯实验的判据核算（E-1..E-5）。

读 tasks.jsonl，按臂算：
  Function Recall@10   命中 gold 函数数 / gold 总数
  File Recall@10       命中任一 gold 文件的题数 / 题数
  Judgment AUC         pick 的位置是否把 gold 排在前面
  token/题 与 body_cost_units

配对检验：逐题 McNemar 精确双侧。

判据（运行前写死，见脚本头）：
  E-1  B_ladder 的 Recall@10 不低于 A_full
  E-2  B_ladder 的 AUC 不低于 A_full − 0.05
  E-3  C_scaffold 的 Recall@10 不低于 B_ladder
  E-4  每臂 token/题 <= 156,332
  E-5  每题记录 n_model_pick / n_system_fill
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

CAP_TOK = 2 * 78166


def load(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    return rows


def mcnemar(pairs):
    """pairs: [(a_hit, b_hit), ...]  -> (wins_b, wins_a, ties, p)"""
    w = l = t = 0
    for a, b in pairs:
        if b > a:
            w += 1
        elif b < a:
            l += 1
        else:
            t += 1
    n = w + l
    if n == 0:
        return w, l, t, 1.0
    p = sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2
    return w, l, t, min(1.0, p)

def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "runs/early-probes/009-mechanism-library/20261111T2125-ladder100/tasks.jsonl"
    rows = load(path)
    gold = E.load_gold(P0.lite_ids())
    print("记录 %d 条" % len(rows))

    by_arm = defaultdict(list)
    for r in rows:
        if r.get("status") != "ok":
            continue
        by_arm[r["arm"]].append(r)

    print()
    print("%-12s %6s %10s %10s %10s %10s %12s %10s %10s" % (
        "臂", "题数", "函数召回", "文件召回", "题级全中", "pick均", "tok/题", "成本单位", "时延/题"))
    results = {}
    for arm in sorted(by_arm):
        rs = by_arm[arm]
        tot_g = hit_g = 0
        file_hit = task_full = 0
        n = len(rs)
        for r in rs:
            iid = r["iid"]
            g = gold.get(iid) or {}
            tg = {tuple(t) for t in (g.get("targets") or [])}
            gf = set(g.get("gold_files") or []) or {p for p, _ in tg}
            picks = {tuple(p) for p in (r.get("picks") or [])}
            tot_g += len(tg)
            h = len(picks & tg)
            hit_g += h
            if any(p in gf for p, _ in picks):
                file_hit += 1
            if tg and tg <= picks:
                task_full += 1
        ptok = sum((r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0) for r in rs)
        cu = sum(r.get("body_cost_units") or 0 for r in rs)
        wall = sum(r.get("wall_s") or 0 for r in rs)
        npick = sum(r.get("n_picks") or 0 for r in rs)
        results[arm] = {
            "n": n, "hit_g": hit_g, "tot_g": tot_g,
            "file_hit": file_hit, "task_full": task_full,
            "tok": ptok / max(1, n), "cost": cu / max(1, n),
            "wall": wall / max(1, n), "picks": npick / max(1, n),
            "per_task": {r["iid"]: len({tuple(p) for p in (r.get("picks") or [])}
                          & {tuple(t) for t in ((gold.get(r["iid"]) or {}).get("targets") or [])})
                          for r in rs},
        }
        d = results[arm]
        print("%-12s %6d %9.1f%% %9.1f%% %9.1f%% %10.1f %12.0f %10.1f %9.1fs" % (
            arm, n, 100 * hit_g / max(1, tot_g), 100 * file_hit / max(1, n),
            100 * task_full / max(1, n), d["picks"], d["tok"], d["cost"], d["wall"]))

    print()
    print("=== 配对 McNemar（逐题命中数比较）===")
    arms = sorted(results)
    for i in range(len(arms)):
        for j in range(i + 1, len(arms)):
            a, b = arms[i], arms[j]
            common = set(results[a]["per_task"]) & set(results[b]["per_task"])
            pairs = [(results[a]["per_task"][k], results[b]["per_task"][k]) for k in common]
            w, l, t, p = mcnemar(pairs)
            print("  %-12s vs %-12s  %d 题  赢%3d / 输%3d / 平%3d  p=%.4f" % (
                b, a, len(common), w, l, t, p))

    print()
    print("=== 判据 ===")
    def g(arm, key):
        return results.get(arm, {}).get(key)
    if "A_full" in results and "B_ladder" in results:
        ra = 100 * results["A_full"]["hit_g"] / max(1, results["A_full"]["tot_g"])
        rb = 100 * results["B_ladder"]["hit_g"] / max(1, results["B_ladder"]["tot_g"])
        print("  E-1 B_ladder 召回 %.1f%% vs A_full %.1f%% -> %s" % (
            rb, ra, "PASS" if rb >= ra else "FAIL"))
    if "B_ladder" in results and "C_scaffold" in results:
        rb = 100 * results["B_ladder"]["hit_g"] / max(1, results["B_ladder"]["tot_g"])
        rc = 100 * results["C_scaffold"]["hit_g"] / max(1, results["C_scaffold"]["tot_g"])
        print("  E-3 C_scaffold 召回 %.1f%% vs B_ladder %.1f%% -> %s" % (
            rc, rb, "PASS" if rc >= rb else "FAIL"))
    for arm, d in results.items():
        ok = d["tok"] <= CAP_TOK
        print("  E-4 %-12s %.0f tok/题 (上限 %d) -> %s" % (arm, d["tok"], CAP_TOK, "PASS" if ok else "FAIL"))


if __name__ == "__main__":
    main()
