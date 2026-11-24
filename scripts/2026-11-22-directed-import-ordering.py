"""096 zero-call: order the CORRECTED (directed) import pool and compare by lift.

095 found that 093 and 094 read `Repository.file_imports`, which curaloc.py:113-114 builds
symmetrically. Their pool therefore contained every file that imports a seed - the reverse
dependency direction - inflating the median from 45 to 111.5 and covering 30 instead of 27.

094 then compared absolute hit counts across pools (8 at median 35 against 7 at median 111.5)
and concluded the wider channel was worse. That comparison is invalid: random expectation
moves with pool size, from 2.96 to 1.66, so the wider channel was actually 4.2x over random
against the narrow channel's 2.7x.

So every arm here reports hits, random expectation and LIFT, and lift is the primary
criterion. This pool has median 45 against 086's 35, which is close enough to compare.

  import_names  PRIMARY. Distinct imported names arriving from all seeds.
  import_seeds  distinct seed files importing the candidate.
  specificity   sum 1/(files defining the name), 079's `spec`.
  pagerank      induced subgraph over seeds + forward neighbours.
  s1_rank       the free ordering; the baseline that has to be beaten.
  combined      mean percentile of import_names and s1_rank.

The 086 call-channel reading is recomputed here as a regression check, so both channels are
measured in one run with one lift definition.

No model calls.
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

spec = importlib.util.spec_from_file_location("cov096", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind096", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
STATS = ROOT / "runs/s2-recovery/080-centrality-baseline/20261121-seeds42/stats-cache.sqlite3"
OUT = ROOT / "runs/s2-recovery/096-directed-import-ordering/20261122-lift42"
TOPK = 5
ARMS = ("import_names", "import_seeds", "specificity", "pagerank", "s1_rank", "combined")
PRIMARY = "import_names"
DAMPING, PR_ITER = 0.85, 40


def tail(name):
    return name.rsplit(".", 1)[-1]


def pagerank(adjacency, nodes):
    n = len(nodes)
    if not n:
        return {}
    rank = dict.fromkeys(nodes, 1.0 / n)
    for _ in range(PR_ITER):
        nxt = {}
        dangling = 0.0
        for node in nodes:
            nxt[node] = (1.0 - DAMPING) / n
            if not adjacency[node]:
                dangling += rank[node]
        for node in nodes:
            if not adjacency[node]:
                continue
            share = DAMPING * rank[node] / len(adjacency[node])
            for other in adjacency[node]:
                nxt[other] += share
        if dangling:
            add = DAMPING * dangling / n
            for node in nodes:
                nxt[node] += add
        rank = nxt
    return rank


def forward_imports(repo, allowed):
    """Directed seed -> imported file. `file_imports` is symmetric and cannot be used."""
    modules = binding.module_index(repo.source)
    table_cache, forward = {}, defaultdict(set)
    for path in repo.source:
        if path not in allowed or path.endswith("/__init__.py"):
            continue
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(path, "")), path)
        except SyntaxError:
            continue
        table_cache[path] = table
        for local, dotted in table.items():
            for q in binding.resolve_module(dotted, modules):
                if q != path and q in allowed:
                    forward[path].add(q)
    return forward, table_cache, modules


def call_frontier(repo, seeds, seed_set, allowed, modules):
    """079's frontier, for the regression check."""
    calls, callee_names, caller_funcs = set(), defaultdict(set), defaultdict(set)
    for p in seeds:
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            continue
        for sid in repo.by_file.get(p, []):
            symbol = repo.symbols[sid]
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q != p and q not in seed_set and q in allowed \
                            and not q.endswith("/__init__.py"):
                        calls.add(q)
                        callee_names[q].add(tail(callee))
                        caller_funcs[q].add(symbol.name)
    return calls, callee_names, caller_funcs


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
    log = (OUT / "rows.jsonl").open("w", encoding="utf-8")
    rows = []
    try:
        with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
                sqlite3.connect(STATS) as cache:
            for n, iid in enumerate(missed, 1):
                seeds = frozen[iid]["files"][:10]
                seed_set = set(seeds)
                target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set][0]
                stats = coverage.file_statistics(connection, cache, snapshots[iid])
                four = coverage.four_routes(*stats, coverage.tokenize_text(
                    issues[iid]["problem_statement"]))
                ranking = coverage.analysis.rrf(
                    four + [coverage.analysis.clean(singles[iid]["files"])])
                s1_rank = {p: i + 1 for i, p in enumerate(ranking)}

                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    forward, tables, modules = forward_imports(repo, allowed)

                    names, sources = defaultdict(set), defaultdict(set)
                    for p in seeds:
                        table = tables.get(p, {})
                        for local, dotted in table.items():
                            for q in binding.resolve_module(dotted, modules):
                                if q == p or q in seed_set or q not in allowed \
                                        or q.endswith("/__init__.py"):
                                    continue
                                names[q].add(tail(local))
                                sources[q].add(p)
                    pool = set(sources)

                    owners = defaultdict(set)
                    for sym in repo.symbols.values():
                        owners[tail(sym.name)].add(sym.path)
                    spec_w = {q: sum(1.0 / len(owners[t]) for t in names[q] if t in owners)
                              for q in pool}
                    adjacency = defaultdict(set)
                    for p in seeds:
                        for q in forward.get(p, set()):
                            if q in pool:
                                adjacency[p].add(q)
                                adjacency[q].add(p)
                    pr = pagerank(adjacency, sorted(pool | seed_set))

                    calls, callee_names, caller_funcs = call_frontier(
                        repo, seeds, seed_set, allowed, modules)

                    entry = {"iid": iid, "target": target, "pool": len(pool),
                             "call_pool": len(calls), "ranks": {}, "call_ranks": {}}
                    if pool:
                        scores = {
                            "import_names": {q: len(names[q]) for q in pool},
                            "import_seeds": {q: len(sources[q]) for q in pool},
                            "specificity": {q: spec_w[q] for q in pool},
                            "pagerank": {q: pr.get(q, 0.0) for q in pool},
                            "s1_rank": {q: -s1_rank.get(q, 10 ** 9) for q in pool},
                        }
                        entry["target_in"] = target in pool
                        for arm, sc in scores.items():
                            order = sorted(pool, key=lambda q: (-sc[q], q))
                            entry["ranks"][arm] = (order.index(target) + 1
                                                   if target in pool else None)
                        if target in pool:
                            pct = {arm: entry["ranks"][arm] / max(1, len(pool))
                                   for arm in ("import_names", "s1_rank")}
                            entry["ranks"]["combined"] = round(
                                statistics.mean(pct.values()) * len(pool), 3)
                        else:
                            entry["ranks"]["combined"] = None
                    if calls:
                        entry["call_target_in"] = target in calls
                        order = sorted(calls, key=lambda q: (-len(callee_names[q]), q))
                        entry["call_ranks"]["callee_count"] = (
                            order.index(target) + 1 if target in calls else None)
                        order2 = sorted(calls, key=lambda q: (-len(caller_funcs[q]), q))
                        entry["call_ranks"]["caller_count"] = (
                            order2.index(target) + 1 if target in calls else None)
                    rows.append(entry)
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    log.flush()
                    memguard.check(2400, iid)
                finally:
                    del repo
                    gc.collect()
                if n == 1 or n % 7 == 0 or n == len(missed):
                    e = rows[-1]
                    print(f"{n}/{len(missed)} {e['iid']} pool={e['pool']} "
                          f"call={e['call_pool']} in={e.get('target_in')} "
                          f"names={e['ranks'].get('import_names')} "
                          f"s1={e['ranks'].get('s1_rank')} "
                          f"cc={e['call_ranks'].get('callee_count')} "
                          f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        log.close()

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    def block(rows_, pool_key, rank_key, arms, in_key):
        vals = [r for r in rows_ if r.get(pool_key)]
        covered = [r for r in vals if r.get(in_key)]
        exp = sum(5.0 / r[pool_key] for r in covered)
        out = {"covered": len(covered), "pool_median": med([r[pool_key] for r in vals]),
               "random_expected": round(exp, 3), "arms": {}}
        for arm in arms:
            finite = [r[rank_key][arm] for r in covered if r[rank_key].get(arm) is not None]
            hits = sum(1 for x in finite if x <= TOPK)
            out["arms"][arm] = {
                "role": "primary" if arm == PRIMARY else "control",
                "hits": hits,
                "lift": round(hits / exp, 3) if exp else None,
                "median_rank": med(finite),
                "top1": sum(1 for x in finite if x <= 1),
                "rank_le_20": sum(1 for x in finite if x <= 20),
            }
        return out

    summary = {"tasks": len(rows), "primary": PRIMARY, "topk": TOPK,
               "criterion": "lift = hits / random_expected; absolute hits are not comparable across pools"}
    summary["import_channel"] = block(rows, "pool", "ranks", ARMS, "target_in")
    summary["call_channel_regression"] = block(
        rows, "call_pool", "call_ranks", ("callee_count", "caller_count"), "call_target_in")
    summary["call_only"] = sum(1 for r in rows
                               if r.get("call_target_in") and not r.get("target_in"))
    summary["import_only"] = sum(1 for r in rows
                                 if r.get("target_in") and not r.get("call_target_in"))
    bands = [(0, 40), (41, 70), (71, 10 ** 9)]
    summary["size_bands"] = {}
    for lo, hi in bands:
        label = f"{lo}-{hi if hi < 10 ** 9 else 'max'}"
        sel = [r for r in rows if r.get("pool") and lo <= r["pool"] <= hi]
        cov = [r for r in sel if r.get("target_in")]
        exp = sum(5.0 / r["pool"] for r in cov)
        hits = sum(1 for r in cov
                   if (r["ranks"].get(PRIMARY) or 10 ** 9) <= TOPK)
        summary["size_bands"][label] = {
            "tasks": len(sel), "covered": len(cov), "hits_primary": hits,
            "random_expected": round(exp, 3),
            "lift": round(hits / exp, 3) if exp else None}
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
