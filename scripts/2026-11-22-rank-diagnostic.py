"""101 zero-call: does the returned order carry reproducible information?

Reuses the 108 frozen replies from 100. No API calls, no new inference; this only re-reads
stored outputs under a different scoring rule.

Why: 100's binary Hit@5 flipped 2/12 tasks on byte-identical prompts, so the main effect sat
inside the noise band. The question here is narrower - if the downstream reads files in the
order the model returned them and stops on the first hit, does rank carry signal that @5
throws away, and is that signal more stable across repeated prompts?

Frozen definitions (declared before reading the numbers):
  seen rank   position of the first gold target among the returned items, 1-based, counting
              only items kept by the original validator. Unselected -> unobserved, never 0.
  Hit@5       any gold among the first five kept items. Same rule as 100, reported unchanged.
  MRR@5       1/rank of the first gold when rank <= 5, else 0. Exploratory only: 100 never
              asked the model to order by confidence, so this measures return order only.
  change kinds
    position  both rounds hit, rank differs
    flip      hit in exactly one round
  Paired differences are computed per task, then reported per round.

Read-only against runs/s2-recovery/100-short-source/20261122-source42/.
"""
from __future__ import annotations

import json
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/101-rank-diagnostic/20261122-rank42"
ARMS = ("paths", "source")
PICKS = 5
BOOTSTRAP = 5000
SEED = 20261122


def load():
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    replies = {}
    for p in (RUN / "replies").iterdir():
        iid, stage, _ = p.name.split(".", 2)
        replies[(iid, stage)] = json.loads(p.read_text(encoding="utf-8"))
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    return entries, replies, manifest


def score(picks, gold):
    """Return (hit, rank, mrr) using the first gold among the kept picks."""
    for i, path in enumerate(picks, 1):
        if path in gold:
            return True, i, (1.0 / i if i <= PICKS else 0.0)
    return False, None, 0.0


def summarize(rows, key):
    vals = [r[key] for r in rows]
    return {"n": len(vals), "mean": round(statistics.mean(vals), 4),
            "median": round(statistics.median(vals), 4),
            "total": round(sum(vals), 4)}


def bootstrap_ci(diffs, seed=SEED, rounds=BOOTSTRAP):
    """Task-level bootstrap of the mean paired difference."""
    rng = random.Random(seed)
    n = len(diffs)
    means = []
    for _ in range(rounds):
        means.append(sum(diffs[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return [round(means[int(0.025 * rounds)], 4), round(means[int(0.975 * rounds)], 4)]


def main():
    entries, replies, manifest = load()
    OUT.mkdir(parents=True, exist_ok=True)
    iids = sorted(entries)
    repeat = list(manifest["repeat_iids"])

    # ---------- main block: per-task table for both arms ----------
    main_rows = []
    for iid in iids:
        gold = set(entries[iid]["gold_targets"])
        row = {"iid": iid, "gold": sorted(gold),
               "target_in_table": bool(gold & {c["path"] for c in entries[iid]["table"]})}
        for arm in ARMS:
            picks = (replies.get((iid, arm)) or {}).get("picks") or []
            hit, rank, mrr = score(picks, gold)
            row[arm] = {"hit": hit, "rank": rank, "mrr": round(mrr, 4),
                        "n": len(picks), "picks": picks}
        main_rows.append(row)

    def table(arm, rows):
        return {"arm": arm,
                "hit5": sum(1 for r in rows if r[arm]["hit"]),
                "mrr5": summarize([{"v": r[arm]["mrr"]} for r in rows], "v")["mean"],
                "observed": sum(1 for r in rows if r[arm]["rank"] is not None),
                "rank_median_of_hits": (round(statistics.median(
                    [r[arm]["rank"] for r in rows if r[arm]["rank"] is not None]), 2)
                    if any(r[arm]["rank"] for r in rows) else None),
                "rank_counts": {k: sum(1 for r in rows if r[arm]["rank"] == k)
                                for k in range(1, PICKS + 1)}}

    board = {"tasks": len(iids), "arms": {}, "paired": {}, "repeat": {}, "detail": main_rows}
    for arm in ARMS:
        board["arms"][arm] = table(arm, main_rows)

    # ---------- paired differences on the full 42 ----------
    dh = [int(r["source"]["hit"]) - int(r["paths"]["hit"]) for r in main_rows]
    dm = [r["source"]["mrr"] - r["paths"]["mrr"] for r in main_rows]
    board["paired"]["hit5"] = {
        "wins": sum(1 for d in dh if d > 0), "losses": sum(1 for d in dh if d < 0),
        "net": sum(dh), "mean": round(statistics.mean(dh), 4),
        "ci95": bootstrap_ci(dh)}
    board["paired"]["mrr5"] = {
        "net": round(sum(dm), 4), "mean": round(statistics.mean(dm), 4),
        "ci95": bootstrap_ci(dm), "exploratory": True}

    # rank change among tasks both arms hit
    both = [r for r in main_rows if r["paths"]["hit"] and r["source"]["hit"]]
    only_p = [r["iid"] for r in main_rows if r["paths"]["hit"] and not r["source"]["hit"]]
    only_s = [r["iid"] for r in main_rows if r["source"]["hit"] and not r["paths"]["hit"]]
    board["paired"]["both_hit"] = {
        "tasks": len(both),
        "rank_changed": sum(1 for r in both if r["paths"]["rank"] != r["source"]["rank"]),
        "rank_same": sum(1 for r in both if r["paths"]["rank"] == r["source"]["rank"]),
        "detail": [{"iid": r["iid"], "paths_rank": r["paths"]["rank"],
                    "source_rank": r["source"]["rank"]} for r in both]}
    board["paired"]["only_paths"] = only_p
    board["paired"]["only_source"] = only_s

    # ---------- repeat block: two rounds, per round B-A ----------
    rep_rows = []
    for iid in repeat:
        gold = set(entries[iid]["gold_targets"])
        cell = {"iid": iid}
        for arm in ARMS:
            for tag, stage in (("main", arm), ("again", f"{arm}~r")):
                picks = (replies.get((iid, stage)) or {}).get("picks") or []
                hit, rank, mrr = score(picks, gold)
                cell[f"{arm}_{tag}"] = {"hit": hit, "rank": rank, "mrr": round(mrr, 4),
                                        "n": len(picks), "picks": picks}
        rep_rows.append(cell)

    rounds = {}
    for tag in ("main", "again"):
        dh_r = [int(c[f"source_{tag}"]["hit"]) - int(c[f"paths_{tag}"]["hit"]) for c in rep_rows]
        dm_r = [c[f"source_{tag}"]["mrr"] - c[f"paths_{tag}"]["mrr"] for c in rep_rows]
        rounds[tag] = {"hit5_net": sum(dh_r), "hit5_wins": sum(1 for d in dh_r if d > 0),
                       "hit5_losses": sum(1 for d in dh_r if d < 0),
                       "mrr5_net": round(sum(dm_r), 4),
                       "mrr5_mean": round(statistics.mean(dm_r), 4),
                       "mrr5_ci95": bootstrap_ci(dm_r),
                       "hit5_ci95": bootstrap_ci(dh_r)}
    board["repeat"]["rounds"] = rounds
    board["repeat"]["sign_agreement"] = {
        "tasks_where_both_rounds_agree": sum(
            1 for c in rep_rows
            if (c["source_main"]["hit"] - c["paths_main"]["hit"]) ==
               (c["source_again"]["hit"] - c["paths_again"]["hit"]))}

    # per-arm same-prompt changes, split into position change and flip
    for arm in ARMS:
        pos, flip, same_rank = [], [], 0
        for c in rep_rows:
            a, b = c[f"{arm}_main"], c[f"{arm}_again"]
            if a["hit"] and b["hit"]:
                if a["rank"] == b["rank"]:
                    same_rank += 1
                else:
                    pos.append({"iid": c["iid"], "main": a["rank"], "again": b["rank"]})
            elif a["hit"] != b["hit"]:
                flip.append({"iid": c["iid"], "main": a["rank"], "again": b["rank"],
                             "main_hit": a["hit"], "again_hit": b["hit"]})
        board["repeat"][arm] = {"both_hit": len(pos) + same_rank,
                                "rank_unchanged": same_rank,
                                "rank_changed": pos, "flips": flip,
                                "hit5_tasks": sum(1 for c in rep_rows if c[f"{arm}_main"]["hit"]),
                                "hit5_tasks_again": sum(1 for c in rep_rows
                                                        if c[f"{arm}_again"]["hit"])}
    board["repeat"]["tasks"] = len(repeat)
    board["repeat"]["detail"] = rep_rows

    # ---------- how much does each metric move under the same prompt ----------
    def swing(arm, key):
        deltas = [abs(c[f"{arm}_again"][key] - c[f"{arm}_main"][key]) for c in rep_rows
                  if c[f"{arm}_main"][key] is not None and c[f"{arm}_again"][key] is not None]
        return round(statistics.mean(deltas), 3) if deltas else None

    board["repeat"]["swing"] = {
        arm: {"hit_changes": sum(1 for c in rep_rows
                                 if c[f"{arm}_main"]["hit"] != c[f"{arm}_again"]["hit"]),
              "mean_abs_mrr_delta": swing(arm, "mrr"),
              "mean_abs_rank_delta_among_both_hit": swing(arm, "rank")}
        for arm in ARMS}

    (OUT / "board.json").write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    print(json.dumps({k: v for k, v in board.items() if k != "detail"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main() or 0)
