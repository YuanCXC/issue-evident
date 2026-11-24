"""080 zero-call: is the 079 call-frontier channel just graph centrality in disguise?

079 got 7-8/42 by ranking the files the ten seeds call into. Two explanations fit that:

  指针说  some specific seed call points AT the target's definition, so better
          resolution and rarer names should help.  Both attempts to sharpen the
          pointer (specificity weighting, name-backed-edge filtering) scored 5/42,
          WORSE than a plain distinct-name count of 7. That is evidence against it.
  中心性说  the target file simply matters in the call graph, so any importance
          measure would surface it, and the seeds are incidental.

If 中心性 is true, no seed is needed: score every file by repository-wide centrality
and take the top 5. That is what this measures.

Four centrality measures, deliberately different in what they reward, so that a
positive result is not an artefact of one formula:

  in_degree    files whose symbols are called from elsewhere. Rewards reuse.
  out_degree   files that call into many others. Rewards dispatch/aggregation.
  pageant      PageRank over the call graph, undirected edges, damping 0.85.
  betweenness  fraction of shortest paths through the file. Rewards connectors.

Each is computed on the whole repository, and separately restricted to the files
reachable from the seeds, to see how much the seeds actually add.

Recall@5 over the same 42 tasks, compared against:
  - 079's seed-frontier numbers (7/42 names, 8/42 hub-free)
  - S1 continuation at ranks 11-15 (7/42)
  - random @5 expectation (5 files of ~290 pool = 1.7%)

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from collections import Counter, defaultdict, deque
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov080", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/080-centrality-baseline/20261121-seeds42"
TOPK = 5
POOL_END = 300
DAMPING = 0.85
PR_ITER = 40


def file_graph(repo, allowed):
    """Undirected file-level call graph, plus directed degrees."""
    out_edges = defaultdict(set)
    in_edges = defaultdict(set)
    for sid, targets in repo.calls.items():
        a = repo.symbols[sid].path
        for x in targets:
            b = repo.symbols[x].path
            if a == b or a not in allowed or b not in allowed:
                continue
            out_edges[a].add(b)
            in_edges[b].add(a)
    adjacency = defaultdict(set)
    for a, targets in out_edges.items():
        for b in targets:
            adjacency[a].add(b)
            adjacency[b].add(a)
    return adjacency, out_edges, in_edges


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


def betweenness(adjacency, nodes, sample=120, seed=17):
    """Brandes on unweighted undirected graph, with source sampling for cost."""
    rng = random.Random(seed)
    sources = nodes if len(nodes) <= sample else rng.sample(nodes, sample)
    bc = dict.fromkeys(nodes, 0.0)
    for s in sources:
        stack, preds = [], defaultdict(list)
        sigma = dict.fromkeys(nodes, 0.0)
        dist = dict.fromkeys(nodes, -1)
        sigma[s], dist[s] = 1.0, 0
        queue = deque([s])
        while queue:
            v = queue.popleft()
            stack.append(v)
            for w in adjacency[v]:
                if dist[w] < 0:
                    dist[w] = dist[v] + 1
                    queue.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    preds[w].append(v)
        delta = dict.fromkeys(nodes, 0.0)
        while stack:
            w = stack.pop()
            for v in preds[w]:
                if sigma[w]:
                    delta[v] += sigma[v] / sigma[w] * (1.0 + delta[w])
            if w != s:
                bc[w] += delta[w]
    scale = len(nodes) / max(1, len(sources))
    return {node: value * scale for node, value in bc.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sample", type=int, default=120)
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
            sqlite3.connect(OUT / "stats-cache.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            seed_set = set(seeds)
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set]
            # the pool the methods are judged on: S1 ranks 11-300, exactly as 079
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                target_path = target[0]
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                pool = [p for p in ranking[len(seeds):POOL_END] if p in allowed and p not in seed_set]
                pool_set = set(pool)
                adjacency, out_edges, in_edges = file_graph(repo, pool_set | seed_set)
                # the graph must be built over pool+seeds, but scored nodes are pool files
                nodes = sorted(pool_set | seed_set)
                pr = pagerank(adjacency, nodes)
                bc = betweenness(adjacency, nodes, sample=a.sample)
                scored = {
                    "in_degree": {q: len(in_edges[q]) for q in pool_set},
                    "out_degree": {q: len(out_edges[q]) for q in pool_set},
                    "pagerank": {q: pr.get(q, 0.0) for q in pool_set},
                    "betweenness": {q: bc.get(q, 0.0) for q in pool_set},
                }
                # seed-restricted variant: only files adjacent to a seed
                near = set()
                for p in seeds:
                    near |= adjacency[p]
                near &= pool_set
                scored["pagerank_near_seed"] = {q: pr.get(q, 0.0) for q in near}
                scored["betweenness_near_seed"] = {q: bc.get(q, 0.0) for q in near}

                # seed frontier, rebuilt here so this run stands alone:
                # pool files the seeds call into, minus re-export hubs
                frontier = set()
                for p in seeds:
                    frontier |= adjacency[p]
                frontier &= pool_set
                frontier = {q for q in frontier if not q.endswith("/__init__.py")}

                results = {}
                for name, values in scored.items():
                    if not values:
                        results[name] = {"hit": False, "rank": None, "overlap_frontier": 0}
                        continue
                    ranked = sorted(values, key=lambda q: (-values[q], q))
                    results[name] = {
                        "hit": target_path in ranked[:TOPK],
                        "rank": ranked.index(target_path) + 1 if target_path in ranked else None,
                        "in_top50": target_path in ranked[:50],
                        # how much of this measure's top-5 the seed frontier already
                        # contains: high means centrality is a proxy for the frontier
                        "overlap_frontier": len(set(ranked[:TOPK]) & frontier),
                        "frontier_size": len(frontier),
                    }
                rows.append({"iid": iid, "target": target_path, "pool": len(pool),
                             "near_seed": len(near), "results": results})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                bits = " ".join(f"{k[:6]}={'Y' if v['hit'] else 'n'}"
                                for k, v in results.items() if k in
                                ("in_degree", "out_degree", "pagerank", "betweenness"))
                print(f"{n}/{len(missed)} {iid} pool={len(pool)} {bits} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)

    med = lambda xs: statistics.median([x for x in xs if x is not None]) if any(
        x is not None for x in xs) else None
    summary = {"tasks": len(rows), "topk": TOPK, "measures": {}}
    for name in ("in_degree", "out_degree", "pagerank", "betweenness",
                 "pagerank_near_seed", "betweenness_near_seed"):
        hits = sum(1 for r in rows if r["results"][name]["hit"])
        ranks = [r["results"][name]["rank"] for r in rows]
        summary["measures"][name] = {
            "hits": hits,
            "median_rank_when_present": med(ranks),
            "in_top50": sum(1 for x in ranks if x is not None and x <= 50),
            "mean_frontier_overlap_in_top5": round(
                statistics.mean([r["results"][name]["overlap_frontier"] for r in rows]), 2),
        }
    summary["pool_median"] = med([r["pool"] for r in rows])
    summary["random_top5_expectation"] = sum(
        TOPK / max(1, r["pool"]) for r in rows)
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
