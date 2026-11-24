"""109 zero-call: rebuild the three mechanical baselines on the original 300 tasks.

Why this exists: the design doc's baseline table (7 / 9 / 10 hits against the path arm's 19) was
computed by hand in a previous session and left no generator. That is exactly the state I have
been recording as an error all along, so this script rebuilds it from the frozen definitions and
writes one artefact.

All three baselines pick 5 files from the补查 pool (S1 ranks 11-300), given the 10-file start:

  sr_next5     S1 顺延: the pool's first five entries in frozen S1 order.
  func_proj    全仓函数序投影: build the repository-wide function BM25 ordering over the issue
               terms, then project the first FUNC_TOP=400 functions back to their files; a pool
               file's rank is its first appearance in that projection, and the five best are
               taken. This matches the definition in the 054 archive: "函数序用真实全仓函数
               BM25 前 400 项投影文件", not a source-line ordering.
  dir_import   有向导入 + S1 序: build the directed forward-import frontier from the 10 seeds
               (an import always precedes a call, so this contains the call frontier), keep only
               pool members, order them by frozen S1 rank, take five.

Ground truth is the single gold file per task, which by construction of the 42 is outside the
start set and inside the pool.

Frozen S1 = rrf(four routes) fused with the 045 model single list, exactly as 096 and 100 did.
Memory: one snapshot at a time, closed and collected after each task; rows persisted per task.
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
import warnings
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util

import memguard
from curaloc import Repository

spec = importlib.util.spec_from_file_location(
    "cov109", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

bind_spec = importlib.util.spec_from_file_location(
    "bind109", ROOT / "scripts/2026-11-19-precise-binding.py")
try:
    binding = importlib.util.module_from_spec(bind_spec)
    bind_spec.loader.exec_module(binding)
    BINDING = True
except Exception:
    BINDING = False

OUT = ROOT / "runs/s2-recovery/109-mechanical-baselines/20261123-base299"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
STATS = OUT / "stats-cache.sqlite3"
SEEDS = 10
POOL_END = 300
PICKS = 5
FUNC_TOP = 400
ARMS = ("sr_next5", "func_proj", "dir_import")


def function_projection(repo, terms, pool_set):
    """Repository-wide function BM25 over the issue, first FUNC_TOP projected to files.

    Definition taken from the 054 archive: 函数序用真实全仓函数 BM25 前 400 项投影文件.
    Returns pool files in projection order.
    """
    import ast  # noqa: F401  (symbols already parsed by Repository)
    from collections import Counter
    from coverage004 import BM25, tokenize_text

    sids, docs = [], []
    for sid, sym in repo.symbols.items():
        if sym.kind not in ("function", "method"):
            continue
        text = "\n".join(repo.source[sym.path].splitlines()[sym.start - 1:sym.end])
        toks = tokenize_text(text)
        if not toks:
            continue
        sids.append(sid)
        docs.append(Counter(toks))
    if not docs:
        return []
    lengths = [max(1, sum(d.values())) for d in docs]
    scores = BM25(docs, lengths).score_query(terms)
    order = sorted(range(len(sids)), key=lambda i: (-scores[i], i))[:FUNC_TOP]
    seen, projection = set(), []
    for i in order:
        path = repo.symbols[sids[i]].path
        if path in seen:
            continue
        seen.add(path)
        if path in pool_set:
            projection.append(path)
    return projection


def forward_imports(repo, allowed):
    """Directed seed -> imported file. file_imports is symmetric and cannot be used (095)."""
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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--all", action="store_true",
                    help="run all 299 tasks, not only the 42 S1 misses")
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"]
                 for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}

    if a.all:
        todo = sorted(iid for iid in frozen
                      if iid in snapshots and iid in issues and iid in singles)
    else:
        todo = sorted(iid for iid, r in frozen.items()
                      if set(r["gold_files"]) - set(r["files"][:SEEDS])
                      and iid in snapshots and iid in issues and iid in singles)
    if a.limit:
        todo = todo[:a.limit]

    rows_path = OUT / "rows.jsonl"
    done = set()
    if rows_path.exists():
        done = {json.loads(l)["iid"] for l in open(rows_path, encoding="utf-8")}

    started = time.monotonic()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files "
                      "(version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(todo, 1):
            if iid in done:
                continue
            seeds = frozen[iid]["files"][:SEEDS]
            seed_set = set(seeds)
            gold = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set]
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(
                four + [coverage.analysis.clean(singles[iid]["files"])])
            pool = ranking[SEEDS:POOL_END]
            pool_set = set(pool)

            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}

                # arm 1: S1 continuation
                sr = pool[:PICKS]

                # arm 2: repository-wide function order projection (top-400 functions -> files)
                proj = function_projection(repo, terms, pool_set)[:PICKS]
                if len(proj) < PICKS:
                    for p in pool:
                        if len(proj) >= PICKS:
                            break
                        if p not in proj:
                            proj.append(p)

                # arm 3: directed forward imports from the seeds, pool members by S1 order
                adj = forward_imports(repo, allowed)
                frontier = set()
                for s in seeds:
                    frontier |= adj.get(s, set())
                frontier -= seed_set
                frontier &= pool_set
                di = [p for p in pool if p in frontier][:PICKS]
                if len(di) < PICKS:
                    for p in pool:
                        if len(di) >= PICKS:
                            break
                        if p not in di:
                            di.append(p)

                picks = {"sr_next5": sr, "func_proj": proj, "dir_import": di}
                record = {
                    "iid": iid,
                    "gold": gold,
                    "pool_size": len(pool),
                    "frontier_in_pool": len(frontier),
                    "arms": {
                        "sr_next5": {"picks": sr, "hit": bool(set(sr) & set(gold))},
                        "func_proj": {"picks": proj, "hit": bool(set(proj) & set(gold))},
                        "dir_import": {"picks": di, "hit": bool(set(di) & set(gold))},
                    },
                    "gold_s1_rank": next((i + 1 for i, p in enumerate(ranking) if p in gold),
                                         None),
                }
            finally:
                del repo
                gc.collect()
            del stats, four, ranking
            gc.collect()
            with rows_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            memguard.check(2400, iid)
            if n == 1 or n % 10 == 0 or n == len(todo):
                el = time.monotonic() - started
                print(f"  {n}/{len(todo)} {iid} "
                      f"sr={record['arms']['sr_next5']['hit']} "
                      f"proj={record['arms']['func_proj']['hit']} "
                      f"di={record['arms']['dir_import']['hit']} "
                      f"rss={memguard.rss_mb():.0f}MiB {el:.0f}s", flush=True)

    rows = [json.loads(l) for l in open(rows_path, encoding="utf-8")]
    summary = {
        "tasks": len(rows),
        "scope": "all 299" if a.all else "42 S1 misses",
        "hits": {arm: sum(1 for r in rows if r["arms"][arm]["hit"]) for arm in ARMS},
        "frontier_in_pool_median": sorted(r["frontier_in_pool"] for r in rows)[len(rows) // 2],
        "gold_s1_rank_median": sorted(r["gold_s1_rank"] for r in rows
                                      if r["gold_s1_rank"])[len(rows) // 2]
        if any(r["gold_s1_rank"] for r in rows) else None,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
