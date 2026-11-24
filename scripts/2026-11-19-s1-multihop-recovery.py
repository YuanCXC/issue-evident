"""Measure file-level multihop recovery outside frozen S1 top-ten files."""
from __future__ import annotations

import argparse
from collections import deque
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "coverage_audit", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard
HOPS = (1, 2, 3)


def distances(seeds, neighbors):
    found = dict.fromkeys(seeds, 0)
    pending = deque(seeds)
    while pending:
        path = pending.popleft()
        for other in neighbors(path):
            if other not in found:
                found[other] = found[path] + 1
                pending.append(other)
    return found


def analyse(repo, original):
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    seeds = sorted(set(original["files"][:10]))
    assert set(seeds) <= allowed
    targets = sorted(set(original["gold_files"]) - set(seeds))
    arms = {}
    neighbors = {
        "imports": lambda p: sorted(repo.file_imports[p] & allowed),
        "curaloc_file_graph": lambda p: [n for n in repo.file_neighbors(p) if n in allowed],
    }
    for name, adjacent in neighbors.items():
        found = distances(seeds, adjacent)
        arms[name] = {
            "target_distances": {p: found.get(p) for p in targets},
            "connected_files": len(found),
            "hops": {},
        }
        for hop in HOPS:
            selected = {p for p, distance in found.items() if distance <= hop}
            arms[name]["hops"][str(hop)] = {
                "files_total": len(selected),
                "files_added": len(selected - set(seeds)),
                "recovered_files": sorted(set(targets) & selected),
                "recovered_functions": [key for key in original["gold_keys"]
                                        if key[0] in selected and key[0] not in seeds],
            }
    return {"iid": original["iid"], "seeds": seeds, "missed_files": targets,
            "gold_keys": original["gold_keys"], "eligible_files": len(allowed), "arms": arms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    source = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
    originals = [r for r in coverage.read_rows(source)
                 if set(r["gold_files"]) - set(r["files"][:10])]
    if args.limit:
        originals = originals[:args.limit]
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    out = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    manifest = {"source": str(source.relative_to(ROOT)), "tasks": len(originals),
                "model_calls": 0, "hops": HOPS, "rss_limit_mb": 2400,
                "graph": "imports or Repository.file_neighbors (imports/calls/inheritance)",
                "scope": "file-level candidate discovery; exclude test files and test intermediates",
                "seeds": "frozen S1 top10 files", "gold_use": "offline reachability assessment"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    started = time.monotonic()
    peak = memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for number, original in enumerate(originals, 1):
            iid = original["iid"]
            if iid not in done:
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    row = analyse(repo, original)
                    peak = max(peak, memguard.rss_mb())
                finally:
                    del repo
                    gc.collect()
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                done[iid] = row
            memguard.check(2400, iid)
            if number == 1 or number % 5 == 0 or number == len(originals):
                print(f"{number}/{len(originals)} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    records = [done[r["iid"]] for r in originals]
    summary = {"tasks": len(records), "missed_files": sum(len(r["missed_files"]) for r in records),
               "missed_functions": sum(sum(key[0] in r["missed_files"] for key in r["gold_keys"])
                                       for r in records), "arms": {},
               "elapsed_s": round(time.monotonic()-started, 1), "peak_rss_mb": round(peak, 1)}
    for name in ("imports", "curaloc_file_graph"):
        summary["arms"][name] = {}
        for hop in HOPS:
            values = [r["arms"][name]["hops"][str(hop)] for r in records]
            counts = [v["files_total"] for v in values]
            summary["arms"][name][str(hop)] = {
                "recovered_files": sum(len(v["recovered_files"]) for v in values),
                "recovered_functions": sum(len(v["recovered_functions"]) for v in values),
                "candidate_files_median": statistics.median(counts),
                "candidate_files_mean": statistics.mean(counts),
                "candidate_files_max": max(counts),
            }
        summary["arms"][name]["unreachable"] = [
            {"iid": r["iid"], "path": path} for r in records
            for path, distance in r["arms"][name]["target_distances"].items() if distance is None]
    previous = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-missed-file-audit/rows.jsonl"
    if previous.exists():
        earlier = {r["iid"]: r for r in coverage.read_rows(previous)}
        for r in records:
            if r["iid"] in earlier:
                target_links = {t["path"] for t in earlier[r["iid"]]["targets"] if t["import_links"]}
                assert set(r["arms"]["imports"]["hops"]["1"]["recovered_files"]) == target_links
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
