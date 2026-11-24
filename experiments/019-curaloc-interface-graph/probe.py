"""019 探针：接口—实现图在 Lite 300 上的规模、可匹配性与「绕出准入集」能力。

三个问题（用户在 2026-11-16 指定）
----------------------------------
Q1 适用面   有多少问题具备可静态绑定的行为入口？
Q2 结构性   有多少绑定能到达原 CuraLoc 准入集之外的函数？
Q3 独立价值 其中有多少新增真实修改函数没有被 BM25 池补位找到？

本轮**不实现新图用于定位**，只测这三个数是否足以支撑继续投入。
零模型调用、零 embedding。
"""
from __future__ import annotations

import argparse
import ast
import gc
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/019-curaloc-interface-graph"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

import memguard
from curaloc import Repository
import ifacegraph
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")
SOURCE = "20261116T003720-siliconflow-lite300"
RSS_LIMIT = 1800
SAMPLE_CAP = 40
REQUIRED_FIELDS = {"iid", "unadmitted_gold", "recovered_unadmitted", "recovered_not_pool",
                   "gold_total", "issue_hits", "a_fail"}
"""断点续跑的行 schema 校验集。缺任一字段的旧行必须被忽略并重跑。"""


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


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def pool_index(iid, cache_path):
    """读冻结的 BM25 池（前 200），返回 [(path, qname)]。与 004/005 口径一致。"""
    import gzip
    with gzip.open(cache_path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            record = json.loads(line)
            if record["iid"] == iid:
                return [(entry["path"], entry["qname"]) for entry in record["pool"]], record["s0_paths"]
    return [], []


def _expand(repo, starts, hops):
    """在原图上从 starts 出发 ≤hops 跳到达的集合（含起点）。"""
    from collections import deque
    seen = set(starts)
    frontier = deque((sid, 0) for sid in starts if sid in repo.symbols)
    while frontier:
        sid, depth = frontier.popleft()
        if depth >= hops:
            continue
        neighbours = (repo.calls[sid] | repo.called_by[sid]
                      | repo.overrides[sid] | repo.overridden_by[sid])
        if repo.symbols[sid].kind in ("method", "class"):
            owner = repo.symbols[sid].owner
            if owner is not None:
                neighbours = neighbours | set(repo.methods.get(owner, ()))
            else:
                neighbours = neighbours | set(repo.methods.get(sid, ()))
        for near in neighbours:
            if near not in seen:
                seen.add(near)
                frontier.append((near, depth + 1))
    return seen


def analyse(connection, iid, snapshot, issue, targets, row, cache_path):
    started = time.monotonic()
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        graph = ifacegraph.build(repo)

        # 原 CuraLoc 的准入集（用落盘 scoped_files 确定性复刻，与 018 的 A0 同源）
        admitted = set(repo.admit(list(row.get("scoped_files") or [])))
        admitted_funcs = {sid for sid in admitted
                          if repo.symbols[sid].kind in FUNC_KINDS}

        # ---- 断言 A1–A6 ----
        recorded = {(path, name) for path, name in (row.get("admitted_functions") or [])}
        reproduced = {(repo.symbols[sid].path, repo.symbols[sid].name)
                      for sid in admitted_funcs}
        a_fail = {
            "a1": ifacegraph.check_a1(repo, graph)[:5],
            "a2": ifacegraph.check_a2(graph, repo)[:5],
            "a4": ifacegraph.check_a4(graph, repo)[:5],
            "a5": [] if recorded == reproduced else [
                (len(recorded), len(reproduced), len(recorded ^ reproduced))],
            "a6": ifacegraph.check_a6(graph)[:5],
        }

        # 问题侧匹配：两个口径都算，判定用 strict
        text = issue["problem_statement"] or ""
        strict_hits = ifacegraph.match_issue(graph, text, strict=True)
        loose_hits = ifacegraph.match_issue(graph, text, strict=False)
        hit_targets = {node.target for node in strict_hits if node.target is not None}
        loose_targets = {node.target for node in loose_hits if node.target is not None}

        # Q2：命中目标里有多少在准入集之外
        outside = {sid for sid in hit_targets if sid not in admitted}
        outside_funcs = {sid for sid in outside if repo.symbols[sid].kind in FUNC_KINDS}
        loose_outside = {sid for sid in loose_targets
                         if sid not in admitted and repo.symbols[sid].kind in FUNC_KINDS}

        # ---- 先定义 gold / key，后面的度量都依赖它们 ----
        gold = targets
        def key(sid):
            sym = repo.symbols[sid]
            return (sym.path, sym.name)

        # ---- 关键补充：从命中目标出发，在原图上 1/2 跳能到多少 gold ----
        # 「接口 → 实现」若只命中一个类或一个注册函数，而 gold 是它的内部方法，
        # 则单靠接口边不够，还要靠原图继续走。这一段量化那个「继续走」的距离。
        reach1, reach2 = _expand(repo, loose_targets, 1), _expand(repo, loose_targets, 2)

        def in_gold(sids):
            return {sid for sid in sids if sid in repo.symbols and key(sid) in gold}

        # 命中目标的 **文件** 是否就是 gold 文件（接口把范围收窄到文件的度量）
        loose_files = {repo.symbols[sid].path for sid in loose_targets}
        gold_files = {path for path, _ in gold}
        file_hit = bool(loose_files & gold_files)

        # BM25 池（冻结前 200），供下面所有「是否已被补位」的判断共用
        pool, s0_paths = pool_index(iid, cache_path)
        pool_keys = set(pool)
        s0 = set(s0_paths[:10])

        # ---- 决定性度量：接口能否找回「准入集根本没有的 gold」----
        # CuraLoc 的函数候选只在 `scoped_files` → `admit()` 产生，
        # 故「gold ∉ admitted_funcs」等价于「该 gold 在当前流程下完全没有机会被排序」。
        # 这才是接口图相对原流程的结构性价值，也是 018「缺口在准入之前」的延伸。
        #
        # **不要把「接口能到达」写进 fresh 的条件**（我第一版就是这么错的）：
        # 若 fresh 定义为「不在接口 2 跳内」，再问「接口能否覆盖 fresh」，
        # 两个条件互斥，结果恒为 0——那是构造出来的零，不是读数。
        scoped = set(row.get("scoped_files") or [])
        unadmitted_gold = {sid for sid in repo.symbols
                           if repo.symbols[sid].kind in FUNC_KINDS and key(sid) in gold
                           and sid not in admitted_funcs}
        # 接口（含原图 1/2 跳）能否找回这些「准入集外的 gold」
        recovered_unadmitted = unadmitted_gold & (loose_targets | reach1 | reach2)
        # 其中 BM25 池没补位的部分——这才是独立价值
        recovered_not_pool = {sid for sid in recovered_unadmitted if key(sid) not in pool_keys}

        outside_gold = {sid for sid in outside_funcs if key(sid) in gold}
        new_gold_not_in_pool = {sid for sid in outside_gold
                                if repo.symbols[sid].path not in {p for p, _ in pool_keys}
                                or key(sid) not in pool_keys}
        new_gold_not_in_s0 = {sid for sid in outside_gold if repo.symbols[sid].path not in s0}

        # 健全性：命中的 gold 是否本来就在准入集内（说明只是重复已知信息）
        inside_gold = {sid for sid in hit_targets if sid in admitted_funcs and key(sid) in gold}

        # loose 口径的对应量（对照用，不进判定）
        loose_gold = {sid for sid in loose_outside if key(sid) in gold}
        loose_not_pool = {sid for sid in loose_gold if key(sid) not in pool_keys}

        # 从 loose 命中目标出发，原图 1/2 跳能否到 gold
        reach1_gold = in_gold(reach1)
        reach2_gold = in_gold(reach2)
        reach1_outside_pool = {sid for sid in reach1_gold if key(sid) not in pool_keys}
        reach2_outside_pool = {sid for sid in reach2_gold if key(sid) not in pool_keys}

        samples = [{
            "iid": iid, "kind": node.kind, "key": node.key[:100],
            "path": node.path, "line": node.line,
            "target": repo.symbols[node.target].name if node.target else None,
            "target_path": repo.symbols[node.target].path if node.target else None,
            "in_admitted": node.target in admitted if node.target else None,
            "is_gold": key(node.target) in gold if node.target else None,
            "evidence": node.evidence,
            "strict": node in strict_hits,
        } for node in loose_hits[:SAMPLE_CAP]]

        verdict = {
            "iid": iid,
            "a_fail": {k: len(v) for k, v in a_fail.items()},
            "a_detail": {k: v for k, v in a_fail.items() if v},
            "iface_nodes": graph.stats["nodes"],
            "iface_resolved": graph.stats["resolved"],
            "by_kind": graph.stats["resolved_by_kind"],
            "issue_hits": len(strict_hits),
            "issue_hits_loose": len(loose_hits),
            "hit_targets": len(hit_targets),
            "loose_targets": len(loose_targets),
            "outside_admitted": len(outside_funcs),
            "outside_admitted_loose": len(loose_outside),
            "outside_gold": len(outside_gold),
            "outside_gold_loose": len(loose_gold),
            "new_gold_not_in_pool": len(new_gold_not_in_pool),
            "new_gold_not_in_pool_loose": len(loose_not_pool),
            "new_gold_not_in_s0": len(new_gold_not_in_s0),
            "inside_gold": len(inside_gold),
            "reach1_gold": len(reach1_gold),
            "reach2_gold": len(reach2_gold),
            "reach1_gold_not_pool": len(reach1_outside_pool),
            "reach2_gold_not_pool": len(reach2_outside_pool),
            "iface_file_hit": file_hit,
            "gold_files_total": len(gold_files),
            "unadmitted_gold": len(unadmitted_gold),
            "recovered_unadmitted": len(recovered_unadmitted),
            "recovered_not_pool": len(recovered_not_pool),
            "gold_total": len(gold),
            "admitted_funcs": len(admitted_funcs),
            "pool_size": len(pool_keys),
            "wall_s": round(time.monotonic() - started, 3),
            "rss_mb": round(memguard.rss_mb(), 1),
            "samples": samples,
        }
        return verdict
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--iids", nargs="+")
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    source = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {row["iid"]: row for row in rows(source / "rows.jsonl")
                if row.get("outcome") == "ok"}
    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]
    ordered = args.iids or [iid for iid in lite if iid in baseline]
    iids = ordered[:args.limit]

    out = ROOT / "runs/s0-preprocess/019-curaloc-interface-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "019-curaloc-interface-graph", "source": SOURCE,
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "rss_limit_mb": RSS_LIMIT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(limit_mb=RSS_LIMIT)
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}
    gold = load_gold(iids)
    done = {}
    stale = []
    for row in rows(out / "rows.jsonl"):
        # 断点续跑必须校验 schema，不能只按 iid 去重。
        # 事故：用同一个 --run-id 先跑过一次旧口径、中断后再跑新口径，
        # 旧行会因 iid 相同被跳过，混进汇总并在最后 KeyError 崩掉（300 题全白跑）。
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows (schema mismatch): {stale[:5]}", flush=True)
    cache_path = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for index, iid in enumerate(iids, 1):
            if iid in done:
                continue
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(),
                             baseline[iid], cache_path)
            samples = result.pop("samples")
            append(out / "rows.jsonl", result)
            for sample in samples:
                append(out / "samples.jsonl", sample)
            done[iid] = result
            print(f"[{index}/{len(iids)}] {iid} iface={result['iface_resolved']} "
                  f"hits={result['issue_hits']} outside={result['outside_admitted']} "
                  f"outsideGold={result['outside_gold']} newNotPool={result['new_gold_not_in_pool']} "
                  f"gold={result['gold_total']} {result['wall_s']:.0f}s", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    if len(records) != len(iids):
        print(f"Awaiting {len(iids) - len(records)} tasks", flush=True)
        return 1

    kinds = Counter()
    for record in records:
        kinds.update(record["by_kind"])
    summary = {
        "tasks": len(records),
        "a1_failed": sum(1 for r in records if r["a_fail"].get("a1")),
        "a2_failed": sum(1 for r in records if r["a_fail"].get("a2")),
        "a4_failed": sum(1 for r in records if r["a_fail"].get("a4")),
        "a5_failed": sum(1 for r in records if r["a_fail"].get("a5")),
        "a6_failed": sum(1 for r in records if r["a_fail"].get("a6")),
        "assertion_details": [r["a_detail"] for r in records if r["a_detail"]][:5],
        "Q1_tasks_with_any_hit": sum(1 for r in records if r["issue_hits"]),
        "Q1_share": round(sum(1 for r in records if r["issue_hits"]) / len(records), 4),
        "Q1_hits_total": sum(r["issue_hits"] for r in records),
        "Q1_tasks_with_any_hit_loose": sum(1 for r in records if r["issue_hits_loose"]),
        "Q1_share_loose": round(sum(1 for r in records if r["issue_hits_loose"])
                                / len(records), 4),
        "Q2_tasks_outside": sum(1 for r in records if r["outside_admitted"]),
        "Q2_outside_total": sum(r["outside_admitted"] for r in records),
        "Q2_hit_targets_total": sum(r["hit_targets"] for r in records),
        "Q2_outside_total_loose": sum(r["outside_admitted_loose"] for r in records),
        "Q3_tasks_outside_gold": sum(1 for r in records if r["outside_gold"]),
        "Q3_outside_gold_total": sum(r["outside_gold"] for r in records),
        "Q3_outside_gold_total_loose": sum(r["outside_gold_loose"] for r in records),
        "Q3_new_not_in_pool": sum(r["new_gold_not_in_pool"] for r in records),
        "Q3_new_not_in_pool_loose": sum(r["new_gold_not_in_pool_loose"] for r in records),
        "Q3_new_not_in_s0": sum(r["new_gold_not_in_s0"] for r in records),
        "reach1_gold": sum(r["reach1_gold"] for r in records),
        "reach2_gold": sum(r["reach2_gold"] for r in records),
        "reach1_gold_not_pool": sum(r["reach1_gold_not_pool"] for r in records),
        "reach2_gold_not_pool": sum(r["reach2_gold_not_pool"] for r in records),
        "tasks_iface_file_hit": sum(1 for r in records if r["iface_file_hit"]),
        "gold_files_total": sum(r["gold_files_total"] for r in records),
        "unadmitted_gold": sum(r["unadmitted_gold"] for r in records),
        "recovered_unadmitted": sum(r["recovered_unadmitted"] for r in records),
        "recovered_not_pool": sum(r["recovered_not_pool"] for r in records),
        "tasks_recovered_unadmitted": sum(1 for r in records if r["recovered_unadmitted"]),
        "tasks_recovered_not_pool": sum(1 for r in records if r["recovered_not_pool"]),
        "gold_total": sum(r["gold_total"] for r in records),
        "sanity_inside_gold": sum(r["inside_gold"] for r in records),
        "gold_total": sum(r["gold_total"] for r in records),
        "iface_nodes_total": sum(r["iface_nodes"] for r in records),
        "iface_resolved_total": sum(r["iface_resolved"] for r in records),
        "by_kind": dict(kinds),
        "wall_s_per_task": round(sum(r["wall_s"] for r in records) / len(records), 2),
        "peak_rss_mb": max(r["rss_mb"] for r in records),
        "rows": records,
    }
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
