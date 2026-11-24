"""054 zero-call feasibility of full path catalogs with selective detailed cards."""
from __future__ import annotations
from collections import defaultdict
from contextlib import closing
import gc
import importlib.util
import json
from pathlib import Path, PurePosixPath
import sqlite3
import statistics
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("catalog054", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def prompt(online, paths, fine_count, aligned_instruction=False):
    ids = {path: i for i, path in enumerate(paths, 1)}
    directories = defaultdict(list)
    for path in paths:
        record = [ids[path], PurePosixPath(path).name]
        if path in online["distances"]:
            record += [online["distances"][path], ids.get(online["parent"].get(path))]
        directories[str(PurePosixPath(path).parent)].append(record)
    details = [{"id": ids[c["path"]], "symbols": c["symbols"], "line": c["line"]}
               for c in online["cards"][:fine_count]]
    content = {"issue": online["issue"], "initial_code": online["seed_evidence"],
               "initial_ids": [ids[p] for p in online["seeds"]],
               "catalog": [[directory, files] for directory, files in sorted(directories.items())],
               "details": details}
    instruction = ("Find up to 10 additional files requiring edits. Choose any catalog file ID except initial_ids. "
            "A file may be selected even when it has no detail card. Catalog entries are "
            "[id, basename, optional import distance, optional bridge id], grouped by directory. "
            'Return {"files":[{"id":1,"reason":"short reason"}]}.\n')
    if aligned_instruction:
        instruction = m.selection_prompt(online, []).split("\n", 1)[0] + (
            " Candidate IDs are ALL catalog IDs except initial_ids, including files without details. "
            "Catalog entries are [id, basename, optional import distance, optional bridge id], "
            "grouped by directory. Details are selective code evidence, not an eligibility limit.\n")
    return instruction + json.dumps(content, ensure_ascii=False, separators=(",", ":"))


def main():
    m.coverage.memguard.watch(2400)
    out = m.BASE / "20261119-catalog-feasibility"
    out.mkdir(parents=True, exist_ok=True)
    originals, _, snapshots, _ = m.corpus()
    done = {r["iid"]: r for r in m.rows(out / "rows.jsonl")}
    began = time.monotonic()
    peak = m.coverage.memguard.rss_mb()
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as connection:
        for number, iid in enumerate(sorted(originals), 1):
            if iid in done:
                continue
            online = json.loads((m.BASE / "20261119-clean-offline299/inputs" / (iid + ".json")).read_text(encoding="utf-8"))
            records = connection.execute(
                "SELECT m.path FROM snapshot_file_memberships m JOIN file_versions f USING(file_version_id) "
                "WHERE m.snapshot_id=? AND f.status='materialized_searchable' "
                "AND m.path LIKE '%.py' AND json_type(f.payload_json,'$.content')='text' ORDER BY m.path", (snapshots[iid],))
            full = [p for (p,) in records if not m.coverage._is_test_path(p)]
            graph = sorted(set(online["distances"]) | {card["path"] for card in online["cards"]})
            assert set(graph) <= set(full)
            measurements = {}
            example = None
            for scope, paths in (("graph_plus_fine", graph), ("full_repository", full)):
                estimates = {}
                for details in (64, 32, 16, 0):
                    value = prompt(online, paths, details)
                    estimates[str(details)] = m.estimate(value)
                    if iid == "django__django-11564" and scope == "full_repository" and details == 64:
                        example = value
                measurements[scope] = {"files": len(paths), "estimates": estimates,
                    "largest_details_under22000": next((n for n in (64, 32, 16, 0) if estimates[str(n)] <= 22000), None),
                    "largest_details_under128000": next((n for n in (64, 32, 16, 0) if estimates[str(n)] + 1536 <= 128000), None)}
            # Gold enters only after constructing both views and all size estimates.
            missed = set(originals[iid]["gold_files"]) - set(online["seeds"])
            row = {"iid": iid, "missed_files": len(missed),
                   "fine_target_files": len(missed & {c["path"] for c in online["cards"]}),
                   "graph_target_files": len(missed & set(graph)), "full_target_files": len(missed & set(full)),
                   "measurements": measurements}
            if example:
                m.save(out / "example-django-11564.json", {"purpose": "Posthoc illustration, no model call",
                                                           "prompt": example})
            m.append(out / "rows.jsonl", row)
            done[iid] = row
            peak = max(peak, m.coverage.memguard.rss_mb())
            del online, full, graph
            gc.collect()
            m.coverage.memguard.check(2400, iid)
            if number == 1 or number % 50 == 0 or number == len(originals):
                print(f"{number}/{len(originals)} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-began:.1f}s", flush=True)
    records = list(done.values())
    summary = {"tasks": len(records), "model_calls": 0, "scope": "input estimates and file visibility only; no selection accuracy",
               "missed_files": sum(r["missed_files"] for r in records),
               "fine_target_files": sum(r["fine_target_files"] for r in records),
               "graph_target_files": sum(r["graph_target_files"] for r in records),
               "full_target_files": sum(r["full_target_files"] for r in records), "views": {}}
    for scope in ("graph_plus_fine", "full_repository"):
        for details in (64, 32, 16, 0):
            values = [r["measurements"][scope]["estimates"][str(details)] for r in records]
            summary["views"][f"{scope}_details{details}"] = {
                "median_estimate": statistics.median(values), "max_estimate": max(values),
                "under22000": sum(v <= 22000 for v in values),
                "fits128000_including1536_output": sum(v + 1536 <= 128000 for v in values)}
    summary.update(elapsed_s=round(time.monotonic()-began, 3), sampled_peak_rss_mb=round(peak, 1))
    m.save(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
