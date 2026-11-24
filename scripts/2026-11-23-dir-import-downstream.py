"""112 zero-call: does dir_import's five recovered files raise function Recall@10 downstream?

The question the补查 stage left open. 111 closed file-level recovery without ever checking whether
recovered files carry the functions that actually need changing. This measures exactly that with
the repository's existing function-10 ordering, changing only the candidate file set.

Three arms, identical in every other respect -- same repository-wide function order, same
order_global (s0_rank, path, qname) with test paths dropped (the D cell / P1 read order), same
gold, same K:

  s1_10         files = frozen S1 ranks 1-10. This is the stage's agreed starting point.
  s1_10_plus    files = frozen S1 ranks 1-10 PLUS the five dir_import files, all competing in the
                same global order on their own s0_rank. Added files get no priority and do not
                displace by fiat; they win only by outranking.
  funcwin_15    files = the first 15 files of the repository-wide function order. This is the
                established 2x2 D-cell construction. It is NOT what the user asked for; it is here
                purely as a harness check, because its published K=10 reading is 144/372.

Why all 299 tasks and not only the 42 misses: on those 42 the gold file is outside the S1 top ten by
construction, so s1_10 scores zero there no matter what. A 42-task comparison would be tautological.
The real question is whether five added files displace gold functions that the other 257 tasks
already rank correctly, and only the full set can show that.

dir_import is the frozen arm from 109: files the ten S1 seeds directly import, that lie in frozen S1
ranks 11-300, ordered by frozen S1 rank, first five. Directed forward imports are rebuilt with
Repository.import_names plus a unique module map, because file_imports is symmetric and unusable (095).

Frozen S1 is the five-route fusion (four mechanical routes + the 045 Qwen single list), rebuilt with
the same helpers 108/109/111 used. The four-route variant is not substituted: 108 measured that the
start set differs on most tasks, so it would change the object under test.

Metric: function Recall@10 = |first 10 functions of the arm's order ∩ gold (path, qname)|.
Reported at K=6/8/10/20, with paired exact tests on task-level hits at K=10.

Zero model calls. One snapshot at a time, closed and collected; rows persisted per task.

Usage:
  python scripts/2026-11-23-dir-import-downstream.py --limit 3 --outdir scratch/smoke
  python scripts/2026-11-23-dir-import-downstream.py
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import defaultdict
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
import pool as P0
import p1_access as P1
from curaloc import Repository

coverage_spec = importlib.util.spec_from_file_location(
    "cov112", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(coverage_spec)
coverage_spec.loader.exec_module(coverage)

import importlib as _il
eval_spec = _il.util.spec_from_file_location(
    "eval112", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = _il.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

WINDOW = 15
KS = (6, 8, 10, 20)
SEEDS = 10
POOL_END = 300
PICKS = 5
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299"


def window_files(allf, k=WINDOW):
    """Unchanged from the 2x2 baseline: first k files of the repository-wide function order."""
    files, seen = [], set()
    for f in allf:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= k:
            break
    return files


def order_global(allf, files, drop_test=True):
    """Unchanged from the 2x2 baseline: whole window, one order by (s0_rank, path, qname)."""
    fset = set(files)
    out = [f for f in allf
           if f["path"] in fset and not (drop_test and P0._is_test_path(f["path"]))]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def forward_imports(repo, allowed):
    """Directed importer -> imported. file_imports is symmetric and unusable (095)."""
    modules = defaultdict(set)
    for path in repo.source:
        module = repo.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    import ast
    adj = defaultdict(set)
    for path, text in repo.source.items():
        if path not in allowed:
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        package = repo.module(path).rsplit(".", 1)[0] if "/" in path else ""
        if path.endswith("/__init__.py"):
            package = repo.module(path)
        for node in ast.walk(tree):
            for name in repo.import_names(node, package):
                targets = modules.get(name, set()) - {path}
                if len(targets) == 1:
                    adj[path].add(next(iter(targets)))
    return adj


def dir_import_picks(repo, seeds, pool, pool_set):
    """Frozen arm from 109: directed forward imports of the seeds, pool members, S1 order."""
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    adj = forward_imports(repo, allowed)
    frontier = set()
    for s in seeds:
        frontier |= adj.get(s, set())
    frontier -= set(seeds)
    frontier &= pool_set
    return [p for p in pool if p in frontier][:PICKS], len(frontier)


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    args = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)

    outdir = Path(args.outdir) if args.outdir else OUT_DEFAULT
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_text("", encoding="utf-8")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    cache_path = outdir / "stats-cache.sqlite3"
    print(f"tasks={len(iids)} window={WINDOW} ks={list(KS)}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(coverage.PATHS.db, uri=True) as conn, \
            sqlite3.connect(cache_path) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files "
                      "(version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(iids, 1):
            w = None
            repo = None
            try:
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snapshot = w.snapshot_id
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}

                # frozen S1: five-route fusion, exactly as the补查 stage used it
                stats = coverage.file_statistics(conn, cache, snapshot)
                four = coverage.four_routes(*stats, terms)
                if iid not in singles:
                    raise KeyError(f"{iid} missing from the 045 single list")
                ranking = coverage.analysis.rrf(
                    four + [coverage.analysis.clean(singles[iid]["files"])])
                s1_10 = ranking[:SEEDS]
                pool = ranking[SEEDS:POOL_END]
                pool_set = set(pool)
                gold_files = {p for p, _ in targets}

                row = {"iid": iid, "n_gold": len(targets),
                       "gold_file_in_s1_10": bool(gold_files & set(s1_10)),
                       "gold_file_in_pool": bool(gold_files & pool_set),
                       "s1_10": s1_10, "cells": {}}

                base_files = window_files(allf)
                arm_files = {"s1_10": s1_10}
                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                extra, frontier = dir_import_picks(repo, s1_10, pool, pool_set)
                del repo
                repo = None
                gc.collect()

                row["extra"] = extra
                row["frontier_in_pool"] = frontier
                arm_files["s1_10_plus"] = s1_10 + extra
                arm_files["funcwin_15"] = base_files

                for cname, files in arm_files.items():
                    order = order_global(allf, files, True)
                    keys = [(f["path"], f["qname"]) for f in order]
                    row["cells"][cname] = {
                        "n_files": len(files),
                        "n_cand": len(keys),
                        "gold_files_in_window": len(gold_files & set(files)),
                        "hits": {str(k): len(set(keys[:k]) & targets) for k in KS},
                    }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if repo is not None:
                    del repo
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 25 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)
    print(f"done {outdir} errors={errors}")


def identity(conn, snapshot):
    """Repository verifies (repo, base_commit); read them rather than guess."""
    row = conn.execute(
        "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    arms = ("s1_10", "s1_10_plus", "funcwin_15")
    summary = {"tasks": len(rows), "cells": {}}
    for arm in arms:
        hits = {k: sum(r["cells"][arm]["hits"][str(k)] for r in rows) for k in KS}
        anyhit = {k: sum(1 for r in rows if r["cells"][arm]["hits"][str(k)] > 0) for k in KS}
        summary["cells"][arm] = {
            "recall_hits": hits,
            "recall_rate": {k: round(hits[k] / max(1, sum(r["n_gold"] for r in rows)), 4)
                            for k in KS},
            "task_anyhit": anyhit,
            "n_cand_median": sorted(r["cells"][arm]["n_cand"] for r in rows)[len(rows) // 2],
            "gold_files_in_window": sum(r["cells"][arm]["gold_files_in_window"] for r in rows),
        }
    k = 10
    base = {r["iid"]: r["cells"]["s1_10"]["hits"][str(k)] for r in rows}
    plus = {r["iid"]: r["cells"]["s1_10_plus"]["hits"][str(k)] for r in rows}
    only_base = sum(1 for i in base if base[i] > plus[i])
    only_plus = sum(1 for i in base if plus[i] > base[i])
    summary["paired_k10"] = {
        "total_base": sum(base.values()), "total_plus": sum(plus.values()),
        "delta": sum(plus.values()) - sum(base.values()),
        "tasks_base_only": only_base, "tasks_plus_only": only_plus,
        "p_on_hit_counts": round(exact_p(only_base, only_plus), 6),
        "tasks_with_delta": sum(1 for i in base if base[i] != plus[i]),
    }
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--outdir")
    known, _ = ap.parse_known_args()
    if known.analyse:
        analyse(Path(known.outdir) if known.outdir else OUT_DEFAULT)
    else:
        main()
