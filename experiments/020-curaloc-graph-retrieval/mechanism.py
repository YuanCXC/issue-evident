"""020 机制核对：为什么 `gap_gold = 0`。

必须核对的理由
--------------
40 题实测 `gap_gold = 0`（两臂皆 0），而 `unadmitted_gold = 15`。一个恒为 0 的数
在 018 已经吃过一次亏（fresh/covered 互斥导致构造性零），故这里不接受「0 就是 0」，
而是把它拆成一个可复算的机制：

  假设：`admit()` 产生的准入集在原图上是**近似闭合**的。
        若闭合，从准入集内部任何点出发，一跳几乎不可能落到准入集外；
        而 `unadmitted_gold` 按定义在准入集外，故 `gap ≈ 0` 是**结构后果**。

本脚本给出三件事，缺一不可：
  1. 闭合度：准入集出边中落到准入集外的比例（按 family 分）。
  2. 连通性：不限跳数，从**全部准入集符号**出发，`unadmitted_gold` 是否可达。
     若不可达，则这些 gold 与准入集不在同一连通分量——这时候「加跳数」救不了，
     必须靠**新起点**（新的检索入口），这正是用户提出「图作为检索器」的动机。
  3. 断连的具体形态：gold 自身度数、所属类是否被准入、同文件兄弟函数是否被准入。
     用来区分「gold 是孤岛」与「gold 所在的整个模块都没进入准入集」。

第 2 条是这个脚本存在的核心理由：它把「一跳不够」与「根本连不上」分开。
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/020-curaloc-graph-retrieval")]

import memguard
from curaloc import Repository
from pool import _is_test_path
from probe import FUNC_KINDS, neighbours, plan_starts, pool_record
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = "20261116T003720-siliconflow-lite300"


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def component(repo, starts, targets=None, cap=None):
    """从 starts 出发 BFS。返回 (seen, depth)。

    `depth` 只在传 `targets` 时记录（首个到达跳数），用于回答
    「不是连不上，而是几跳」——这两件事在结论里必须分开。
    """
    seen = set(starts)
    depth = {}
    queue = deque((sid, 0) for sid in seen)
    while queue:
        sid, level = queue.popleft()
        if cap is not None and level >= cap:
            continue
        for dst in neighbours(repo, sid):
            if dst in seen:
                continue
            seen.add(dst)
            if targets is not None and dst in targets:
                depth[dst] = level + 1
            queue.append((dst, level + 1))
    return seen, depth


def _component(repo, starts):
    return component(repo, starts)[0]


def analyse(connection, iid, snapshot, issue, targets, row, plan_text, cache_path):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        index = defaultdict(list)
        universe_keys, universe_sids = set(), set()
        for sid, sym in repo.symbols.items():
            if sym.kind in FUNC_KINDS:
                index[(sym.path, sym.name)].append(sid)
                if not _is_test_path(sym.path):
                    universe_keys.add((sym.path, sym.name))
                    universe_sids.add(sid)
        by_suffix = defaultdict(list)
        for key in universe_keys:
            parts = key[1].split(".")
            for cut in range(1, len(parts)):
                by_suffix[(key[0], ".".join(parts[cut:]))].append(key)

        def resolve(key):
            if key in index:
                return key
            candidates = by_suffix.get(key, [])
            return candidates[0] if len(candidates) == 1 else None

        gold_keys = {v for v in map(resolve, targets) if v is not None}
        admitted = set(repo.admit(list(row.get("scoped_files") or [])))
        admitted_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in admitted}
        unadmitted_keys = {key for key in gold_keys
                           if not any(sid in admitted for sid in index[key])}
        unadmitted_sids = {sid for key in unadmitted_keys for sid in index[key]}
        if not unadmitted_sids:
            return {"iid": iid, "skip": "no unadmitted gold"}

        admitted_universe = {sid for sid in admitted if sid in universe_sids}
        # ① 闭合度
        out_edges = escaping = 0
        family_out, family_escape = defaultdict(int), defaultdict(int)
        for sid in admitted_universe:
            for dst, labels in neighbours(repo, sid).items():
                if dst not in universe_sids:
                    continue
                out_edges += 1
                for family, _ in labels:
                    family_out[family] += 1
                if dst not in admitted:
                    escaping += 1
                    for family, _ in labels:
                        family_escape[family] += 1

        # ② 连通性：不限跳数 + 实际跳数
        #
        # **必须分起点算。** 只报「从准入集不可达」会把两个不同的事实混为一谈：
        #   (a) gold 与整个图断连 —— 任何起点都到不了，检索化无解；
        #   (b) gold 与准入集不在同一分量，但与其他起点（BM25、S1 文件）同分量 ——
        #       这时「换起点」就能解决，正是用户提出「图作为检索器」的动机所在。
        # 故分别从准入集、BM25 起点、S1 文件内的函数出发各算一次。
        # 同时记录**首个到达的跳数**：一跳为 0 而不限跳数可达，说明是预算问题，
        # 不是「图连不上」——这两个结论对下一步的含义截然不同。
        scoped_paths = set(row.get("scoped_files") or [])
        scoped_sids = {sid for key in universe_keys if key[0] in scoped_paths
                       for sid in index[key]}
        pool, _ = pool_record(iid, cache_path)
        pool_sids = {index[(e["path"], e["qname"])][0] for e in pool
                     if (e["path"], e["qname"]) in index}
        plan = plan_starts(repo, plan_text, admitted) if plan_text else []

        reachable, depth_admitted = component(repo, admitted_universe, unadmitted_sids)
        reached_gold = unadmitted_sids & reachable
        reach_scoped, depth_scoped = component(repo, scoped_sids, unadmitted_sids) \
            if scoped_sids else (set(), {})
        reach_pool, depth_pool = component(repo, pool_sids & universe_sids,
                                           unadmitted_sids) \
            if pool_sids else (set(), {})
        reach_plan, depth_plan = component(repo, plan, unadmitted_sids) \
            if plan else (set(), {})
        reach_all, _ = component(repo, universe_sids) if universe_sids else (set(), {})

        # ③ 断连形态
        detail = []
        for key in sorted(unadmitted_keys):
            sids = index[key]
            in_scope = key[0] in set(row.get("scoped_files") or [])
            owner_admitted = []
            for sid in sids:
                sym = repo.symbols[sid]
                if sym.owner is not None:
                    owner_admitted.append(sym.owner in admitted)
            siblings = 0
            siblings_admitted = 0
            for sid in sids:
                sym = repo.symbols[sid]
                if sym.owner is not None:
                    for near in repo.methods.get(sym.owner, ()):
                        if near in universe_sids:
                            siblings += 1
                            siblings_admitted += near in admitted
            detail.append({
                "path": key[0], "name": key[1], "sids": len(sids),
                "in_scope": in_scope,
                "owner_admitted": any(owner_admitted) if owner_admitted else None,
                "siblings": siblings, "siblings_admitted": siblings_admitted,
                "degree": max(len(neighbours(repo, sid)) for sid in sids),
                "connected": any(sid in reachable for sid in sids),
                "from_scoped": any(sid in reach_scoped for sid in sids),
                "from_pool": any(sid in reach_pool for sid in sids),
                "from_anywhere": any(sid in reach_all for sid in sids),
                "hops_admitted": min((depth_admitted[sid] for sid in sids
                                      if sid in depth_admitted), default=None),
                "hops_scoped": min((depth_scoped[sid] for sid in sids
                                    if sid in depth_scoped), default=None),
                "hops_pool": min((depth_pool[sid] for sid in sids
                                  if sid in depth_pool), default=None),
                "same_file_funcs": sum(1 for k in universe_keys if k[0] == key[0]),
                "same_file_admitted": sum(1 for pair in admitted_keys if pair[0] == key[0]),
            })

        return {
            "iid": iid,
            "unadmitted_gold": len(unadmitted_keys),
            "unadmitted_sids": len(unadmitted_sids),
            "admitted": len(admitted_universe),
            "out_edges": out_edges,
            "escaping": escaping,
            "escape_share": round(escaping / out_edges, 6) if out_edges else None,
            "family_escape": dict(family_escape),
            "component_size": len(reachable),
            "reached_gold_any_hop": len(reached_gold),
            "disconnected_gold": len(unadmitted_sids) - len(reached_gold),
            "reached_from_scoped": len(unadmitted_sids & reach_scoped),
            "reached_from_pool": len(unadmitted_sids & reach_pool),
            "reached_from_plan": len(unadmitted_sids & reach_plan),
            "reached_from_anywhere": len(unadmitted_sids & reach_all),
            "hops_admitted": sorted(depth_admitted.values()),
            "hops_scoped": sorted(depth_scoped.values()),
            "hops_pool": sorted(depth_pool.values()),
            "hops_plan": sorted(depth_plan.values()),
            "component_size_scoped": len(reach_scoped),
            "component_size_pool": len(reach_pool),
            "detail": detail,
        }
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source-run", default="20261117-lite40b")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()

    src = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / args.source_run / "rows.jsonl"
    iids = [r["iid"] for r in rows(src) if r.get("unadmitted_gold")][:args.limit]
    if not iids:
        raise SystemExit("No tasks with unadmitted gold in the source run")
    print(f"Checking {len(iids)} tasks with unadmitted gold", flush=True)

    source = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {r["iid"]: r for r in rows(source / "rows.jsonl") if r.get("outcome") == "ok"}
    plans = {e["iid"]: e["text"] for e in rows(source / "requests.jsonl")
             if e.get("stage") == "plan" and e.get("status") == "ok"
             and isinstance(e.get("text"), str)}
    cache_path = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
    out = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}
    gold = load_gold(iids)

    memguard.watch(1800)
    records = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(iids, 1):
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(), baseline[iid],
                             plans.get(iid), cache_path)
            append(out / "rows.jsonl", result)
            records.append(result)
            print(f"[{position}/{len(iids)}] {iid} unadmitted={result.get('unadmitted_gold')} "
                  f"disconnected={result.get('disconnected_gold')} "
                  f"escape={result.get('escape_share')}", flush=True)
            memguard.check(1800, iid)

    usable = [r for r in records if "detail" in r]
    family = defaultdict(int)
    for record in usable:
        for key, value in record["family_escape"].items():
            family[key] += value
    summary = {
        "tasks": len(usable),
        "admitted_total": sum(r["admitted"] for r in usable),
        "out_edges": sum(r["out_edges"] for r in usable),
        "escaping": sum(r["escaping"] for r in usable),
        "escape_share": round(sum(r["escaping"] for r in usable)
                              / max(1, sum(r["out_edges"] for r in usable)), 6),
        "family_escape": dict(family),
        "unadmitted_gold_keys": sum(r["unadmitted_gold"] for r in usable),
        "unadmitted_gold_sids": sum(r["unadmitted_sids"] for r in usable),
        "reached_any_hop": sum(r["reached_gold_any_hop"] for r in usable),
        "disconnected_any_hop": sum(r["disconnected_gold"] for r in usable),
        "reached_from_scoped": sum(r["reached_from_scoped"] for r in usable),
        "reached_from_pool": sum(r["reached_from_pool"] for r in usable),
        "reached_from_plan": sum(r["reached_from_plan"] for r in usable),
        "reached_from_anywhere": sum(r["reached_from_anywhere"] for r in usable),
        "in_scope_file": sum(1 for r in usable for d in r["detail"] if d["in_scope"]),
        "owner_admitted": sum(1 for r in usable for d in r["detail"] if d["owner_admitted"]),
        "detail": [d for r in usable for d in r["detail"]],
    }
    (out / "mechanism.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "detail"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
