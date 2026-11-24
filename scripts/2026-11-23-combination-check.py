"""114 zero-call: combine the file-level signals and cross the result with slot width.

Two independent axes exist for the补查 stage and had never been crossed:

  ranking  what order the pool is read in (S1 order / function order / import order / fusion)
  width    how many files the stage hands downstream (K)

Prior rounds each held one axis fixed: 109/110 compared rankings at K=5, 113 swept K for
import order alone. This script reports the full grid so the two axes are never again quoted
against each other at different K.

Signals come from 110's persisted feature table (one row per task-candidate, carrying
`s1_rank`, `func_rank`, `imp`), so no repository snapshot is needed. Frozen S1 is not rebuilt.

Arms
  s1       frozen S1 rank
  func     functie_rank (repository-wide function BM25), None sorted last
  imp      imp flag first, then frozen S1 rank  == 109's dir_import
  rrf(k)   reciprocal-rank fusion of func and imp, 1/(k + rank) per list
  rrf3(k)  same with s1 added as a third list

Reported
  1  single arms and fused arms at K = 5/7/10/12/15/20/25/30
  2  paired exact test, arm A vs arm B at each K
  3  additivity: each axis measured against its own K=5 baseline
  4  leave-one-repo-out: k chosen on the training repos, applied to the held-out repo
  5  oracle union ceiling of the three signals at K=5 and K=10

No model calls. Everything is derived from a JSONL already on disk.

Usage:
    python scripts/2026-11-23-combination-check.py
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment/features.jsonl"
OUT = ROOT / "runs/s2-recovery/114-combination-check/20261123-comb"
KS = (5, 7, 10, 12, 15, 20, 25, 30)
K_GRID = list(range(1, 301, 10)) + [60, 100, 120]
FIXED_K = 60  # the workspace convention, chosen before any number here


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def repo_of(iid: str) -> str:
    return iid.split("__")[0]


def order_s1(row: dict) -> list[str]:
    return [c["path"] for c in sorted(row["candidates"], key=lambda c: c["s1_rank"])]


def order_func(row: dict) -> list[str]:
    return [c["path"] for c in sorted(
        row["candidates"],
        key=lambda c: (c["func_rank"] if c["func_rank"] is not None else 10 ** 9,
                       c["s1_rank"]))]


def order_imp(row: dict) -> list[str]:
    return [c["path"] for c in sorted(row["candidates"],
                                      key=lambda c: (-c["imp"], c["s1_rank"]))]


def fusion(lists: tuple, k: int):
    """Reciprocal rank fusion; ties break by path so the result is deterministic."""
    def rank(row: dict) -> list[str]:
        score: dict[str, float] = defaultdict(float)
        for fn in lists:
            for i, path in enumerate(fn(row)):
                score[path] += 1.0 / (k + i + 1)
        return sorted(score, key=lambda p: (-score[p], p))
    return rank


def exact_p(a: int, b: int) -> float:
    n = a + b
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def hits(rows: list[dict], rank, k: int) -> list[bool]:
    return [bool(set(rank(r)[:k]) & set(r["gold"])) for r in rows]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", type=Path, default=OUT)
    args = ap.parse_args()
    args.outdir.mkdir(parents=True, exist_ok=True)

    rows = read_jsonl(FEATURES)
    assert len(rows) == 42, f"expected the 42 S1 misses, got {len(rows)}"

    arms = {
        "s1": order_s1,
        "func": order_func,
        "imp": order_imp,
        f"rrf_func_imp_k{FIXED_K}": fusion((order_func, order_imp), FIXED_K),
        f"rrf3_k{FIXED_K}": fusion((order_s1, order_func, order_imp), FIXED_K),
    }
    report: dict = {"tasks": len(rows), "fixed_k": FIXED_K, "ks": list(KS)}

    # 1. the grid
    grid = {name: {k: sum(hits(rows, rank, k)) for k in KS} for name, rank in arms.items()}
    report["grid"] = grid
    print(f"{'arm':<24}" + "".join(f"{k:>6}" for k in KS))
    for name, curve in grid.items():
        print(f"{name:<24}" + "".join(f"{curve[k]:>6}" for k in KS))
    print()

    # 2. paired comparisons against the import arm, the frozen baseline
    paired = {}
    for name in arms:
        if name == "imp":
            continue
        per_k = {}
        for k in KS:
            a = hits(rows, arms["imp"], k)
            b = hits(rows, arms[name], k)
            wins = sum(1 for x, y in zip(a, b) if y and not x)
            losses = sum(1 for x, y in zip(a, b) if x and not y)
            per_k[k] = {"imp": sum(a), name: sum(b), "wins": wins, "losses": losses,
                        "p": round(exact_p(wins, losses), 4)}
        paired[name] = per_k
    report["paired_vs_imp"] = paired
    print(f"{'arm':<24}{'K':>4}{'imp':>6}{'arm':>6}{'wins':>6}{'losses':>8}{'p':>9}")
    for name, per_k in paired.items():
        for k, d in per_k.items():
            print(f"{name:<24}{k:>4}{d['imp']:>6}{d[name]:>6}"
                  f"{d['wins']:>6}{d['losses']:>8}{d['p']:>9}")
    print()

    # 3. additivity: each axis against its own K=5 baseline
    additivity = {}
    for name in ("imp", f"rrf_func_imp_k{FIXED_K}"):
        base = grid[name][5]
        additivity[name] = {k: grid[name][k] - base for k in KS}
    report["additivity_vs_own_k5"] = additivity
    print(f"{'arm':<24}" + "".join(f"{k:>6}" for k in KS) + "   (delta vs own K=5)")
    for name, curve in additivity.items():
        print(f"{name:<24}" + "".join(f"{curve[k]:>+6}" for k in KS))
    print()

    # 4. leave-one-repo-out: k picked on training repos, measured on the held-out repo
    repos = sorted({repo_of(r["iid"]) for r in rows})
    loro = {}
    print(f"{'K':>4}{'imp':>6}{'loro':>7}   per-fold chosen k")
    for k in KS:
        predicted, chosen = {}, []
        for held in repos:
            train = [r for r in rows if repo_of(r["iid"]) != held]
            test = [r for r in rows if repo_of(r["iid"]) == held]
            best = max(K_GRID, key=lambda kk: (sum(hits(train, fusion(
                (order_func, order_imp), kk), k)), kk))
            chosen.append(best)
            for r in test:
                predicted[r["iid"]] = best
        arm_hits = {r["iid"]: bool(set(
            fusion((order_func, order_imp), predicted[r["iid"]])(r)[:k]) & set(r["gold"]))
            for r in rows}
        base_hits = {r["iid"]: bool(set(order_imp(r)[:k]) & set(r["gold"])) for r in rows}
        wins = sum(1 for i in arm_hits if arm_hits[i] and not base_hits[i])
        losses = sum(1 for i in arm_hits if base_hits[i] and not arm_hits[i])
        loro[k] = {"imp": sum(base_hits.values()), "loro": sum(arm_hits.values()),
                   "wins": wins, "losses": losses, "p": round(exact_p(wins, losses), 4),
                   "chosen_k": chosen}
        print(f"{k:>4}{sum(base_hits.values()):>6}{sum(arm_hits.values()):>7}   {chosen}")
    report["leave_one_repo_out"] = loro
    print()

    # 5. oracle unions
    ceiling = {}
    for k in (5, 10):
        n = sum(1 for r in rows
                if (set(order_func(r)[:k]) | set(order_imp(r)[:k]) | set(order_s1(r)[:k]))
                & set(r["gold"]))
        ceiling[str(k)] = n
        print(f"oracle union of the three signals at K={k}: {n}/42")
    report["oracle_union"] = ceiling

    (args.outdir / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {args.outdir / 'summary.json'}")


if __name__ == "__main__":
    main()
