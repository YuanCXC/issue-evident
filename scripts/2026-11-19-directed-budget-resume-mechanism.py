"""Zero-call mechanism diagnostics for 059: is the read budget's signal usable at all?

Gold is used only for post-hoc scoring, never for allocation. No model calls.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import importlib.util
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_diag", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m
BASE = a.BASE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    out = BASE / args.run_id
    manifest = d.load(out / "manifest.json")
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    result = {"tasks": len(rows), "by_group": {}, "allocation": {}, "score_signal": {}, "counterfactual": {}}

    def targets(iid, p):
        seeds = set(p["online"]["seeds"])
        return set(originals[iid]["gold_files"]) - seeds

    # A. Where do S1's missed targets actually live relative to the frozen 64 candidates?
    pool, gold_in_pool, gold_rank_in_pool = 0, 0, []
    candidates_scored, candidates_valid = 0, 0
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        miss = targets(iid, p)
        paths = [c["path"] for c in p["candidates"]]
        pool += len(miss)
        hit = miss & set(paths)
        gold_in_pool += len(hit)
        for g in sorted(hit):
            gold_rank_in_pool.append(paths.index(g) + 1)
        candidates_scored += len(p["candidates"])
        plan = d.load(out / "plans" / (iid + ".json"))
        candidates_valid += len(plan["scores"])
    result["pool_reach"] = {
        "missed_targets": pool, "in_frozen_candidates": gold_in_pool,
        "fraction": round(gold_in_pool / pool, 4) if pool else None,
        "gold_candidate_rank_median": statistics.median(gold_rank_in_pool) if gold_rank_in_pool else None,
        "gold_candidate_ranks": gold_rank_in_pool,
        "candidates_total": candidates_scored, "candidates_scored_by_model": candidates_valid,
        "scored_fraction": round(candidates_valid / candidates_scored, 4)}

    # B. Monotonicity of the model's 1-4 score against gold membership.
    buckets = defaultdict(lambda: {"candidates": 0, "gold": 0, "tasks": set()})
    per_task_signal = []
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        miss = targets(iid, p)
        scores = {int(k): v for k, v in d.load(out / "plans" / (iid + ".json"))["scores"].items()}
        for c in p["candidates"]:
            s = scores.get(c["id"], 0)
            buckets[s]["candidates"] += 1
            if c["path"] in miss:
                buckets[s]["gold"] += 1
                buckets[s]["tasks"].add(iid)
        gold_scored = [scores[c["id"]] for c in p["candidates"] if c["path"] in miss and c["id"] in scores]
        other_scored = [scores[c["id"]] for c in p["candidates"] if c["path"] not in miss and c["id"] in scores]
        per_task_signal.append({"iid": iid, "missed": len(miss),
                                "gold_scored": sorted(gold_scored, reverse=True),
                                "other_mean": round(statistics.mean(other_scored), 3) if other_scored else None})
    result["score_signal"] = {
        "by_score": {str(k): {"candidates": v["candidates"], "gold": v["gold"],
                              "precision": round(v["gold"] / v["candidates"], 4) if v["candidates"] else None,
                              "tasks_with_gold": len(v["tasks"])} for k, v in sorted(buckets.items())},
        "tasks_with_missed_target": sum(1 for x in per_task_signal if x["missed"]),
        "tasks_with_missed_target_scored": sum(1 for x in per_task_signal if x["gold_scored"]),
        "details": [x for x in per_task_signal if x["missed"]]}

    # C. Did the arms ever read a missed target, and did reads change the final ranking?
    same_rank, read_effect = 0, Counter()
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        miss = targets(iid, p)
        ind, mer = row["arms"]["independent"], row["arms"]["merged"]
        same_rank += ind["ranking"] == mer["ranking"]
        im, mm = set(ind["reads"]), set(mer["reads"])
        read_effect["independent_read_hits"] += len(miss & im)
        read_effect["merged_read_hits"] += len(miss & mm)
        read_effect["independent_known_score_reads"] += sum(
            1 for c in p["candidates"] if c["path"] in im and c["id"] in {int(k) for k in d.load(out / "plans" / (iid + ".json"))["scores"]})
        # Whether a read target received positive model score at all.
        read_effect["independent_positive_score_reads"] += sum(
            1 for c in p["candidates"] if c["path"] in im and int(d.load(out / "plans" / (iid + ".json"))["scores"].get(str(c["id"]), 0)) > 0)
        read_effect["merged_positive_score_reads"] += sum(
            1 for c in p["candidates"] if c["path"] in mm and int(d.load(out / "plans" / (iid + ".json"))["scores"].get(str(c["id"]), 0)) > 0)
        read_effect["zero_score_reads_independent"] += sum(
            1 for c in p["candidates"] if c["path"] in im and int(d.load(out / "plans" / (iid + ".json"))["scores"].get(str(c["id"]), 0)) == 0)
        read_effect["zero_score_reads_merged"] += sum(
            1 for c in p["candidates"] if c["path"] in mm and int(d.load(out / "plans" / (iid + ".json"))["scores"].get(str(c["id"]), 0)) == 0)
    result["read_effect"] = {"tasks_with_identical_final_ranking_ind_vs_merged": same_rank, **read_effect}

    # D. Counterfactual allocation rules on the frozen scores (gold used only to evaluate).
    def rank_by(paths_order):
        return paths_order

    rules = {}
    for name in ("score_desc", "score_div_cost", "cost_asc", "priority_first", "origins_desc", "merged", "independent", "mechanical"):
        rules[name] = Counter()
        rules[name]["per_task"] = []
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        miss = targets(iid, p)
        scores = {int(k): v for k, v in d.load(out / "plans" / (iid + ".json"))["scores"].items()}
        cands = p["candidates"]

        def pack(ordered):
            chosen, spent = [], 0
            for c in ordered:
                if len(chosen) < b.READ_CAP and spent + c["cost"] <= b.LINE_CAP:
                    chosen.append(c)
                    spent += c["cost"]
            return [c["path"] for c in chosen]

        options = {
            "score_desc": sorted(cands, key=lambda c: (-scores.get(c["id"], 0), c["id"])),
            "score_div_cost": sorted(cands, key=lambda c: (-scores.get(c["id"], 0) / c["cost"], c["id"])),
            "cost_asc": sorted(cands, key=lambda c: (c["cost"], c["id"])),
            "priority_first": sorted(cands, key=lambda c: (-scores.get(c["id"], 0), c["cost"], c["id"])),
            "origins_desc": sorted(cands, key=lambda c: (-len(c["origins"]), -scores.get(c["id"], 0) / c["cost"], c["id"])),
            "merged": sorted(cands, key=lambda c: c["id"]),
            "independent": sorted(cands, key=lambda c: c["id"]),
            "mechanical": cands,
        }
        reads = {
            "score_desc": pack(options["score_desc"]),
            "score_div_cost": pack(options["score_div_cost"]),
            "cost_asc": pack(options["cost_asc"]),
            "priority_first": pack(options["priority_first"]),
            "origins_desc": pack(options["origins_desc"]),
            "merged": b.allocate(cands, scores, "merged"),
            "independent": b.allocate(cands, scores, "independent"),
            "mechanical": b.allocate(cands, scores, "mechanical"),
        }
        for name, paths in reads.items():
            rules[name]["files"] += len(paths)
            rules[name]["lines"] += sum(next(c["cost"] for c in cands if c["path"] == x) for x in paths)
            rules[name]["gold_in_reads"] += len(set(paths) & miss)
            rules[name]["positive_score_reads"] += sum(
                1 for x in paths for c in cands if c["path"] == x and scores.get(c["id"], 0) > 0)
            rules[name]["per_task"].append({"iid": iid, "reads": paths, "gold_in_reads": sorted(set(paths) & miss)})
    result["counterfactual"] = {name: {k: v for k, v in val.items() if k != "per_task"} for name, val in rules.items()}
    result["counterfactual_details"] = {name: val["per_task"] for name, val in rules.items()}

    # E. Per-group recomputation of what each arm's at5 depended on.
    for name, iids in manifest["groups"].items():
        subset = [r for r in rows if r["iid"] in iids]
        result["by_group"][name] = {
            "tasks": len(subset),
            "at5_files": {arm: sum(r["arms"][arm]["metrics"]["5"]["files"] for r in subset) for arm in b.ARMS},
            "at5_functions": {arm: sum(r["arms"][arm]["metrics"]["5"]["functions"] for r in subset) for arm in b.ARMS},
            "at1_files": {arm: sum(r["arms"][arm]["metrics"]["1"]["files"] for r in subset) for arm in b.ARMS},
            "tasks_differing_ind_vs_merged": [r["iid"] for r in subset
                                              if r["arms"]["independent"]["ranking"][:5] != r["arms"]["merged"]["ranking"][:5]],
            "tasks_differing_reads": [r["iid"] for r in subset
                                      if set(r["arms"]["independent"]["reads"]) != set(r["arms"]["merged"]["reads"])]}

    result["api_calls"] = 0
    result["script_sha256"] = d.digest(Path(__file__))
    m.save(out / "mechanism-diagnostics.json", result)
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("counterfactual_details", "score_signal")}, ensure_ascii=False, indent=2))
    print(json.dumps(result["score_signal"]["by_score"], ensure_ascii=False, indent=2))
    print(json.dumps(result["score_signal"]["details"], ensure_ascii=False))


if __name__ == "__main__":
    main()