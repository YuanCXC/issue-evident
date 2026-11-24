"""069 zero-call: would a repository map actually discriminate?

A map is only useful if what it shows separates the target from the other pool files.
The strongest candidate content is per-file SYMBOL NAMES (function/class names), because
an issue often names the behaviour ("apart", "LazySettings", "Popen") even when it never
names the file.

This measures, on the 42 S1-missed targets, using the 290-file pool:
  - how many targets define a symbol whose name tokens intersect the issue text
  - whether ranking the whole pool by that overlap puts the target in the top 5
  - the same for: filename only, symbol only, both, and S1 order as control

Gold is used only for scoring. Zero model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov069", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/069-map-discrimination/20261120-pool290"
POOL = 290
KS = (5, 10, 20, 50)

ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def split_ident(name):
    """apart_poly / LazySettings / get_current_timezone -> lowercase word tokens."""
    parts = re.split(r"[_.]", name)
    words = []
    for p in parts:
        words += [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|\d+", p) if len(w) > 2]
    return set(words)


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
            term_set = set(terms)
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            pool = [p for p in ranking[len(seeds):len(seeds) + POOL]]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                pool = [p for p in pool if p in allowed]
                # per-file symbol word sets
                sym_hits, name_hits = {}, {}
                for p in pool:
                    words = set()
                    for sid in repo.by_file.get(p, []):
                        words |= split_ident(repo.symbols[sid].name.rsplit(".", 1)[-1])
                    sym_hits[p] = len(words & term_set)
                    stem = p.rsplit("/", 1)[-1].removesuffix(".py")
                    if stem == "__init__":
                        pieces = p.removesuffix("/__init__.py").split("/")
                        stem = pieces[-1] if pieces else ""
                    name_hits[p] = len({w for w in split_ident(stem)} & term_set)
                def order(key):
                    return sorted(pool, key=lambda p: (key(p), pool.index(p)))
                arms = {}
                for name, key in (
                        ("symbol_name", lambda p: -sym_hits[p]),
                        ("file_name", lambda p: -name_hits[p]),
                        ("both", lambda p: -(2 * sym_hits[p] + name_hits[p])),
                        ("s1_order", lambda p: pool.index(p)),
                        ("symbol_then_s1", lambda p: (-sym_hits[p], pool.index(p)))):
                    seq = order(key)
                    pos = {p: i + 1 for i, p in enumerate(seq)}
                    arms[name] = {"gold_ranks": {t: pos.get(t) for t in target},
                                  "hit_at": {str(k): sum(1 for t in target if pos.get(t) and pos[t] <= k)
                                             for k in KS}}
                rows.append({"iid": iid, "pool": len(pool), "gold_targets": target,
                             "target_symbol_hits": {t: sym_hits.get(t) for t in target},
                             "target_name_hits": {t: name_hits.get(t) for t in target},
                             "max_symbol_hits_in_pool": max(sym_hits.values()) if sym_hits else 0,
                             "files_with_symbol_hit": sum(1 for v in sym_hits.values() if v > 0),
                             "arms": arms})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} pool={len(pool)} rss={memguard.rss_mb():.0f}MiB", flush=True)
    arms = list(rows[0]["arms"])
    summary = {"tasks": len(rows), "pool": POOL,
               "targets": sum(len(r["gold_targets"]) for r in rows),
               "targets_with_symbol_overlap": sum(1 for r in rows for t in r["gold_targets"]
                                                 if (r["target_symbol_hits"].get(t) or 0) > 0),
               "files_with_symbol_hit_median": statistics.median([r["files_with_symbol_hit"] for r in rows]),
               "arms": {}, "details": rows}
    for arm in arms:
        summary["arms"][arm] = {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in rows) for k in KS}
        ranks = [v for r in rows for v in r["arms"][arm]["gold_ranks"].values() if v]
        summary["arms"][arm]["median_rank"] = statistics.median(ranks) if ranks else None
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()