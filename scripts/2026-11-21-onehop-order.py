"""086 zero-call: on the one-hop candidate set, which structural signal actually ranks?

Settled so far:
  079/081  one hop covers 18-19/42. Two hops lifts coverage to 23-33 but recall@5 does not
           move (085), so recall is not the bottleneck - ordering is.
  082      every covered target sits inside S1 ranks 11-300; the channel promotes deep pool
           files, it does not reach unseen ones.
  084      the issue side is exhausted: a target is the pool's top issue-scorer in 1/42.

So the remaining lever is the order inside the one-hop set. 081 used PageRank there and got
5/42, but shipped two defects that made that reading uninterpretable:
  - the prompt called the order "not evidence", so the model was told to ignore it;
  - EDGE_CAP=4 truncated the per-candidate edge list, so a file called by 40 seeds and one
    called by 4 arrived looking identical.

This recomputes the real structural quantities with no truncation and compares orderings
by recall@5, all zero-call:

  pagerank        seed-subgraph PageRank (what 081 used)
  caller_count    distinct seed FUNCTIONS calling the file
  seed_count      distinct seed FILES calling the file
  callee_count    distinct called names landing in the file
  inout           caller_count plus the file's own out-degree (how much it delegates)
  combined        mean of per-task percentile ranks of caller_count and pagerank

For each: recall@5 and the target's rank inside the one-hop set, plus how often the
target is the single top-ranked candidate.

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

spec = importlib.util.spec_from_file_location("cov086", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind086", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/086-onehop-order/20261121-signals42"
TOPK = 5
DAMPING, PR_ITER = 0.85, 40
SIGNALS = ("pagerank", "caller_count", "seed_count", "callee_count", "inout", "combined")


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


def measure(repo, seeds, modules):
    """One-hop set with untruncated structural quantities."""
    seed_set = set(seeds)
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    tables = {}
    for p in seeds:
        try:
            tables[p] = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            tables[p] = {}
    out_edges = defaultdict(set)
    caller_funcs = defaultdict(set)   # candidate -> {(seed_file, function name)}
    caller_files = defaultdict(set)   # candidate -> {seed file}
    callee_names = defaultdict(set)   # candidate -> {called name}
    for p in seeds:
        table = tables[p]
        for sid in repo.by_file.get(p, []):
            symbol = repo.symbols[sid]
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                        continue
                    out_edges[p].add(q)
                    caller_funcs[q].add((p, symbol.name))
                    caller_files[q].add(p)
                    callee_names[q].add(callee.rsplit(".", 1)[-1])
    pool = set(caller_files)
    if not pool:
        return None
    adjacency = defaultdict(set)
    for src, targets in out_edges.items():
        for dst in targets:
            adjacency[src].add(dst)
            adjacency[dst].add(src)
    nodes = sorted(pool | seed_set)
    pr = pagerank(adjacency, nodes)
    # the candidate's own out-degree inside the one-hop picture
    own_out = {q: len(out_edges.get(q, ())) for q in pool}
    return {
        "pool": pool,
        "pagerank": {q: pr.get(q, 0.0) for q in pool},
        "caller_count": {q: len(caller_funcs[q]) for q in pool},
        "seed_count": {q: len(caller_files[q]) for q in pool},
        "callee_count": {q: len(callee_names[q]) for q in pool},
        "inout": {q: len(caller_funcs[q]) + own_out[q] for q in pool},
    }


def rank_of(scores, target, pool):
    order = sorted(pool, key=lambda q: (-scores[q], q))
    return order.index(target) + 1 if target in order else None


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
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)][0]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                modules = binding.module_index(repo.source)
                data = measure(repo, seeds, modules)
                if data is None:
                    rows.append({"iid": iid, "target": target, "pool": 0, "ranks": {}})
                    continue
                pool = data["pool"]
                ranks = {s: rank_of(data[s], target, pool) for s in
                         ("pagerank", "caller_count", "seed_count", "callee_count", "inout")}
                # combined: mean of percentile ranks, lower is better
                if target in pool:
                    pct = {}
                    for s in ("caller_count", "pagerank"):
                        r = ranks[s]
                        pct[s] = r / max(1, len(pool))
                    ranks["combined"] = round(statistics.mean(pct.values()) * len(pool), 3)
                else:
                    ranks["combined"] = None
                rows.append({
                    "iid": iid, "target": target, "pool": len(pool),
                    "ranks": ranks,
                    "target_in": target in pool,
                    "spread": {s: {"min": min(data[s].values()), "max": max(data[s].values()),
                                   "distinct": len(set(data[s].values()))}
                               for s in ("caller_count", "seed_count", "callee_count")},
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} pool={rows[-1]['pool']} "
                      f"pr={rows[-1]['ranks'].get('pagerank')} "
                      f"cc={rows[-1]['ranks'].get('caller_count')}", flush=True)

    covered = [r for r in rows if r["target_in"]]
    summary = {
        "tasks": len(rows),
        "covered": len(covered),
        "median_pool": statistics.median([r["pool"] for r in rows if r["pool"]]),
        "signals": {},
    }
    for s in SIGNALS:
        vals = [r["ranks"].get(s) for r in covered]
        finite = [v for v in vals if v is not None]
        summary["signals"][s] = {
            "hit5": sum(1 for v in finite if v <= TOPK),
            "median_rank": statistics.median(finite) if finite else None,
            "top1": sum(1 for v in finite if v <= 1),
            "rank_le_10": sum(1 for v in finite if v <= 10),
        }
    summary["signal_spread"] = {
        s: {"median_distinct_values": statistics.median([r["spread"][s]["distinct"] for r in covered])
            if covered else None,
            "median_max": statistics.median([r["spread"][s]["max"] for r in covered])
            if covered else None}
        for s in ("caller_count", "seed_count", "callee_count")}
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
