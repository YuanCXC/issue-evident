"""070 zero-call probe: test files as a jump signal, the one channel S1 never uses.

S1's four retrieval routes and the model route all filter test files out (`_is_test_path`).
So anything derived from tests is information the S1 ranking cannot contain - it is not a
re-ranking of the same evidence.

Hypothesis: for an S1-missed target, test files whose text mentions the issue's
identifiers import the implementation module directly, so following their imports
reaches the target even when the target sits deep in the S1 order.

Arms (all restricted to the 290 pool, 5-read budget):
  test_mention   rank pool files by how many issue-matching test files import them
  test_import    rank pool files by how many test files import them at all (no issue use)
  s1_order       control: S1 order itself

Gold is used only for scoring. No model calls.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import gc
import importlib.util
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

spec = importlib.util.spec_from_file_location("cov070", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/070-test-signal/20261120-pool290"
POOL = 290
KS = (5, 10, 20, 50)


def module_index(paths):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def test_imports(path, source, modules):
    """Non-test files directly imported by this test file."""
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    found = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return found
    for node in ast.walk(tree):
        for name in Repository.import_names(node, package):
            targets = modules.get(name, set()) - {path}
            if len(targets) == 1:
                target = next(iter(targets))
                if not coverage._is_test_path(target):
                    found.add(target)
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(OUT / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(missed, 1):
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            pool = [p for p in ranking[len(seeds):len(seeds) + POOL]]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                pool = [p for p in pool if p in allowed]
                modules = module_index(repo.source)
                term_set = set(terms)
                mention, all_imports = Counter(), Counter()
                test_total = test_touching_issue = 0
                for p, src in repo.source.items():
                    if not coverage._is_test_path(p):
                        continue
                    test_total += 1
                    imports = test_imports(p, src, modules)
                    for q in imports:
                        all_imports[q] += 1
                    # does this test mention issue identifiers?
                    words = set(coverage.tokenize_text(src))
                    if len(words & term_set) >= 3:
                        test_touching_issue += 1
                        for q in imports:
                            mention[q] += 1
                def order(key):
                    return sorted(pool, key=lambda p: (key(p), pool.index(p)))
                arms = {}
                for name, key in (
                        ("test_mention", lambda p: -mention[p]),
                        ("test_import", lambda p: -all_imports[p]),
                        ("s1_order", lambda p: pool.index(p))):
                    seq = order(key)
                    pos = {q: i + 1 for i, q in enumerate(seq)}
                    arms[name] = {"gold_ranks": {t: pos.get(t) for t in target},
                                  "hit_at": {str(k): sum(1 for t in target if pos.get(t) and pos[t] <= k)
                                             for k in KS}}
                rows.append({"iid": iid, "pool": len(pool), "gold_targets": target,
                             "tests_total": test_total, "tests_touching_issue": test_touching_issue,
                             "pool_files_imported_by_mentioning_tests":
                                 sum(1 for q in pool if mention[q] > 0),
                             "target_mention_count": {t: mention.get(t, 0) for t in target},
                             "arms": arms})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            del stats, four
            gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} tests={test_total} "
                      f"mentioning={test_touching_issue} rss={memguard.rss_mb():.0f}MiB", flush=True)
    arms = list(rows[0]["arms"])
    summary = {"tasks": len(rows), "pool": POOL,
               "targets": sum(len(r["gold_targets"]) for r in rows),
               "tests_total_median": statistics.median([r["tests_total"] for r in rows]),
               "tests_touching_issue_median": statistics.median([r["tests_touching_issue"] for r in rows]),
               "target_imported_by_mentioning_test": sum(
                   1 for r in rows for t in r["gold_targets"] if (r["target_mention_count"].get(t) or 0) > 0),
               "arms": {}, "details": rows}
    for arm in arms:
        summary["arms"][arm] = {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in rows) for k in KS}
        ranks = [v for r in rows for v in r["arms"][arm]["gold_ranks"].values() if v]
        summary["arms"][arm]["median_rank"] = statistics.median(ranks) if ranks else None
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()