"""Audit S1 top-10 misses using full ranks and explicit cross-window imports."""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "coverage_audit", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
memguard = coverage.memguard
Repository = coverage.analysis.Repository
KS = (10, 20, 50, 100, 200, 400)


def imports_to_window(connection, snapshot, paths, target, selected):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    requested = sorted(set(selected) | {target})
    placeholders = ",".join("?" for _ in requested)
    query = (
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f USING(file_version_id) "
        "WHERE m.snapshot_id=? AND f.status='materialized_searchable' "
        f"AND m.path IN ({placeholders})")
    links = set()
    parse_failed = []
    for path, payload in connection.execute(query, [snapshot, *requested]):
        source = json.loads(payload).get("content")
        if not isinstance(source, str):
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            parse_failed.append(path)
            continue
        package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
        if path.endswith("/__init__.py"):
            package = Repository.module(path)
        for node in ast.walk(tree):
            for name in Repository.import_names(node, package):
                targets = modules.get(name, set()) - {path}
                if len(targets) != 1:
                    continue
                other = next(iter(targets))
                if (path in selected and other == target) or (path == target and other in selected):
                    links.add((path, other))
    return sorted(links), parse_failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    memguard.watch(2400)
    source = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage"
    all_rows = list(coverage.read_rows(source / "rows.jsonl"))
    missed = [r for r in all_rows if set(r["gold_files"]) - set(r["files"][:10])]
    singles = {r["iid"]: r for r in coverage.read_rows(coverage.SOURCE / "rows.jsonl")}
    functions = {r["iid"]: r for r in coverage.read_rows(
        ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300/rows.jsonl")}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    out = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "source": str(source.relative_to(ROOT)), "tasks": len(missed), "model_calls": 0,
        "scope": "offline diagnosis of S1 top-10 missed gold files",
        "import_rule": "Repository.import_names with unique module resolution, either direction",
        "function_route": "031 top_nontest exact file-qualified gold-key overlap",
        "rank_bands": "frozen source top-50; reconstructed route ranks recorded separately",
        "rss_limit_mb": 2400}, indent=2) + "\n", encoding="utf-8")
    started = time.monotonic()
    peak = memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, original in enumerate(missed, 1):
            iid = original["iid"]
            if iid not in done:
                stats = coverage.file_statistics(connection, cache, snapshots[iid])
                paths = stats[0]
                four = coverage.four_routes(*stats, coverage.tokenize_text(issues[iid]["problem_statement"]))
                model = coverage.analysis.clean(singles[iid]["files"])
                ranking = coverage.analysis.rrf(four + [model])
                indexes = [{p: i for i, p in enumerate(route, 1)} for route in [*four, model, ranking]]
                selected = set(original["files"][:10])
                targets = []
                for path in sorted(set(original["gold_files"]) - selected):
                    links, failed = imports_to_window(connection, snapshots[iid], paths, path, selected)
                    keys = [key for key in original["gold_keys"] if key[0] == path]
                    recovered = {
                        str(k): [key for key in keys if key in functions[iid]["top_nontest"][str(k)]]
                        for k in KS}
                    targets.append({"path": path, "in_source": path in paths,
                                    "is_test": coverage._is_test_path(path),
                                    "frozen_rank_up_to50": original["files"].index(path) + 1
                                    if path in original["files"] else None,
                                    "route_ranks": {name: index.get(path) for name, index in zip(
                                        ("content", "path", "symbol", "prf", "model", "fused"), indexes)},
                                    "gold_keys": keys, "import_links": links,
                                    "parse_failed": failed, "function_route_hits": recovered})
                row = {"iid": iid, "issue": issues[iid]["problem_statement"],
                       "selected_files": original["files"][:10], "targets": targets,
                       "reproduced_s1_top50": ranking[:50] == original["files"],
                       "reproduced_s1_top10": ranking[:10] == original["files"][:10]}
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                done[iid] = row
                peak = max(peak, memguard.rss_mb())
                del stats, four, indexes, ranking
                gc.collect()
            memguard.check(2400, iid)
            if number % 5 == 0 or number == 1 or number == len(missed):
                print(f"{number}/{len(missed)} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    records = [done[r["iid"]] for r in missed]
    targets = [t for r in records for t in r["targets"]]
    summary = {"tasks": len(records), "missed_files": len(targets),
               "missed_functions": sum(len(t["gold_keys"]) for t in targets),
               "source_absent": sum(not t["in_source"] for t in targets),
               "test_filtered": sum(t["is_test"] for t in targets),
               "model_nominated": sum(t["route_ranks"]["model"] is not None for t in targets),
               "rank_bands": {}, "imports": {}, "function_route": {},
               "peak_rss_mb": round(peak, 1), "elapsed_s": round(time.monotonic()-started, 1)}
    frozen = {r["iid"]: r for r in all_rows}
    for row in records:
        original = frozen[row["iid"]]
        for t in row["targets"]:
            t["frozen_rank_up_to50"] = original["files"].index(t["path"]) + 1 if t["path"] in original["files"] else None
    temporary = target.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    temporary.replace(target)
    for label, lo, hi in (("11-20", 11, 20), ("21-50", 21, 50)):
        group = [t for t in targets if t["frozen_rank_up_to50"] is not None
                 and lo <= t["frozen_rank_up_to50"] <= hi]
        summary["rank_bands"][label] = {"files": len(group), "functions": sum(len(t["gold_keys"]) for t in group)}
    outside50 = [t for t in targets if t["frozen_rank_up_to50"] is None]
    summary["rank_bands"]["outside50"] = {"files": len(outside50), "functions": sum(len(t["gold_keys"]) for t in outside50)}
    linked = [t for t in targets if t["import_links"]]
    summary["imports"] = {"files": len(linked), "functions": sum(len(t["gold_keys"]) for t in linked)}
    for k in KS:
        summary["function_route"][str(k)] = {
            "files": sum(bool(t["function_route_hits"][str(k)]) for t in targets),
            "functions": sum(len(t["function_route_hits"][str(k)]) for t in targets)}
    for k in (20, 50):
        outside = [t for t in targets if t["frozen_rank_up_to50"] is None or t["frozen_rank_up_to50"] > k]
        summary["imports"][f"outside_top{k}_files"] = sum(bool(t["import_links"]) for t in outside)
        summary["imports"][f"outside_top{k}_functions"] = sum(len(t["gold_keys"]) for t in outside if t["import_links"])
    summary["model_absent"] = len(targets) - summary["model_nominated"]
    summary["reproduced_s1_top50"] = sum(r["reproduced_s1_top50"] for r in records)
    summary["rank_band_source"] = "frozen 20261119-file-window-coverage rows"
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
