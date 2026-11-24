"""094 zero-call: the import neighbourhood reaches 30/42, but can anything rank it?

093 established the arithmetic that invalidates part of the earlier framing:

    call frontier (what 079-092 all used)   covers 19/42
    import neighbourhood of the seeds       covers 30/42
    call_only                               0
    import_only                             11

A call is always preceded by an import, so the call frontier is a STRICT SUBSET of the
import neighbourhood. Six rounds fought over a ceiling that the chosen relation created.

The trade is real: the import pool has median 111.5 members against the call pool's 35.
086 measured 8/42 for distinct callee names inside a 33-member pool. Nothing says that
transfers to 111.

082 verified all 42 targets sit inside S1 ranks 11-300, so in this population a pool member
outside rank 300 cannot be the answer, and S1 already computed that ordering for free.
Filtering by it is free information, not a narrowed problem: it discards no target here.
Both pools are therefore reported, `full` and `pool300`, and the difference is itself a
reading - how much of the import pool's width is dead weight.

Orderings, all over the same pool, differing only in the score:

  import_names  PRIMARY. Distinct imported names arriving from all seeds, deduplicated.
                This is 086's callee_count transposed onto the import relation: the more
                different names the read code pulls from a file, the more behaviour lives
                there. The correspondence is structural, not fitted after the fact.
  import_seeds  how many distinct seed files import it. Breadth without name diversity.
  specificity   sum 1/(files defining the name) over distinct imported names. 079's `spec`.
  pagerank      induced-subgraph PageRank over seeds + neighbours, what 081 and 085 used.
  s1_rank       the free ordering: S1's own ranks. The honest baseline to beat.
  combined      mean percentile of import_names and s1_rank.

Pre-declared: if import_names does not beat s1_rank on either pool, the conclusion is that
the wider channel's ordering is unsolved and the import channel does not work in five slots.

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

spec = importlib.util.spec_from_file_location("cov094", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind094", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
STATS = ROOT / "runs/s2-recovery/080-centrality-baseline/20261121-seeds42/stats-cache.sqlite3"
OUT = ROOT / "runs/s2-recovery/094-import-ordering/20261122-order42"
TOPK = 5
S1_POOL = 300
POOLS = ("full", "pool300")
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


def imported_names(repo, seeds, allowed, seed_set):
    """Which names each seed imports from which file, and the resulting neighbour set.

    Uses the file's own import statements (binding.bindings), so `from x import a, b`
    contributes two names to x's file, and `import x.y as z` contributes the local name.
    Only imports that resolve to exactly one file inside `allowed` are counted; an import
    that names a package is already covered by the repository's own file_imports.
    """
    modules = binding.module_index(repo.source)
    names = defaultdict(set)     # candidate -> {imported local name}
    sources = defaultdict(set)   # candidate -> {seed file}
    for p in seeds:
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            continue
        for local, dotted in table.items():
            for q in binding.resolve_module(dotted, modules):
                if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                    continue
                names[q].add(tail(local))
                sources[q].add(p)
        # the repository's own undirected import edges, which also capture plain
        # `import pkg` statements whose module has a package __init__
        for q in repo.file_imports.get(p, set()):
            if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                continue
            sources[q].add(p)
    return names, sources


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
                # the frozen rows keep only the top 50, so the full S1 order has to be
                # rebuilt exactly as 082 did before any rank-300 filter can be applied
                stats = coverage.file_statistics(connection, cache, snapshots[iid])
                four = coverage.four_routes(*stats, coverage.tokenize_text(
                    issues[iid]["problem_statement"]))
                ranking = coverage.analysis.rrf(
                    four + [coverage.analysis.clean(singles[iid]["files"])])
                s1_rank = {p: i + 1 for i, p in enumerate(ranking)}
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    names, sources = imported_names(repo, seeds, allowed, seed_set)
                    full = set(sources)
                    if not full:
                        rows.append({"iid": iid, "target": target, "pools": {}})
                        continue

                    owners = defaultdict(set)
                    for sym in repo.symbols.values():
                        owners[tail(sym.name)].add(sym.path)
                    spec_w = {q: sum(1.0 / len(owners[t]) for t in names[q] if t in owners)
                              for q in full}

                    adjacency = defaultdict(set)
                    for p in seeds:
                        for q in repo.file_imports.get(p, set()):
                            if q in full:
                                adjacency[p].add(q)
                                adjacency[q].add(p)
                    pr = pagerank(adjacency, sorted(full | seed_set))

                    pools = {"full": full,
                             "pool300": {q for q in full if s1_rank.get(q, 10 ** 9) <= S1_POOL}}

                    entry = {"iid": iid, "target": target, "pools": {}}
                    for pool_name, pool in pools.items():
                        if not pool:
                            entry["pools"][pool_name] = {"size": 0}
                            continue
                        scores = {
                            "import_names": {q: len(names[q]) for q in pool},
                            "import_seeds": {q: len(sources[q]) for q in pool},
                            "specificity": {q: spec_w[q] for q in pool},
                            "pagerank": {q: pr.get(q, 0.0) for q in pool},
                            "s1_rank": {q: -s1_rank.get(q, 10 ** 9) for q in pool},
                        }
                        out = {"size": len(pool), "target_in": target in pool, "ranks": {}}
                        for arm, sc in scores.items():
                            order = sorted(pool, key=lambda q: (-sc[q], q))
                            out["ranks"][arm] = (order.index(target) + 1
                                                 if target in pool else None)
                        if target in pool:
                            pct = {}
                            for arm in ("import_names", "s1_rank"):
                                pct[arm] = out["ranks"][arm] / max(1, len(pool))
                            out["ranks"]["combined"] = round(
                                statistics.mean(pct.values()) * len(pool), 3)
                        else:
                            out["ranks"]["combined"] = None
                        entry["pools"][pool_name] = out
                    rows.append(entry)
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    log.flush()
                    memguard.check(2400, iid)
                finally:
                    del repo
                    gc.collect()
                if n == 1 or n % 7 == 0 or n == len(missed):
                    e = rows[-1]
                    f = e["pools"].get("full", {})
                    p3 = e["pools"].get("pool300", {})
                    print(f"{n}/{len(missed)} {e['iid']} full={f.get('size')} "
                          f"in={f.get('target_in')} "
                          f"names={f.get('ranks', {}).get('import_names')} "
                          f"s1={f.get('ranks', {}).get('s1_rank')} | "
                          f"p300={p3.get('size')} names={p3.get('ranks', {}).get('import_names')} "
                          f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        log.close()

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    summary = {"tasks": len(rows), "primary": PRIMARY, "topk": TOPK, "pools": {}}
    for pool_name in POOLS:
        vals = [r["pools"][pool_name] for r in rows if r["pools"].get(pool_name, {}).get("size")]
        covered = [v for v in vals if v["target_in"]]
        if not vals:
            continue
        block = {"covered": len(covered), "median_pool": med([v["size"] for v in vals]),
                 "arms": {}}
        for arm in ARMS:
            finite = [v["ranks"][arm] for v in covered if v["ranks"].get(arm) is not None]
            block["arms"][arm] = {
                "role": "primary" if arm == PRIMARY else "control",
                "hit5": sum(1 for x in finite if x <= TOPK),
                "median_rank": med(finite),
                "top1": sum(1 for x in finite if x <= 1),
                "rank_le_20": sum(1 for x in finite if x <= 20),
            }
        summary["pools"][pool_name] = block

    # does hit rate depend on pool size? report the three size bands for the primary arm
    bands = [(0, 74), (75, 233), (234, 10 ** 9)]
    band_stats = {}
    for lo, hi in bands:
        label = f"{lo}-{hi if hi < 10 ** 9 else 'max'}"
        sel = [r for r in rows
               if r["pools"].get("full", {}).get("size")
               and lo <= r["pools"]["full"]["size"] <= hi]
        cov = [r for r in sel if r["pools"]["full"]["target_in"]]
        band_stats[label] = {
            "tasks": len(sel), "covered": len(cov),
            "hit5_primary": sum(1 for r in cov
                                if (r["pools"]["full"]["ranks"].get(PRIMARY) or 10 ** 9) <= TOPK),
            "hit5_s1": sum(1 for r in cov
                           if (r["pools"]["full"]["ranks"].get("s1_rank") or 10 ** 9) <= TOPK),
        }
    summary["size_bands_full_pool"] = band_stats
    summary["import_only_coverage"] = sum(
        1 for r in rows if r["pools"].get("full", {}).get("target_in"))
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
