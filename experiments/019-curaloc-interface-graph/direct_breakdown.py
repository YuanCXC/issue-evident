"""019 定向分解：只算「接口边直接命中准入集外 gold」的按类型归属。

为什么只算 direct
-----------------
判定需要的是**接口图自己的贡献**。`expand_only`（接口目标经原图 ≤2 跳到 gold）
的功劳主要在原图，且它要求对每个 hit 目标单独做一次 2 跳扩张——
在 sympy 这类每题数百命中的仓上是平方复杂度，实测跑不完（300 题里到 125 题即超时）。

本脚本因此只做 direct：对每个命中节点检查其 target 是否就是 gold，
O(hits) per task，无需任何扩张。这也与 README §5 风险 1 的要求一致：
要回答的是「独立增量是否全部来自 `api`」。

默认只跑「有增量」的题（从主批次读数里筛选），可 --all 跑全部。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/019-curaloc-interface-graph"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

from curaloc import Repository
import ifacegraph
from probe import pool_index
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")
SOURCE = "20261116T003720-siliconflow-lite300"


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source-run", default="20261116-lite300-full")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    out = ROOT / "runs/s0-preprocess/019-curaloc-interface-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    source = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {row["iid"]: row for row in rows(source / "rows.jsonl")
                if row.get("outcome") == "ok"}
    main_rows = list(rows(ROOT / "runs/s0-preprocess/019-curaloc-interface-graph"
                          / args.source_run / "rows.jsonl"))
    if args.all:
        iids = [r["iid"] for r in main_rows if r["iid"] in baseline]
    else:
        iids = [r["iid"] for r in main_rows if r.get("recovered_unadmitted")]

    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}
    gold = load_gold(iids)
    cache_path = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

    direct = []
    kind_counter = Counter()
    not_pool_counter = Counter()
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for iid in iids:
            target = gold.get(iid)
            targets = set(target.targets) if target else set()
            if not targets:
                continue
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                graph = ifacegraph.build(repo)
                admitted = set(repo.admit(list(baseline[iid].get("scoped_files") or [])))
                admitted_funcs = {s for s in admitted
                                  if repo.symbols[s].kind in FUNC_KINDS}
                hits = ifacegraph.match_issue(graph, issues[iid]["problem_statement"] or "",
                                              strict=False)
                pool, _ = pool_index(iid, cache_path)
                pool_keys = set(pool)

                unadmitted = {sid for sid in repo.symbols
                              if repo.symbols[sid].kind in FUNC_KINDS
                              and (repo.symbols[sid].path, repo.symbols[sid].name) in targets
                              and sid not in admitted_funcs}
                for node in hits:
                    if node.target is None or node.target not in unadmitted:
                        continue
                    sym = repo.symbols[node.target]
                    key = (sym.path, sym.name)
                    in_pool = key in pool_keys
                    direct.append({"iid": iid, "kind": node.kind, "key": node.key[:90],
                                   "gold": key, "in_pool": in_pool,
                                   "evidence": node.evidence})
                    kind_counter[node.kind] += 1
                    if not in_pool:
                        not_pool_counter[node.kind] += 1
                print(f"[{iid}] hits={len(hits)} unadmitted={len(unadmitted)} "
                      f"direct={sum(1 for d in direct if d['iid'] == iid)}", flush=True)
            finally:
                del repo

    summary = {"tasks": len(iids), "direct_total": len(direct),
               "direct_kind": dict(kind_counter),
               "direct_not_pool_kind": dict(not_pool_counter),
               "direct_not_pool_total": sum(not_pool_counter.values()),
               "direct": direct}
    (out / "direct_breakdown.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "direct"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
