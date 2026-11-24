"""063 zero-call: locate the missed target among a 290-file pool using only the 10 read files.

Pool definition matches the user's framing: take the 4+1 fused S1 ranking, drop the 10
already-read seeds, keep the next 290 (ranks 11-300). Coverage measurement (061) shows
this pool contains the gold target for every one of the 299 tasks, so the question is
purely ordering: can the 10 read files rank the 290 so the target lands within the
5-file extra-read budget?

Arms are pure reorderings of the same pool:
  pool_order      baseline, the original 4+1 order (ranks 11-300)
  import_dist     import-graph distance from the seeds, nearest first
  seed_clue       seed code's own call/base/override targets resolved through imports
  issue_ident     pool file name/parts appearing as identifiers in the issue text
  issue_bm25      issue-text BM25 restricted to the pool
  combined        clue/distance first, then issue signals

Zero model calls. Gold is used only for post-hoc ranking measurement.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict, deque
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage063", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
ARMS = ("pool_order", "import_dist", "seed_clue", "issue_ident", "issue_bm25", "combined")
KS = (5, 10, 20, 50)


def import_binding(path, source, modules):
    """Local name -> unique target path from this file's own imports."""
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    bound = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return bound
    from importlib.util import resolve_name
    for node in ast.walk(tree):
        pairs = []
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    continue
            pairs += [(a.asname or a.name, f"{module}.{a.name}" if module else a.name)
                      for a in node.names if a.name != "*"]
        elif isinstance(node, ast.Import):
            pairs += [(a.asname or a.name.split(".")[0], a.name) for a in node.names]
        else:
            continue
        for local, full in pairs:
            targets = modules.get(full, set()) - {path}
            if len(targets) == 1:
                bound.setdefault(local, set()).add(next(iter(targets)))
    return bound


def clue_targets(repo, seed_paths, modules):
    """Files defining objects the seed code calls or inherits, resolved through imports."""
    seeds = set(seed_paths)
    hits = Counter()
    for path in sorted(seeds & set(repo.source)):
        bound = import_binding(path, repo.source[path], modules)
        for sid in repo.by_file.get(path, []):
            names = list(repo.raw_calls.get(sid, ())) + [b for b in repo.raw_bases.get(sid, ())]
            for name in names:
                if not name or name.startswith("self."):
                    continue
                head, _, rest = name.partition(".")
                targets = bound.get(head)
                if not targets:
                    continue
                target_path = next(iter(targets))
                if target_path in seeds:
                    continue
                if rest:
                    hit = repo.lookup.get((target_path, rest), [])
                    if len(hit) == 1:
                        hits[target_path] += 1
                else:
                    hits[target_path] += 1
    return hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--pool", type=int, default=290)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES)
               if r.get("status") == "ok" and r.get("files")}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    iids = sorted(frozen.keys() & singles.keys() & snapshots.keys() & issues.keys())
    if args.limit:
        iids = iids[:args.limit]
    out = ROOT / "runs/s2-recovery/063-pool-locate" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "experiment": "063-pool-locate", "mode": "zero-call pool-localisation",
        "tasks": len(iids), "model_calls": 0, "rss_limit_mb": 2400,
        "pool": f"4+1 fused ranking ranks 11-{10 + args.pool}, seeds are ranks 1-10",
        "arms": list(ARMS), "budget": "5 extra reads",
        "gold_use": "post-hoc ranking measurement only",
        "note": "gold is inside the pool for all 299 tasks per 061 coverage measurement"},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    started, peak = time.monotonic(), memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, iid in enumerate(iids, 1):
            if iid in done:
                continue
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = analysis.rrf(four + [analysis.clean(singles[iid]["files"])])
            seeds = list(frozen[iid]["files"][:10])
            pool = [p for p in ranking[len(seeds):len(seeds) + args.pool]]
            gold = list(dict.fromkeys(frozen[iid]["gold_files"])) or []
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                seed_set = set(seeds) & allowed
                modules = defaultdict(set)
                for p in repo.source:
                    module = Repository.module(p)
                    parts = module.split(".")
                    for cut in range(len(parts) - 1):
                        modules[".".join(parts[cut:])].add(p)
                    modules[module].add(p)
                # import distance from the seeds, bounded.
                dist = dict.fromkeys(seed_set, 0)
                pending = deque(seed_set)
                while pending:
                    p = pending.popleft()
                    if dist[p] >= 3:
                        continue
                    for q in repo.file_imports[p] & allowed:
                        if q not in dist:
                            dist[q] = dist[p] + 1
                            pending.append(q)
                clues = clue_targets(repo, seeds, modules)
                # issue identifier match: only the file's own module basename, not package path
                # segments. Matching whole path parts makes nearly every file match, since package
                # names (astropy, django, sympy) appear in most issue texts.
                ident = Counter(terms)
                paths = [p for p in pool if p in repo.source]
                bm25 = coverage.BM25(
                    [Counter(coverage.tokenize_text(repo.source[p])) for p in paths],
                    [max(1, len(coverage.tokenize_text(repo.source[p]))) for p in paths])
                content_score = dict(zip(paths, bm25.score_query(terms)))
                ident_hits, distance, clue_n = {}, {}, {}
                for p in pool:
                    stem = p.rsplit("/", 1)[-1].removesuffix(".py")
                    if stem == "__init__":
                        # A package initialiser is named by its package directory instead.
                        parts = p.removesuffix("/__init__.py").split("/")
                        stem = parts[-1] if parts else ""
                    pieces = {stem} | set(stem.split("_"))
                    ident_hits[p] = sum(1 for x in pieces if len(x) > 2 and x in ident)
                    distance[p] = dist.get(p)
                    clue_n[p] = clues.get(p, 0)
                def order(key, secondary=None):
                    base = list(pool)
                    if secondary:
                        base.sort(key=secondary)
                    return sorted(base, key=key)
                orderings = {
                    "pool_order": list(pool),
                    "import_dist": order(lambda p: (distance[p] is None, distance[p] or 99,
                                                    pool.index(p))),
                    "seed_clue": order(lambda p: (-clue_n[p], distance[p] is None,
                                                  distance[p] or 99, pool.index(p))),
                    "issue_ident": order(lambda p: (-ident_hits[p], pool.index(p))),
                    "issue_bm25": sorted(pool, key=lambda p: (-content_score.get(p, 0.0), pool.index(p))),
                }
                orderings["combined"] = sorted(
                    pool, key=lambda p: (-clue_n[p], distance[p] is None, distance[p] or 99,
                                         -ident_hits[p], -content_score.get(p, 0.0), pool.index(p)))
                arms = {}
                for arm, seq in orderings.items():
                    pos = {p: i + 1 for i, p in enumerate(seq)}
                    arms[arm] = {"gold_ranks": {g: pos.get(g) for g in gold},
                                 "hit_at": {str(k): sum(1 for g in gold if pos.get(g) and pos[g] <= k)
                                            for k in KS},
                                 "top5": seq[:5]}
                row = {"iid": iid, "pool_size": len(pool), "seeds": len(seeds),
                       "gold_files": gold,
                       "gold_in_pool": [g for g in gold if g in pool],
                       "gold_missed_by_s1": [g for g in gold if g not in set(seeds)],
                       "arms": arms,
                       "signal_sizes": {
                           "dist1": sum(1 for p in pool if distance[p] == 1),
                           "dist2": sum(1 for p in pool if distance[p] == 2),
                           "dist_ge3_or_none": sum(1 for p in pool if distance[p] is None or distance[p] >= 3),
                           "clue_files": sum(1 for p in pool if clue_n[p] > 0),
                           "ident_files": sum(1 for p in pool if ident_hits[p] > 0)}}
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            done[iid] = row
            del stats, four, ranking
            gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 25 == 0 or number == len(iids):
                print(f"{number}/{len(iids)} {iid} pool={len(pool)} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)

    records = [done[iid] for iid in iids]
    # The 42 tasks whose target S1 top-10 missed are the cohort of interest.
    missed = [r for r in records if r["gold_missed_by_s1"]]
    summary = {"tasks": len(records), "pool_target": args.pool,
               "tasks_with_gold_in_pool": sum(1 for r in records if r["gold_in_pool"]),
               "tasks_missed_by_s1": len(missed),
               "cohort_all": {}, "cohort_missed": {},
               "signal_sizes": {}, "elapsed_s": round(time.monotonic() - started, 1),
               "peak_rss_mb": round(peak, 1)}
    for cohort_name, cohort in (("cohort_all", records), ("cohort_missed", missed)):
        for arm in ARMS:
            summary[cohort_name][arm] = {
                str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in cohort) for k in KS}
            ranks = [v for r in cohort for v in r["arms"][arm]["gold_ranks"].values() if v]
            summary[cohort_name][arm]["gold_rank_median"] = statistics.median(ranks) if ranks else None
            summary[cohort_name][arm]["gold_rank_unreached"] = sum(
                1 for r in cohort for v in r["arms"][arm]["gold_ranks"].values() if v is None)
    for key in ("dist1", "dist2", "dist_ge3_or_none", "clue_files", "ident_files"):
        v = sorted(r["signal_sizes"][key] for r in records)
        summary["signal_sizes"][key] = {"median": statistics.median(v), "p90": v[int(0.9 * (len(v) - 1))],
                                        "max": v[-1], "mean": round(statistics.mean(v), 1)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()