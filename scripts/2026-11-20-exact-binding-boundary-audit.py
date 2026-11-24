"""Audit whether the final pool filter can hide any of the 42 known targets."""
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATHS = {
    "bindings": ROOT / "runs/s2-recovery/073-exact-binding/20261120-pool290/rows.jsonl",
    "pool": ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl",
}
OUT = ROOT / "runs/s2-recovery/073-exact-binding/20261120-boundary-audit"


def read(path):
    records = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]
    mapped = {r["iid"]: r for r in records}
    assert len(mapped) == len(records)
    return mapped


def main():
    data = {k: read(p) for k, p in PATHS.items()}
    assert data["bindings"].keys() == data["pool"].keys()
    rows = []
    for iid, r in sorted(data["bindings"].items()):
        p = data["pool"][iid]
        assert r["gold_targets"] == p["gold_targets"]
        assert len(p["members"]) == r["pool"]
        assert set(r["gold_targets"]) <= p["members"].keys()
        assert set(r["target_votes"]) == set(r["gold_targets"])
        rows.append({"iid": iid, "targets": len(r["gold_targets"]),
                     "all_targets_in_pool": True,
                     "bound_targets": sum(v > 0 for v in r["target_votes"].values()),
                     "pool_candidate_file_instances": r["pool_files_with_reference"],
                     "pre_filter_vote_events": r["bound_votes_total"]})
    targets = sum(r["targets"] for r in rows)
    covered = sum(r["bound_targets"] for r in rows)
    candidates = sum(r["pool_candidate_file_instances"] for r in rows)
    summary = {
        "tasks": len(rows), "targets": targets, "all_targets_in_pool": True,
        "bound_targets_in_pool": covered,
        "bound_targets_without_final_pool_filter": covered,
        "proof": "For fixed bindings B and targets G subset of pool P: G intersect B intersect P = G intersect B.",
        "source_check": {
            "script": "scripts/2026-11-20-exact-binding.py",
            "module_index_input": "repo.source",
            "binding_input": "test_votes(path, source, modules, idents)",
            "pool_filter": "if target_path not in pool_set: continue",
            "condition": "Only remove final filter; keep binding, identifier and resolution rules fixed.",
        },
        "pre_filter_vote_events": sum(r["pre_filter_vote_events"] for r in rows),
        "pool_candidate_file_instances": candidates,
        "micro_candidate_precision_in_pool": covered / candidates,
        "full_repository_candidate_size": None,
        "size_limitation": "Pre-filter votes are repeated events, not unique file membership; full membership was not saved.",
        "actual_model_calls": 0, "repository_snapshots_loaded": 0,
        "canonical_input_sha256": {
            k: sha256(json.dumps(v, sort_keys=True, ensure_ascii=False,
                                 separators=(",", ":")).encode()).hexdigest()
            for k, v in data.items()},
    }
    assert len(rows) == targets == 42 and covered == 6
    OUT.mkdir(parents=True, exist_ok=True)
    for name, value in (("rows.jsonl", rows), ("summary.json", summary)):
        path = OUT / name
        content = ("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in value)
                   if name.endswith("jsonl") else json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        if path.exists():
            previous = (list(read(path).values()) if name.endswith("jsonl")
                        else json.loads(path.read_text(encoding="utf-8")))
            assert previous == value
        else:
            path.write_text(content, encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "canonical_input_sha256"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
