"""Zero-call paired significance and cost-per-recovery for the 059 three-arm comparison."""
from __future__ import annotations

import argparse
from itertools import combinations
import importlib.util
import json
import math
from pathlib import Path
import random

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_paired", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m


def sign_test(wins, losses):
    """Exact two-sided binomial test on discordant pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / (2 ** n)
    return min(1.0, 2 * p)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    parser.add_argument("--draws", type=int, default=20000)
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    manifest = d.load(out / "manifest.json")
    rows = m.rows(out / "rows.jsonl")
    recorded = d.load(out / "summary.json")
    result = {"tasks": len(rows), "groups": {}}
    for name, iids in manifest["groups"].items():
        subset = [r for r in rows if r["iid"] in iids]
        g = {"tasks": len(subset), "pairs": {}, "cost_per_recovery": {}}
        for x, y in combinations(b.ARMS, 2):
            diffs = [r["arms"][x]["metrics"]["5"]["files"] - r["arms"][y]["metrics"]["5"]["files"] for r in subset]
            wins = sum(v > 0 for v in diffs)
            losses = sum(v < 0 for v in diffs)
            g["pairs"][x + "_vs_" + y] = {
                "total_diff": sum(diffs), "wins": wins, "losses": losses, "ties": len(diffs) - wins - losses,
                "exact_sign_p": round(sign_test(wins, losses), 4),
                "discordant_tasks": [r["iid"] for r, v in zip(subset, diffs) if v]}
        totals = {arm: sum(r["arms"][arm]["metrics"]["5"]["files"] for r in subset) for arm in b.ARMS}
        tokens = {arm: recorded["groups"][name]["arms"][arm]["logical"]["known_tokens"] for arm in b.ARMS}
        calls = {arm: recorded["groups"][name]["arms"][arm]["logical"]["calls"] for arm in b.ARMS}
        g["cost_per_recovery"] = {
            arm: {"recovered_at5": totals[arm],
                  "tokens": tokens[arm], "calls": calls[arm],
                  "tokens_per_recovered": round(tokens[arm] / totals[arm], 1) if totals[arm] else None,
                  "calls_per_recovered": round(calls[arm] / totals[arm], 2) if totals[arm] else None}
            for arm in b.ARMS}
        # Bootstrap the merged-minus-independent total at5 difference.
        rng = random.Random(5911)
        diffs = [r["arms"]["merged"]["metrics"]["5"]["files"] - r["arms"]["independent"]["metrics"]["5"]["files"]
                 for r in subset]
        boots = sorted(sum(rng.choice(diffs) for _ in diffs) for _ in range(args.draws))
        g["merged_minus_independent_bootstrap"] = {
            "observed": sum(diffs), "ci95": [boots[int(0.025 * args.draws)], boots[int(0.975 * args.draws) - 1]],
            "all_zero_diffs": all(v == 0 for v in diffs)}
        result["groups"][name] = g
    result["api_calls"] = 0
    result["script_sha256"] = d.digest(Path(__file__))
    m.save(out / "paired-analysis.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()