"""088 zero-call: at two hops, can a better ordering recover what PageRank loses?

085 settled the trade at two hops: coverage rises (one hop 18-19, two hops 23, both-direction
two hops 33) but recall@5 stays at 4-5, because the candidate set grows and PageRank's
target rank slides from 12.5 to 16 (or 44 undirected). So the question is not "does two hops
reach more", it does, but "does a better ordering spend that coverage".

086/087 showed ordering is the lever at one hop: distinct callee-name count scored 8/42
where PageRank scored 3/42, and the gain was not a file-size artefact (normalising by size
collapsed it to 2 and 1).

Primary strategy is declared BEFORE any result is seen, to avoid the "best of N arms after
seeing gold" error:

  dw_callee    PRIMARY. For each candidate, sum 1/depth(caller) over DISTINCT callee names
               landing in it, where a seed caller has depth 0 and a file reached at hop d
               has depth d. Rationale is structural, not fitted: a call from a seed is
               direct evidence from code we have read; a call from a file we have not read
               is second hand, and should count for less.

Diagnostics, reported as controls, not as candidates for selection:
  depth_first  all depth-1 candidates before any depth-2, callee-count within each layer
  callee_all   distinct callee names from every caller in the set, depth ignored
  pagerank     what 081 used, the reading that needs explaining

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

spec = importlib.util.spec_from_file_location("cov088", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind088", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/088-twohop-order/20261121-orders42"
TOPK = 5
MAX_DEPTH = 2
CAP = 2000
DAMPING, PR_ITER = 0.85, 40
STRATEGIES = ("dw_callee", "depth_first", "callee_all", "pagerank")
PRIMARY = "dw_callee"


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


def call_records(repo, modules):
    """Every resolvable call in the repository as (caller_file, callee_file, callee_name)."""
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    tables = {}
    for path in allowed:
        if path.endswith("/__init__.py"):
            continue
        try:
            tables[path] = binding.bindings(coverage.ast.parse(repo.source.get(path, "")), path)
        except SyntaxError:
            continue
    records = []
    for path, table in tables.items():
        for sid in repo.by_file.get(path, []):
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q == path or q not in allowed or q.endswith("/__init__.py"):
                        continue
                    records.append((path, q, callee.rsplit(".", 1)[-1]))
    return records, allowed


def reachable(seeds, records, allowed, max_depth):
    """BFS levels over the caller->callee records, plus the per-file depth."""
    out = defaultdict(set)
    for src, dst, _ in records:
        out[src].add(dst)
    depth = {s: 0 for s in seeds}
    frontier = set(seeds)
    levels = {}
    for d in range(1, max_depth + 1):
        nxt = set()
        for node in frontier:
            nxt |= out.get(node, set())
        nxt -= set(depth)
        if len(nxt) + len(depth) > CAP:
            nxt = set(sorted(nxt)[:max(0, CAP - len(depth))])
        levels[d] = set(nxt)
        for q in nxt:
            depth[q] = d
        frontier = nxt
        if not nxt:
            break
    return depth, levels, out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--depth", type=int, default=MAX_DEPTH)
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
                modules = binding.module_index(repo.source)
                records, allowed = call_records(repo, modules)
                depth, levels, out = reachable(seeds, records, allowed, a.depth)
                pool = {q for q, d in depth.items() if d > 0}
                if not pool:
                    rows.append({"iid": iid, "pool": 0, "ranks": {}})
                    continue

                # dw_callee: distinct callee names weighted by 1/depth(caller)
                # a caller's depth is its distance from the seeds (seeds are 0)
                dw = defaultdict(float)
                seen_pair = set()
                for src, dst, name in records:
                    if src not in depth or dst not in pool:
                        continue
                    key = (dst, name)
                    if key in seen_pair:
                        continue
                    seen_pair.add(key)
                    dw[dst] += 1.0 / (depth[src] + 1)
                callee_all = defaultdict(float)
                seen2 = set()
                for src, dst, name in records:
                    if dst not in pool:
                        continue
                    key = (dst, name)
                    if key in seen2:
                        continue
                    seen2.add(key)
                    callee_all[dst] += 1.0

                adjacency = defaultdict(set)
                for src, dst, _ in records:
                    if (src in depth and dst in depth) or src in depth:
                        if src in depth and dst in depth:
                            adjacency[src].add(dst)
                            adjacency[dst].add(src)
                pr = pagerank(adjacency, sorted(depth))

                def rank_of(order):
                    return order.index(target) + 1 if target in order else None

                orders = {}
                orders["dw_callee"] = sorted(pool, key=lambda q: (-dw[q], depth[q], q))
                orders["callee_all"] = sorted(pool, key=lambda q: (-callee_all[q], depth[q], q))
                orders["depth_first"] = sorted(pool, key=lambda q: (depth[q], -callee_all[q], q))
                orders["pagerank"] = sorted(pool, key=lambda q: (-pr.get(q, 0.0), q))

                rows.append({
                    "iid": iid, "target": target, "pool": len(pool),
                    "depth1": len(levels.get(1, set())), "depth2": len(levels.get(2, set())),
                    "target_in": target in pool,
                    "target_depth": depth.get(target),
                    "ranks": {k: rank_of(v) for k, v in orders.items()},
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                r = rows[-1]
                print(f"{n}/{len(missed)} {iid} pool={r['pool']} d1={r.get('depth1')} "
                      f"d2={r.get('depth2')} ranks={r.get('ranks')}", flush=True)

    cov = [r for r in rows if r.get("target_in")]
    summary = {"tasks": len(rows), "covered": len(cov), "primary": PRIMARY,
               "depth": a.depth, "strategies": {}}
    for key in STRATEGIES:
        vals = [r["ranks"].get(key) for r in cov if r["ranks"].get(key)]
        summary["strategies"][key] = {
            "role": "primary" if key == PRIMARY else "control",
            "hit5": sum(1 for v in vals if v <= TOPK),
            "median_rank": statistics.median(vals) if vals else None,
            "top1": sum(1 for v in vals if v == 1),
            "rank_le_10": sum(1 for v in vals if v <= 10),
        }
    summary["pool"] = {"median": statistics.median([r["pool"] for r in rows if r["pool"]]),
                       "max": max(r["pool"] for r in rows if r["pool"])}
    summary["target_depth_histogram"] = {
        str(d): sum(1 for r in cov if r.get("target_depth") == d)
        for d in sorted({r.get("target_depth") for r in cov if r.get("target_depth")})}
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
