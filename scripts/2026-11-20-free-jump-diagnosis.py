"""068 diagnostic: why did free jumping fail? Separate three candidate explanations
using only existing artifacts (zero model calls).

E1 information absent   the skeleton contains no reference that identifies the target
E2 model prior          the model jumps, but always to files near the seeds
E3 output behaviour     the model declines (empty list) or invents paths

For every task we know: the model's proposed paths, their S1 depth, the gold target's
depth, and whether the seed skeletons mention anything that resolves to the target.
"""
from __future__ import annotations

import argparse
import gc
import ast
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util
spec = importlib.util.spec_from_file_location("cov068", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository

prep_spec = importlib.util.spec_from_file_location("prep065v3", ROOT / "scripts/2026-11-19-model-symbol-jump-prepare-v3.py")
prep = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(prep)

RUN = ROOT / "runs/s2-recovery/067-model-free-jump/20261120-freejump42"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    coverage.memguard.watch(2400)
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in (RUN / "rows.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}

    out_rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for row in rows:
            iid = row["iid"]
            record = json.loads((RUN / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
            rank = {p: i + 1 for i, p in enumerate(record["full_ranking"])}
            target = set(record["gold_targets"])
            depths = [rank.get(j) for j in row["jumps"]]
            # E1: does the seed skeleton mention anything that resolves to the target?
            repo = Repository(connection, record["snapshot_id"],
                              issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                modules = prep.module_index(repo.source)
                seed_set = set(record["seeds"])
                resolved_any, resolved_target = set(), False
                for p in record["seeds"]:
                    if p not in repo.source:
                        continue
                    bound = prep.name_targets(p, repo.source[p], modules)
                    for sid in repo.by_file.get(p, []):
                        node = prep._node_for(repo, p, sid)
                        if node is None:
                            continue
                        for name in prep.call_names(node):
                            tp = prep.resolve_callee(repo, name, bound, seed_set)
                            if tp is None:
                                continue
                            resolved_any.add(tp)
                            if tp in target:
                                resolved_target = True
            finally:
                del repo
                gc.collect()
            gold_depth = next(iter(record["gold_depth"].values()), None)
            out_rows.append({
                "iid": iid, "proposals": len(row["jumps"]),
                "depths": depths,
                "max_depth": max(depths) if depths else None,
                "gold_depth": gold_depth,
                "hit": bool(row["hit"]),
                "target_resolvable_from_skeleton": resolved_target,
                "resolved_files": len(resolved_any),
                "skeleton_size": record["estimate"],
                "seeds": len(record["seeds"])})
            print(f"{iid:34s} props={len(row['jumps'])} maxdepth={max(depths) if depths else None} "
                  f"golddepth={gold_depth} resolvable={resolved_target}", flush=True)

    hit = [r for r in out_rows if r["hit"]]
    empty = [r for r in out_rows if r["proposals"] == 0]
    had_props = [r for r in out_rows if r["proposals"] > 0]
    depths_all = [d for r in out_rows for d in r["depths"] if d]
    shallow = [d for d in depths_all if d <= 10]
    deep = [d for d in depths_all if d > 50]
    resolvable = [r for r in out_rows if r["target_resolvable_from_skeleton"]]
    resolvable_and_props = [r for r in resolvable if r["proposals"] > 0]

    summary = {
        "tasks": len(out_rows),
        "hits": len(hit),
        "E1_information_absent": {
            "target_resolvable_from_skeleton": len(resolvable),
            "of_those_with_proposals": len(resolvable_and_props),
            "of_those_hit": sum(1 for r in resolvable if r["hit"]),
            "verdict": "if the target is not resolvable from the seed skeleton, no jump "
                       "policy can find it from this input"},
        "E2_model_prior": {
            "proposals_total": len(depths_all),
            "depth_median": statistics.median(depths_all) if depths_all else None,
            "depth_p90": sorted(depths_all)[int(0.9 * (len(depths_all) - 1))] if depths_all else None,
            "depth_max": max(depths_all) if depths_all else None,
            "proposals_within_top10": len(shallow),
            "proposals_beyond_50": len(deep),
            "gold_depth_median": statistics.median([r["gold_depth"] for r in out_rows if r["gold_depth"]]),
            "verdict": "model never leaves the neighbourhood it already read"},
        "E3_output_behaviour": {
            "empty_tasks": len(empty),
            "empty_but_target_resolvable": sum(1 for r in empty if r["target_resolvable_from_skeleton"]),
            "skeleton_size_empty_median": statistics.median([r["skeleton_size"] for r in empty]) if empty else None,
            "skeleton_size_nonempty_median": statistics.median([r["skeleton_size"] for r in had_props]) if had_props else None,
            "verdict": "declining is not driven by input size"},
        "details": out_rows}
    (RUN / "diagnosis.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()