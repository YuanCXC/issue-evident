"""Freeze issue and source judgments before scoring verified state collapses."""
from __future__ import annotations

import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s164", ROOT / "scripts/2026-12-03-s3-state-collapse.py")
S164 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S164)
S162, S140, S153 = S164.S162, S164.S140, S164.S153


def freeze_review(out, rows, candidate_freeze):
    sample = S162.jload(out / "blind/sample24.json")
    path = out / "review/judgments.json"
    decisions = S162.jload(path)
    assert len(sample["ids"]) == S164.SAMPLE_N
    assert set(sample["ids"]) == set(decisions["sample"])
    assert sample["candidate_rows_sha256"] == candidate_freeze["rows_sha256"]
    accepted = {}
    for review in decisions["additional_verified"]:
        iid = review["iid"]
        row = rows[iid]
        assert iid not in accepted
        assert " ".join(review["issue_quote"].split()) in " ".join(row["issue"].split()), iid
        by_id = {c["id"]: c for c in row["candidates"]}
        selected = [by_id[c] for c in review["candidates"]]
        assert len({tuple(c["function"]) for c in selected}) == 1
        assert review["input_path"].strip() and review["source_check"].strip()
        accepted[iid] = selected
    for iid, review in decisions["sample"].items():
        assert review["reason"].strip()
        assert review["status"] in {"confirmed", "out_of_scope", "unknown"}
        assert (review["status"] == "confirmed") == (iid in accepted)
    sample_counts = dict(Counter(d["status"] for d in decisions["sample"].values()))
    freeze = {"judgments_sha256": S153.text_hash(path), "candidate_rows_sha256": candidate_freeze["rows_sha256"],
              "sample_sha256": S153.text_hash(out / "blind/sample24.json"), "sample_tasks": len(sample["ids"]),
              "sample_candidate_tasks": sum(bool(rows[i]["candidates"]) for i in sample["ids"]),
              "sample_status": sample_counts, "verified_tasks": sorted(accepted),
              "verified_pairs": sum(map(len, accepted.values())),
              "known_example_tasks": sorted(r["iid"] for r in decisions["additional_verified"] if r["known_example"]),
              "model_gate_met": sample_counts.get("confirmed", 0) > 0}
    S153.freeze_file(path.with_name("freeze.json"), freeze)
    return accepted, freeze


def score(out):
    ids = S162.jload(out / "sample.json")["ids"]
    rows, candidate_freeze = S162.frozen_stage(out, "blind", ids)
    accepted, review = freeze_review(out, rows, candidate_freeze)

    gold = S162.R159.frozen_gold(S162.REF159)
    replay, replay_freeze = S162.frozen_stage(S162.REF159, "replay", ids)
    prior = S153.indexed(S162.REF125 / "rows.jsonl")
    gold_sha = S153.text_hash(S162.REF159 / "gold/rows.jsonl")
    assert replay_freeze["gold_sha256"] == gold_sha and set(gold) == set(prior) == set(ids)
    path = out / "score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    for iid in ids:
        r, ref = rows[iid], replay[iid]
        assert r["snapshot_id"] == ref["snapshot_id"] and r["window_order_sha256"] == ref["window_order_sha256"]
        targets = set(map(tuple, ref["new_targets_window"]))
        assert targets <= set(map(tuple, gold[iid]["targets"]))
        baseline = targets & set(map(tuple, prior[iid]["arms"]["B"]["final"][:10]))
        verified = {tuple(c["function"]) for c in accepted.get(iid, [])}
        verified_hits = verified & targets
        item = json.loads(json.dumps({
            "iid": iid, "window_targets": sorted(targets), "125_hits": sorted(baseline),
            "frozen_candidates": len(r["candidates"]), "confirmed_candidate_ids": [c["id"] for c in accepted.get(iid, [])],
            "confirmed_functions": sorted(verified), "verified_gold": sorted(verified_hits),
            "verified_125_missed": sorted(verified_hits - baseline),
            "known_example": iid in review["known_example_tasks"],
        }))
        if iid in done:
            assert done[iid] == item
        else:
            S140.append(path, item)
    scored = S153.indexed(path)
    assert set(scored) == set(ids)
    totals = {metric: sum(len(r[metric]) for r in scored.values()) for metric in
              ("window_targets", "125_hits", "confirmed_functions", "verified_gold", "verified_125_missed")}
    totals.update({"tasks": len(ids), "review": review, "model_requests": 0, "issue_executions": 0,
                   "rows_sha256": S153.text_hash(path), "gold_rows_sha256": gold_sha,
                   "125_rows_sha256": S153.text_hash(S162.REF125 / "rows.jsonl"),
                   "non_example_verified_125_missed": sum(len(r["verified_125_missed"]) for r in scored.values()
                                                         if not r["known_example"])})
    S153.freeze_file(path.with_name("freeze.json"), totals)
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    S162.memguard.watch()
    score(args.outdir)


if __name__ == "__main__":
    main()
