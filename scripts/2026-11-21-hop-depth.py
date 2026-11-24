"""085 zero-call: what does going 2 hops actually buy, and what does it cost?

079/081 use one hop: files the ten seeds call directly. Coverage is 19/42, and 082 showed
every one of those 19 targets sits inside S1 ranks 11-300, so the channel promotes deep
pool files rather than reaching unseen ones.

The 23 remaining tasks are the open question. Two-hop reach would pull in files the
neighbours call, which plausibly contains the fix in "seed reads the dispatcher, fix is in
the handler" cases. But 080 showed the sorting power comes from a SMALL neighbourhood
(target ranks median 2.5 among ~35 candidates). Widening the neighbourhood may buy recall
and lose ordering at the same time - a trade that only measurement can settle.

Reported per hop depth d in 1..3:
  size        candidate count (median, max)
  coverage    tasks whose target enters the set at this depth
  ordering    for covered tasks, the target's PageRank rank inside the set, and recall@5
  budget      whether a five-slot answer still fits the 22K input cap with paths only

Also split by direction, because an undirected graph mixes two different relations:
  out  A calls B  (B is used BY the read code - the reason the frontier was built)
  both A<->B      (B mentions A as well)

No model calls. No snapshot loading beyond what each task needs, freed per task.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from collections import defaultdict, deque
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov085", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind085", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/085-hop-depth/20261121-hops42"
DEPTHS = (1, 2, 3)
TOPK = 5
INPUT_CAP = 22000
DAMPING, PR_ITER = 0.85, 40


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


def all_out_edges(repo, modules):
    """Directed file-level call graph over the whole repository.

    One-hop needs only the seeds' own call sites, but a second hop has to leave the seed
    files behind, so the graph has to exist for every file. Built once per task from the
    symbols the repository already parsed.
    """
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    tables = {}
    edges = defaultdict(set)
    for path in allowed:
        if path.endswith("/__init__.py"):
            continue
        try:
            tables[path] = binding.bindings(coverage.ast.parse(repo.source.get(path, "")), path)
        except SyntaxError:
            continue
    for path in allowed:
        if path.endswith("/__init__.py") or path not in tables:
            continue
        table = tables[path]
        for sid in repo.by_file.get(path, []):
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q != path and q in allowed and not q.endswith("/__init__.py"):
                        edges[path].add(q)
    return edges, allowed


def file_graphs(repo, seeds, modules):
    """Directed file-level call graph from the seeds' own call sites, plus the reverse."""
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    out_edges = defaultdict(set)
    for p in seeds:
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            table = {}
        for sid in repo.by_file.get(p, []):
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q != p and q in allowed and not q.endswith("/__init__.py"):
                        out_edges[p].add(q)
    return out_edges, allowed


def bfs_levels(starts, out_edges, reverse, max_depth, cap=4000):
    """BFS over out-edges, optionally also traversing inbound edges, excluding the seeds.

    `cap` bounds the candidate set. A two-hop set over a whole repository can grow past
    anything a five-slot answer can use, so the width is recorded rather than pretended.
    """
    in_edges = defaultdict(set)
    if reverse:
        for src, targets in out_edges.items():
            for dst in targets:
                in_edges[dst].add(src)
    levels = {}
    seen = set(starts)
    frontier = set(starts)
    for depth in range(1, max_depth + 1):
        nxt = set()
        for node in frontier:
            nxt |= out_edges.get(node, set())
            if reverse:
                nxt |= in_edges.get(node, set())
        nxt -= seen
        if len(seen) + len(nxt) > cap:
            nxt = set(sorted(nxt)[:max(0, cap - len(seen))])
        levels[depth] = set(nxt)
        seen |= nxt
        frontier = nxt
        if not nxt:
            break
    return levels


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
                out_edges, allowed = all_out_edges(repo, modules)
                entry = {"iid": iid, "target": target, "variants": {}}
                for name, reverse in (("out", False), ("both", True)):
                    levels = bfs_levels(seeds, out_edges, reverse, max(DEPTHS))
                    cumulative = set()
                    for depth in DEPTHS:
                        cumulative |= levels.get(depth, set())
                        if not cumulative:
                            entry["variants"][f"{name}{depth}"] = None
                            continue
                        # rank the cumulative set by PageRank over the induced subgraph
                        nodes = sorted(cumulative | set(seeds))
                        node_set = set(nodes)
                        adjacency = defaultdict(set)
                        for src, targets in out_edges.items():
                            for dst in targets:
                                if src in node_set and dst in node_set:
                                    adjacency[src].add(dst)
                                    if reverse:
                                        adjacency[dst].add(src)
                        pr = pagerank(adjacency, nodes)
                        ranked = sorted(cumulative, key=lambda q: (-pr.get(q, 0.0), q))
                        rank = ranked.index(target) + 1 if target in cumulative else None
                        # with reverse edges the subgraph ignores direction, so build it
                        # symmetrically for that variant only
                        path_tokens = sum(len(p) for p in ranked) // 4
                        entry["variants"][f"{name}{depth}"] = {
                            "size": len(cumulative),
                            "target_in": target in cumulative,
                            "rank": rank,
                            "hit5": rank is not None and rank <= TOPK,
                            "char_estimate": path_tokens,
                            "fits_cap": path_tokens <= INPUT_CAP,
                        }
                rows.append(entry)
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                v = rows[-1]["variants"]
                print(f"{n}/{len(missed)} {iid} "
                      f"out1={v['out1']['size'] if v['out1'] else 0} "
                      f"out2={v['out2']['size'] if v['out2'] else 0} "
                      f"both2={v['both2']['size'] if v['both2'] else 0} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    summary = {"tasks": len(rows), "variants": {}}
    for key in sorted(rows[0]["variants"]):
        vals = [r["variants"][key] for r in rows if r["variants"][key]]
        if not vals:
            continue
        summary["variants"][key] = {
            "coverage": sum(1 for v in vals if v["target_in"]),
            "median_size": med([v["size"] for v in vals]),
            "max_size": max(v["size"] for v in vals),
            "hit5": sum(1 for v in vals if v["hit5"]),
            "median_rank_when_covered": med([v["rank"] for v in vals]),
            "max_char_estimate": max(v["char_estimate"] for v in vals),
            "all_fit_cap": all(v["fits_cap"] for v in vals),
        }
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
