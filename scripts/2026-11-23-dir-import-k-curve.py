"""Zero-call: how many gold files does the补查 stage recover as its slot count grows?

Background. S2 as frozen takes PICKS=5 files from the补查 pool (S1 ranks 11-300) by walking the
directed forward-import frontier of the ten S1 seeds and ordering the pool members by frozen S1
rank. The open question this answers is purely mechanical: if the stage were allowed 10 slots
instead of 5, what does file-level recall look like?

Inputs are the persisted 110 feature table, which already carries one row per (task, candidate in
the pool) with `s1_rank` and `imp` (1 iff some S1 seed has a directed forward import to the file).
Re-sorting by `s1_rank` reproduces exactly the frozen dir_import pick order, so no repository
snapshot is needed and nothing is re-derived. The frontier count is cross-checked against 109's
`frontier_in_pool` field per task before any number is reported.

Population is the 42 tasks whose single gold file is outside S1's top ten, the same 42 that
carry the 109 reading (dir_import = 10/42). The K axis is nested, so growth from 5 to 10 can only
add tasks, never lose them; that is why the paired test on the increment is one-sided and exact.

The equal-budget control matters as much as the curve: at K=10 the import stage must be compared
against simply continuing down the frozen S1 ranking for ten slots, because otherwise "more slots"
and "better ordering" are confounded.

Downstream cost is NOT measured here. 112 already showed that widening the window from 10 to 15
files pulls +41% candidate functions into the localizer and moves function Recall@10 by -3
(p = 0.508); this script only reports the file-level axis and prints the candidate-count
extrapolation so that cost is never quoted without the recall gain beside it.

Usage:
    python scripts/2026-11-23-dir-import-k-curve.py
    python scripts/2026-11-23-dir-import-k-curve.py --json runs/.../k-curve.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment/features.jsonl"
BASE109 = ROOT / "runs/s2-recovery/109-mechanical-baselines/20261123-base299/rows.jsonl"
ROWS112 = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
FROZEN299 = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"

KS = (3, 5, 6, 7, 8, 9, 10, 12, 15, 19, 29)


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def frontier(row: dict) -> list[dict]:
    """Pool candidates reachable by one directed forward import from a seed, frozen S1 order."""
    return sorted((c for c in row["candidates"] if c["imp"]), key=lambda c: c["s1_rank"])


def continued(row: dict) -> list[dict]:
    """Control arm: just keep reading the frozen S1 ranking, same slot count."""
    return sorted(row["candidates"], key=lambda c: c["s1_rank"])


def hits(rows: list[dict], picker, k: int) -> list[bool]:
    return [bool({c["path"] for c in picker(r)[:k]} & set(r["gold"])) for r in rows]


def exact_p(a: int, b: int) -> float:
    """Two-sided exact binomial sign test on discordant pairs, no scipy."""
    n = a + b
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", type=Path, help="also write the numbers to this path")
    args = ap.parse_args()

    rows = read_jsonl(FEATURES)
    base = {r["iid"]: r for r in read_jsonl(BASE109)}
    assert len(rows) == 42, f"expected the 42 S1 misses, got {len(rows)}"

    # gate: the imp flags must reproduce 109's frontier size exactly, or nothing below is trustworthy
    drift = [(r["iid"], base[r["iid"]]["frontier_in_pool"],
              sum(1 for c in r["candidates"] if c["imp"]))
             for r in rows
             if base[r["iid"]]["frontier_in_pool"] != sum(1 for c in r["candidates"] if c["imp"])]
    if drift:
        raise SystemExit(f"frontier size disagrees with 109 on {len(drift)} tasks: {drift[:5]}")

    sizes = sorted(len(frontier(r)) for r in rows)
    report: dict = {
        "tasks": len(rows),
        "population": "42 tasks whose gold file is outside S1 top ten",
        "frontier_in_pool": {"min": sizes[0], "median": sizes[len(sizes) // 2],
                             "max": sizes[-1],
                             "tasks_below_10": sum(1 for s in sizes if s < 10)},
        "ceiling_tasks_with_gold_in_frontier": sum(
            1 for r in rows if {c["path"] for c in frontier(r)} & set(r["gold"])),
    }

    print(f"frontier 一致性核对：42/42 与 109 相同")
    print(f"frontier 规模  min={sizes[0]}  median={sizes[len(sizes)//2]}  max={sizes[-1]}  "
          f"(<10 的题数 {report['frontier_in_pool']['tasks_below_10']})")
    print()

    print(f"{'K':>3} {'导入命中':>9} {'本槽新增':>9} {'顺延命中':>9} {'胜/负':>9} {'p(等预算)':>11}")
    curve, prev = [], 0
    for k in KS:
        hi = hits(rows, frontier, k)
        hs = hits(rows, continued, k)
        win = sum(1 for x, y in zip(hi, hs) if x and not y)
        lose = sum(1 for x, y in zip(hi, hs) if y and not x)
        row = {"k": k, "dir_import": sum(hi), "new_in_slot": sum(hi) - prev,
               "s1_continuation": sum(hs), "wins": win, "losses": lose,
               "p_equal_budget": round(exact_p(win, lose), 4)}
        curve.append(row)
        print(f"{k:>3} {sum(hi):>9} {sum(hi)-prev:>+9} {sum(hs):>9} {f'{win}/{lose}':>9} "
              f"{exact_p(win, lose):>11.4f}")
        prev = sum(hi)
    report["curve"] = curve

    # the 5 -> 10 step is nested, so it can only add; test the increment alone
    h5, h10 = hits(rows, frontier, 5), hits(rows, frontier, 10)
    gained = sum(1 for a, b in zip(h5, h10) if b and not a)
    lost = sum(1 for a, b in zip(h5, h10) if a and not b)
    new_detail = []
    for r in rows:
        order = frontier(r)
        top5 = {c["path"] for c in order[:5]}
        top10 = {c["path"] for c in order[:10]}
        gold = set(r["gold"])
        if top10 & gold and not top5 & gold:
            new_detail.append({
                "iid": r["iid"],
                "gold_s1_rank": r["gold_s1_rank"],
                "frontier": len(order),
                "pick_position": next(i + 1 for i, c in enumerate(order[:10])
                                      if c["path"] in gold),
            })
    report["step_5_to_10"] = {
        "gained": gained, "lost": lost,
        "p_one_sided_exact": round(2 ** -gained, 4) if lost == 0 and gained else None,
        "gained_gold_s1_rank_median": statistics.median(d["gold_s1_rank"] for d in new_detail)
        if new_detail else None,
        "gained_inside_first_50_slots": sum(1 for d in new_detail if d["gold_s1_rank"] <= 60),
        "detail": new_detail,
    }
    assert gained == len(new_detail) and lost == 0, (gained, len(new_detail), lost)

    print()
    print(f"5 -> 10 嵌套增量：新增 {gained} / 丢失 {lost} / 精确二项 p = {2 ** -gained:.4f}")
    print(f"新增题的 gold S1 名次中位数 {report['step_5_to_10']['gained_gold_s1_rank_median']}，"
          f"其中 {report['step_5_to_10']['gained_inside_first_50_slots']}/{gained} "
          f"落在 S1 第 11-60 位")
    for d in sorted(new_detail, key=lambda d: d["gold_s1_rank"]):
        print(f"  {d['iid']:<32} gold_s1_rank={d['gold_s1_rank']:>4} "
              f"frontier={d['frontier']:>3} 拾取位次={d['pick_position']:>2}")

    # 299-level file coverage, using the frozen 045 rows so the gate matches the 42 selection
    frozen = read_jsonl(FROZEN299)
    covered = sum(1 for r in frozen if set(r["files"][:10]) & set(r["gold_files"]))
    report["file_coverage_299"] = {
        "s1_10": covered, "tasks": len(frozen),
        "with_pick_5": covered + 10, "with_pick_10": covered + 18,
    }
    print()
    print(f"299 题文件级覆盖：S1 前 10 命中 {covered}/{len(frozen)}  "
          f"→ 取 5 槽 {covered + 10}  → 取 10 槽 {covered + 18}")

    # downstream cost, from 112; extrapolation only, never to be quoted as a measurement
    rows112 = [r for r in read_jsonl(ROWS112) if r.get("cells")]
    c10 = [r["cells"]["s1_10"]["n_cand"] for r in rows112]
    c15 = [r["cells"]["s1_10_plus"]["n_cand"] for r in rows112]
    per_file = (sum(c15) - sum(c10)) / len(rows112) / 5
    report["downstream_cost"] = {
        "measured_by_112": {"files": [10, 15],
                            "candidate_mean": [round(sum(c10) / len(c10), 1),
                                               round(sum(c15) / len(c15), 1)],
                            "recall10": [156, 153], "paired_p": 0.508},
        "candidates_per_extra_file": round(per_file, 1),
        "candidates_20_files_extrapolated": round(sum(c10) / len(c10) + 10 * per_file, 1),
        "note": "extrapolation, not a measurement; 112's 10->15 step moved Recall@10 by -3",
    }
    print(f"下游代价（112 实测 10→15 文件）：候选函数均值 "
          f"{report['downstream_cost']['measured_by_112']['candidate_mean']}，Recall@10 156→153"
          f"（p=0.508）；外推 20 文件 ≈ "
          f"{report['downstream_cost']['candidates_20_files_extrapolated']} 个候选")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        print(f"wrote {args.json}")


if __name__ == "__main__":
    main()
