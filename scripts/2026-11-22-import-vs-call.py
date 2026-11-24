"""Quick check: how far does the seeds' import neighbourhood reach, versus their call frontier?

060 recorded that 33 of 42 missed targets sit inside the one-hop import neighbourhood of the
ten seeds. 079/085 recorded that the call frontier covers 19/42. If both are right, the stage
has been built on the narrower of two one-hop channels, and the "coverage ceiling" that all
of 081-092 fought against is not the real ceiling.

This recomputes both from the same snapshot with no model calls and no reuse of either
summary: seeds from the frozen S1 rows, import edges from the repository's own file_imports
(built by Repository, undirected), call edges from the import-binding resolution used since
079.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from collections import defaultdict
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov093", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind093", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/093-import-vs-call/20261122-channels42"


def tail(name):
    return name.rsplit(".", 1)[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            seed_set = set(seeds)
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set][0]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                modules = binding.module_index(repo.source)

                # channel A: the repository's own undirected import neighbourhood
                imports = set()
                for p in seeds:
                    imports |= (repo.file_imports.get(p, set()) & allowed)
                imports -= seed_set

                # channel B: the call frontier as 079 defined it (import-binding resolution)
                tables, calls = {}, set()
                for p in seeds:
                    try:
                        tables[p] = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
                    except SyntaxError:
                        tables[p] = {}
                    for sid in repo.by_file.get(p, []):
                        for callee in repo.raw_calls.get(sid, ()):
                            root = callee.split(".")[0]
                            if root == "self" or root not in tables[p]:
                                continue
                            bound = tables[p][root]
                            full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                            for q in binding.resolve_module(full, modules):
                                if q != p and q not in seed_set and q in allowed \
                                        and not q.endswith("/__init__.py"):
                                    calls.add(q)

                # channel A without __init__.py hubs, for a like-for-like comparison
                imports_nohub = {q for q in imports if not q.endswith("/__init__.py")}

                rows.append({
                    "iid": iid, "target": target,
                    "import_size": len(imports),
                    "import_nohub_size": len(imports_nohub),
                    "call_size": len(calls),
                    "in_import": target in imports,
                    "in_import_nohub": target in imports_nohub,
                    "in_call": target in calls,
                    "import_only": target in imports_nohub and target not in calls,
                    "call_only": target in calls and target not in imports_nohub,
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                r = rows[-1]
                print(f"{n}/{len(missed)} {iid} imp={r['import_size']} "
                      f"imp_nohub={r['import_nohub_size']} call={r['call_size']} "
                      f"in_imp={r['in_import']} in_call={r['in_call']} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    summary = {
        "tasks": len(rows),
        "import_coverage": sum(1 for r in rows if r["in_import"]),
        "import_nohub_coverage": sum(1 for r in rows if r["in_import_nohub"]),
        "call_coverage": sum(1 for r in rows if r["in_call"]),
        "union": sum(1 for r in rows if r["in_import_nohub"] or r["in_call"]),
        "import_only": sum(1 for r in rows if r["import_only"]),
        "call_only": sum(1 for r in rows if r["call_only"]),
        "both": sum(1 for r in rows if r["in_import_nohub"] and r["in_call"]),
        "sizes": {"import_median": med([r["import_size"] for r in rows]),
                  "import_max": max(r["import_size"] for r in rows),
                  "import_nohub_median": med([r["import_nohub_size"] for r in rows]),
                  "call_median": med([r["call_size"] for r in rows]),
                  "call_max": max(r["call_size"] for r in rows)},
        "details": rows,
    }
    summary["import_only_iids"] = [r["iid"] for r in rows if r["import_only"]]
    summary["call_only_iids"] = [r["iid"] for r in rows if r["call_only"]]
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("details",)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
