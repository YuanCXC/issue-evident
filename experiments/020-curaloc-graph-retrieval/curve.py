"""020 起点轴：`gap = 0` 到底是距离问题还是起点问题。

为什么必须单独测
----------------
`mechanism.py` 给出一个反直觉的组合：`gap_bm25 = 0`，但 15 个准入集外 gold 里有
若干的 `hops_pool = 1`——**从池内某个函数一跳就到**。

两者不矛盾，只说明一件事：**一跳预算不是瓶颈，起点覆盖才是。**
020 主探针的 BM25 臂只取了池前 10 个起点（`BM25_STARTS = 10`），
而 `hops_pool` 的分母是池内全部 200 个。

这个区别决定下一步该做什么：
  - 若是**距离**问题 → 加大跳数；但 018 已证明放宽预算无效。
  - 若是**起点**问题 → 扩起点集合；而扩起点跟图无关，是检索问题。

故本脚本固定「一跳」，只把**起点数**从 1 扫到 200，看 `gap` 怎么涨。
若加上限后仍为 0，则 §4 判据第 3 条成立；若加上限才涨，则结论必须写成
「瓶颈在起点集合，不在图的遍历能力」——这是完全不同的下一步。

同时报「文件轴」：这些 gold 所在的文件到底有没有进 `scoped_files`。
`same_file_admitted = 0` 在 mechanism 里对 15/15 成立，若确认，
则**这些 gold 的丢失发生在 S1 文件选择，早于图能起作用的任何环节**。
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/020-curaloc-graph-retrieval")]

import memguard
from curaloc import Repository
from pool import _is_test_path
from probe import FUNC_KINDS, hyper_sf, neighbours, pool_record
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = "20261116T003720-siliconflow-lite300"
STEPS = (1, 5, 10, 20, 50, 100, 200)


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


def analyse(connection, iid, snapshot, issue, targets, row, cache_path):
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

        pool, _ = pool_record(iid, cache_path)
        pool_ranked = [index[(e["path"], e["qname"])][0] for e in pool
                       if (e["path"], e["qname"]) in index]
        pool_keys = {(e["path"], e["qname"]) for e in pool}

        # 固定一跳，只扫起点数
        curve = {}
        for step in STEPS:
            starts = pool_ranked[:step]
            if not starts:
                curve[step] = {"starts": 0, "frontier_new": 0, "gap": 0, "gap_not_pool": 0}
                continue
            reached = set(starts)
            for sid in starts:
                reached |= set(neighbours(repo, sid))
            frontier_sids = (reached - set(starts)) & universe_sids
            frontier = {(repo.symbols[s].path, repo.symbols[s].name) for s in frontier_sids}
            frontier &= universe_keys
            gap = frontier & unadmitted_keys
            gap_not_pool = gap - pool_keys
            # 零假设：同样数量的候选随机抽，会命中几个准入集外 gold。
            # gold 密度只有 ~1e-3 量级，若不与随机比，"gap 涨了" 毫无意义。
            pvalue, expected = hyper_sf(len(universe_keys), len(unadmitted_keys),
                                        len(frontier), len(gap))
            curve[step] = {
                "starts": len(starts),
                "frontier": len(frontier),
                "frontier_new": len(frontier - admitted_keys),
                "gap": len(gap),
                "gap_not_pool": len(gap_not_pool),
                "expected": round(expected, 3),
                "enrichment": round(len(gap) / expected, 2) if expected > 0 else None,
                "p": round(pvalue, 6),
                "new_file": len({k for k in frontier if k[0] not in set(row.get("scoped_files") or [])}),
            }

        # 文件轴：这些 gold 的文件进了 scoped_files 吗
        scoped = set(row.get("scoped_files") or [])
        detail = []
        for key in sorted(unadmitted_keys):
            sids = index[key]
            file_funcs = [k for k in universe_keys if k[0] == key[0]]
            detail.append({
                "path": key[0], "name": key[1],
                "file_in_scoped": key[0] in scoped,
                "file_funcs_total": len(file_funcs),
                "file_funcs_admitted": sum(1 for k in file_funcs if k in admitted_keys),
                "in_pool": key in pool_keys,
                "s0_rank": None,
            })

        return {
            "iid": iid,
            "unadmitted_gold": len(unadmitted_keys),
            "curve": curve,
            "scoped_files": len(scoped),
            "detail": detail,
        }
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source-run", default="20261117-lite40b")
    args = parser.parse_args()

    src = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / args.source_run / "rows.jsonl"
    iids = [r["iid"] for r in rows(src) if r.get("unadmitted_gold")]
    if not iids:
        raise SystemExit("No tasks with unadmitted gold")

    baseline = {r["iid"]: r for r in rows(ROOT / "baselines/curaloc/runs" / SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    out = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}
    gold = load_gold(iids)
    cache_path = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

    memguard.watch(1800)
    records = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(iids, 1):
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(), baseline[iid],
                             cache_path)
            append(out / "rows.jsonl", result)
            records.append(result)
            curve = result.get("curve") or {}
            print(f"[{position}/{len(iids)}] {iid} unadmitted={result.get('unadmitted_gold')} "
                  + " ".join(f"n{k}:gap{v['gap']}" for k, v in curve.items()), flush=True)
            memguard.check(1800, iid)

    usable = [r for r in records if "curve" in r]
    curve = {}
    for step in STEPS:
        gap = sum(r["curve"][step]["gap"] for r in usable)
        expected = sum(r["curve"][step]["expected"] for r in usable)
        curve[step] = {
            "gap": gap,
            "gap_not_pool": sum(r["curve"][step]["gap_not_pool"] for r in usable),
            "frontier_new": sum(r["curve"][step]["frontier_new"] for r in usable),
            "frontier": sum(r["curve"][step]["frontier"] for r in usable),
            "new_file": sum(r["curve"][step]["new_file"] for r in usable),
            "tasks_with_gap": sum(1 for r in usable if r["curve"][step]["gap"]),
            "expected_random": round(expected, 3),
            "enrichment": round(gap / expected, 2) if expected > 0 else None,
            "tasks_p_lt_05": sum(1 for r in usable if r["curve"][step]["p"] < 0.05),
        }
    detail = [d for r in usable for d in r["detail"]]
    summary = {
        "tasks": len(usable),
        "unadmitted_gold": sum(r["unadmitted_gold"] for r in usable),
        "curve": curve,
        "gold_file_in_scoped": sum(1 for d in detail if d["file_in_scoped"]),
        "gold_file_funcs_admitted_zero": sum(1 for d in detail
                                             if d["file_funcs_admitted"] == 0),
        "gold_in_pool": sum(1 for d in detail if d["in_pool"]),
        "detail": detail,
    }
    (out / "curve.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "detail"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
