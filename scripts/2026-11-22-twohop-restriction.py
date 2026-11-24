"""091 zero-call: restrict the second hop instead of re-ordering it.

085/088 settled that two hops is not an ordering problem. 088 tried four orderings over the
unrestricted two-hop pool and the five depth-2 targets landed at ranks 15, 16, 49, 21, 31.
depth_first cannot help by construction: a hop-1 layer of 20 members pushes every hop-2
candidate past slot 5 before it is even considered.

So the lever is admission, not order. This keeps the ordering rule fixed at dw_callee (088's
pre-declared primary) and only changes which depth-2 nodes enter.

The distinction that motivates the rules: a hop-1 call site lives in a seed file we have
read, so it is first-hand evidence whose existence is verifiable by construction. A hop-2
call site lives in a file we have not read, so it is second-hand and needs corroboration
before it means anything. Four admission rules, each removing one class of non-evidence:

  all           the 088 pool. Control.
  backed        PRIMARY. The hop-2 edge must land on a name the candidate file itself
                defines. Otherwise resolve_module landed on a module, not on behaviour -
                079 counted these as `unbacked` edges and never used them.
  unique        The hop-2 call name has exactly one defining file in the repository and it
                is this candidate. A name defined in fifty files points nowhere (079 `spec`).
  corroborated  At least two distinct hop-1 files point at the candidate. One second-hand
                edge is noise; two independent ones are a pattern.
  strict        all three.

Hop 1 is untouched in every variant. Its seeds' call sites are first-hand evidence, and
re-filtering them would change the membership of the 18 tasks already covered, which makes
the comparison unattributable.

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

spec = importlib.util.spec_from_file_location("cov091", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind091", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/091-twohop-restriction/20261122-restrict42"
TOPK = 5
MAX_DEPTH = 2
CAP = 2000
VARIANTS = ("all", "backed", "unique", "corroborated", "strict")
PRIMARY = "backed"


def tail(name):
    return name.rsplit(".", 1)[-1]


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
                    records.append((path, q, tail(callee)))
    return records, allowed


def reachable(seeds, records, max_depth):
    """BFS levels over caller->callee records, plus the per-file depth."""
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
    return depth, levels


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
    log = (OUT / "rows.jsonl").open("w", encoding="utf-8")
    rows = []
    try:
        with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
            for n, iid in enumerate(missed, 1):
                seeds = frozen[iid]["files"][:10]
                seed_set = set(seeds)
                target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set][0]
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    modules = binding.module_index(repo.source)
                    records, allowed = call_records(repo, modules)
                    depth, levels = reachable(seeds, records, MAX_DEPTH)
                    depth1 = levels.get(1, set())
                    depth2 = levels.get(2, set())

                    # dw_callee over the unrestricted pool: identical for every variant, so
                    # the variants differ only in membership
                    dw = defaultdict(float)
                    seen_pair = set()
                    for src, dst, name in records:
                        if src not in depth or depth.get(dst, 0) == 0:
                            continue
                        key = (dst, name)
                        if key in seen_pair:
                            continue
                        seen_pair.add(key)
                        dw[dst] += 1.0 / (depth[src] + 1)

                    # names each file actually defines, and how many files define each name
                    defined = defaultdict(set)
                    owners = defaultdict(set)
                    for sym in repo.symbols.values():
                        t = tail(sym.name)
                        defined[sym.path].add(t)
                        owners[t].add(sym.path)

                    # the hop-2 edges: callers at depth 1 pointing into a depth-2 file
                    hop2 = defaultdict(list)
                    for src, dst, name in records:
                        if depth.get(src) == 1 and depth.get(dst) == 2:
                            hop2[dst].append((src, name))

                    admit = {}
                    for q in depth2:
                        edges = hop2.get(q, ())
                        backed = any(name in defined.get(q, ()) for _, name in edges)
                        unique = any(len(owners.get(name, ())) == 1 and q in owners[name]
                                     for _, name in edges)
                        corroborated = len({src for src, _ in edges}) >= 2
                        admit[q] = {"backed": backed, "unique": unique,
                                    "corroborated": corroborated,
                                    "strict": backed and unique and corroborated}

                    kept = {"all": set(depth2)}
                    for v in ("backed", "unique", "corroborated", "strict"):
                        kept[v] = {q for q in depth2 if admit[q][v]}

                    entry = {"iid": iid, "target": target,
                             "depth1": len(depth1), "depth2": len(depth2),
                             "target_depth": depth.get(target), "variants": {}}
                    for v in VARIANTS:
                        pool = set(depth1) | kept[v]
                        if not pool:
                            entry["variants"][v] = None
                            continue
                        order = sorted(pool, key=lambda q: (-dw[q], depth.get(q, 9), q))
                        rank = order.index(target) + 1 if target in pool else None
                        entry["variants"][v] = {
                            "in": target in pool,
                            "size": len(pool),
                            "kept_depth2": len(kept[v]),
                            "rank": rank,
                            "hit5": rank is not None and rank <= TOPK,
                        }
                    rows.append(entry)
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    log.flush()
                    memguard.check(2400, iid)
                finally:
                    del repo
                    gc.collect()
                if n == 1 or n % 7 == 0 or n == len(missed):
                    v = rows[-1]["variants"]
                    print(f"{n}/{len(missed)} {iid} d1={rows[-1]['depth1']} "
                          f"d2={rows[-1]['depth2']} "
                          + " ".join(f"{k}={v[k]['kept_depth2'] if v[k] else 0}" for k in VARIANTS)
                          + f" rss={memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        log.close()

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    summary = {"tasks": len(rows), "primary": PRIMARY, "topk": TOPK, "variants": {}}
    d2_targets = [r for r in rows if r["target_depth"] == 2]
    for v in VARIANTS:
        vals = [r["variants"][v] for r in rows if r["variants"].get(v)]
        if not vals:
            continue
        covered = [x for x in vals if x["in"]]
        full = [r["variants"]["all"] for r in rows if r["variants"].get("all")]
        summary["variants"][v] = {
            "role": "primary" if v == PRIMARY else "control",
            "coverage": len(covered),
            "hit5": sum(1 for x in covered if x["hit5"]),
            "median_rank_when_covered": med([x["rank"] for x in covered]),
            "median_pool": med([x["size"] for x in vals]),
            "median_kept_depth2": med([x["kept_depth2"] for x in vals]),
            "retention_vs_all": round(
                med([x["kept_depth2"] for x in vals]) / max(1, med([x["kept_depth2"] for x in full])), 4)
            if med([x["kept_depth2"] for x in vals]) is not None else None,
            "depth2_targets_alive": sum(1 for r in d2_targets
                                        if r["variants"].get(v) and r["variants"][v]["in"]),
        }
    summary["depth2_targets"] = len(d2_targets)
    summary["depth2_target_detail"] = [
        {"iid": r["iid"],
         "ranks": {v: (r["variants"][v] or {}).get("rank") for v in VARIANTS},
         "alive": {v: bool((r["variants"][v] or {}).get("in")) for v in VARIANTS}}
        for r in d2_targets]
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
