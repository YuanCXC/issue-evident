"""092 zero-call: two hops cannot compete for a merged slot, so give it a quota.

091 closed one whole family of answers. Restricting which depth-2 nodes may enter -
by backed names, by unique owners, by corroboration, or all three - moved the pool from
52 to 36.5 and the surviving depth-2 targets from 5 to 1 while recall@5 stayed at 7. The
reason is arithmetic, not empirical: the depth-1 layer has median 34 members and minimum
12 across all 42 tasks, and the answer has 5 slots. A merged ordering can therefore never
place a depth-2 file, no matter how clean the depth-2 set is.

What 091 left standing is that depth-2 targets are not badly ranked *within their layer*.
sphinx-8627 has 20 depth-1 files ahead of a target that is first among the depth-2 files.
So the question is allocation, not admission.

Every arm spends exactly 5 files. The ordering rule inside each layer stays dw_callee
(088's pre-declared primary) for all arms.

  merged     091's `all`: pool everything, take the top 5. Regression check against 7.
  quota_5_0  pure one hop. 086 measured 8/42 for this; same-interface reproduction.
  quota_3_2  PRIMARY. Three from the read seed neighbourhood, two from one hop out.
  quota_4_1  conservative quota.
  quota_2_3  aggressive quota.

Spare slots are NOT backfilled across layers. Backfilling would silently turn the arm
back into a merged ordering, and the quota is the thing being measured.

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

spec = importlib.util.spec_from_file_location("cov092", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind092", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/092-twohop-quota/20261122-quota42"
TOPK = 5
MAX_DEPTH = 2
CAP = 2000
ARMS = {"merged": None, "quota_5_0": (5, 0), "quota_3_2": (3, 2),
        "quota_4_1": (4, 1), "quota_2_3": (2, 3)}
PRIMARY = "quota_3_2"


def tail(name):
    return name.rsplit(".", 1)[-1]


def call_records(repo, modules):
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
    return records


def reachable(seeds, records, max_depth):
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
                    records = call_records(repo, modules)
                    depth, levels = reachable(seeds, records, MAX_DEPTH)
                    layer1 = levels.get(1, set())
                    layer2 = levels.get(2, set())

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

                    order1 = sorted(layer1, key=lambda q: (-dw[q], q))
                    order2 = sorted(layer2, key=lambda q: (-dw[q], q))
                    pool = layer1 | layer2
                    order_all = sorted(pool, key=lambda q: (-dw[q], depth.get(q, 9), q))

                    entry = {"iid": iid, "target": target, "depth1": len(layer1),
                             "depth2": len(layer2), "target_depth": depth.get(target),
                             "target_rank_layer2": (order2.index(target) + 1
                                                    if target in layer2 else None),
                             "arms": {}}
                    for arm, spec_ in ARMS.items():
                        if arm == "merged":
                            picked = order_all[:TOPK]
                        else:
                            q1, q2 = spec_
                            picked = order1[:q1] + order2[:q2]
                            picked = picked[:TOPK]
                        if target in picked:
                            src_layer = depth.get(target)
                            entry["arms"][arm] = {"hit": True, "pos": picked.index(target) + 1,
                                                  "source": src_layer}
                        else:
                            entry["arms"][arm] = {"hit": False}
                    rows.append(entry)
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    log.flush()
                    memguard.check(2400, iid)
                finally:
                    del repo
                    gc.collect()
                if n == 1 or n % 7 == 0 or n == len(missed):
                    e = rows[-1]
                    print(f"{n}/{len(missed)} {e['iid']} d1={e['depth1']} d2={e['depth2']} "
                          f"tgt_layer={e['target_depth']} "
                          f"rank_in_l2={e['target_rank_layer2']} "
                          f"hits={' '.join(k for k, v in e['arms'].items() if v['hit'])} "
                          f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        log.close()

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    summary = {"tasks": len(rows), "primary": PRIMARY, "topk": TOPK, "arms": {}}
    for arm in ARMS:
        hits = [r for r in rows if r["arms"][arm]["hit"]]
        summary["arms"][arm] = {
            "role": "primary" if arm == PRIMARY else "control",
            "hit5": len(hits),
            "hit_from_depth1": sum(1 for r in hits if r["arms"][arm]["source"] == 1),
            "hit_from_depth2": sum(1 for r in hits if r["arms"][arm]["source"] == 2),
            "positions_of_hits": sorted(r["arms"][arm]["pos"] for r in hits),
        }
    d2 = [r for r in rows if r["target_depth"] == 2]
    summary["depth2_targets"] = len(d2)
    summary["depth2_rank_in_layer"] = [r["target_rank_layer2"] for r in d2]
    summary["depth2_detail"] = [
        {"iid": r["iid"], "rank_in_layer2": r["target_rank_layer2"], "depth1": r["depth1"],
         "arms_hit": [k for k, v in r["arms"].items() if v["hit"]]} for r in d2]
    summary["layer_sizes"] = {"depth1_median": med([r["depth1"] for r in rows]),
                              "depth1_min": min(r["depth1"] for r in rows),
                              "depth2_median": med([r["depth2"] for r in rows])}
    # quota feasibility: a 2-slot second layer is only spendable when the layer has members
    summary["quota_feasible"] = {
        "tasks_with_lt2_depth2": sum(1 for r in rows if r["depth2"] < 2),
        "tasks_with_lt1_depth2": sum(1 for r in rows if r["depth2"] < 1),
        "tasks_with_lt3_depth1": sum(1 for r in rows if r["depth1"] < 3),
    }
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
