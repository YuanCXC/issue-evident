"""实验 004 事后补充诊断（不改 G1–G4 判定）：32.61pp 的 Headroom 有多少是「排序可达」的？

动机：`U_full = 41.56%` 只说明「真实目标都在候选池里」，它是一个**乐观上界**——
它假设存在一个完美排序能把 `G(q)` 全部排进前 20。但现实排序器离完美有多远，
主实验没有测。若真实目标在池内普遍排在 150 名以后，那么 32.61pp 的 Headroom
对任何**只改排序、不改召回**的方法都是不可达的。

本诊断对主评测集每题记录：每个真实目标在「全仓函数 BM25 全局序」（= B1 的序）下的名次。
据此给出：
  * 目标级：真实目标名次的分位分布；
  * 题目级：`G` 中最差那个目标的名次（决定完整覆盖所需预算）；
  * 分级上界：若预算放到 K=50/100/200，完整覆盖能到多少。

用法：python headroom_diag.py --rundir runs/early-probes/004/<ts>-<hash> --workers 10
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from collections import Counter
from multiprocessing import Pool

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
COV = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

import importlib.util
_spec = importlib.util.spec_from_file_location("cov004", COV)
cov = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cov)

K_MAIN = cov.K_MAIN
SCAN_KS = [20, 50, 100, 200, 400, 800]


def rank_gold(cur, sid, gold, q_terms):
    """返回 {(path,qname): rank1} （1 基），以及全仓函数总数。"""
    import math
    from collections import Counter as C

    files = cur.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'", (sid,)).fetchall()
    units = cur.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e ON e.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')", (sid,)).fetchall()
    if not files:
        return None, 0

    units_by_path = {}
    for path, pj in units:
        units_by_path.setdefault(path, []).append(json.loads(pj))

    line_cache = {}
    for path, pj in files:
        try:
            content = json.loads(pj).get("content") or ""
        except Exception:
            continue
        if not content:
            continue
        rows_ln = cov.tokenize_lines(content)
        if rows_ln:
            line_cache[path] = rows_ln

    fn_meta, fn_counters = [], []
    for path, u_list in units_by_path.items():
        rows_ln = line_cache.get(path)
        if not rows_ln:
            continue
        for u in u_list:
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                continue
            body = cov.slice_tokens(rows_ln, s, e)
            qn = u.get("qualified_name") or u.get("symbol") or ""
            toks = cov.tokenize_text(qn) * 2 + body
            if not toks:
                continue
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(C(toks))
    if not fn_counters:
        return None, 0

    bmf = cov.BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    rank_of = {}
    for pos, i in enumerate(order):
        key = (fn_meta[i][0], fn_meta[i][1])
        if key in gold and key not in rank_of:
            rank_of[key] = pos + 1
    return rank_of, len(fn_meta)


def process(job):
    iid, repo, base, q_terms, gold_list = job
    gold = {(p, q) for p, q in gold_list}
    cur = _CON.cursor()
    r = cur.execute("SELECT snapshot_id FROM snapshots WHERE repo=? AND base_commit=?",
                    (repo, base)).fetchone()
    if not r:
        return {"iid": iid, "error": "no_snapshot"}
    rank_of, n_fn = rank_gold(cur, r[0], gold, q_terms)
    if rank_of is None:
        return {"iid": iid, "error": "no_functions"}
    ranks = sorted(rank_of.get(g, 10 ** 9) for g in gold)
    return {"iid": iid, "repo": repo, "n_gold": len(gold), "n_functions": n_fn,
            "gold_ranks": ranks,
            "worst_rank": ranks[-1] if ranks else None,
            "missing": sum(1 for x in ranks if x >= 10 ** 9)}


_CON = None


def _init(db):
    global _CON
    _CON = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            rows[d["instance_id"]] = d

    # 主评测集 = 2<=m<=20（与主跑一致）
    main = [iid for iid, rec in labels.items()
            if 2 <= rec["m"]["S1"] <= K_MAIN and iid in rows]
    print(f"[诊断] 主评测集 {len(main)} 题（2<=m<=20）")

    jobs = [(iid, labels[iid]["repo"], rows[iid]["base_commit"],
             cov.tokenize_text(rows[iid].get("problem_statement") or ""),
             [tuple(x) for x in labels[iid]["targets"]["S1"]]) for iid in main]

    out_rows = []
    t0 = time.time()
    with Pool(args.workers, initializer=_init, initargs=(DB,)) as pool:
        for n, res in enumerate(pool.imap_unordered(process, jobs, chunksize=4), 1):
            out_rows.append(res)
            if n % 200 == 0 or n == len(jobs):
                el = time.time() - t0
                print(f"  [{n}/{len(jobs)}] el={el/60:.1f}m", flush=True)

    ok = [r for r in out_rows if "error" not in r]
    N = len(ok)
    print(f"[诊断] 成功 {N}，异常 {len(out_rows)-N}")

    import statistics as st
    BIG = 10 ** 9

    # --- 目标级名次分位 ---
    all_ranks = [x for r in ok for x in r["gold_ranks"]]
    finite = sorted(x for x in all_ranks if x < BIG)
    def q(p):
        if not finite:
            return None
        k = min(len(finite) - 1, int(p * len(finite)))
        return finite[k]
    print(f"\n## 1. 目标级名次分布（全部真实目标，n={len(all_ranks)}）\n")
    print(f"- 未进全仓函数序（视为缺失）：{sum(1 for x in all_ranks if x >= BIG)}")
    print(f"- 有限名次 {len(finite)} 个：中位 {q(0.5)}、p25 {q(0.25)}、p75 {q(0.75)}、"
          f"p90 {q(0.9)}、最大 {max(finite) if finite else None}")
    buckets = Counter()
    for x in all_ranks:
        if x >= BIG:
            buckets["缺失"] += 1
        elif x <= 20:
            buckets["1-20"] += 1
        elif x <= 50:
            buckets["21-50"] += 1
        elif x <= 100:
            buckets["51-100"] += 1
        elif x <= 200:
            buckets["101-200"] += 1
        else:
            buckets[">200"] += 1
    print("\n| 名次区间 | 目标数 | 占全部目标 |")
    print("|---|---:|---:|")
    for k in ("1-20", "21-50", "51-100", "101-200", ">200", "缺失"):
        n = buckets.get(k, 0)
        print(f"| {k} | {n} | {n/len(all_ranks)*100:.1f}% |")

    # --- 题目级：worst_rank 决定完整覆盖所需预算 ---
    print(f"\n## 2. 题目级：完整覆盖所需的最小预算（由最差目标名次决定）\n")
    needed = [r["worst_rank"] for r in ok if r["worst_rank"] is not None]
    for K in SCAN_KS:
        n = sum(1 for x in needed if x <= K)
        print(f"- 预算 K={K:>4}：完整覆盖上界 = {n}/{N} = **{n/N*100:.2f}%**")
    print(f"\n> 与主实验对照：`U_full = 41.56%`（池内可达上界），"
          f"而 K=200 时按全局序可达 {sum(1 for x in needed if x<=200)/N*100:.2f}%。")

    # --- reachable 题的分布（主实验里 441 题）---
    print(f"\n## 3. 分层：最差目标名次的分布\n")
    print("| 最差名次区间 | 题数 | 占主评测集 |")
    print("|---|---:|---:|")
    bb = Counter()
    for x in needed:
        if x >= BIG:
            bb["缺失"] += 1
        elif x <= 20:
            bb["<=20"] += 1
        elif x <= 50:
            bb["21-50"] += 1
        elif x <= 100:
            bb["51-100"] += 1
        elif x <= 200:
            bb["101-200"] += 1
        else:
            bb[">200"] += 1
    for k in ("<=20", "21-50", "51-100", "101-200", ">200", "缺失"):
        n = bb.get(k, 0)
        print(f"| {k} | {n} | {n/N*100:.1f}% |")

    # --- 结论 ---
    within20 = sum(1 for x in needed if x <= 20)
    within50 = sum(1 for x in needed if x <= 50)
    within200 = sum(1 for x in needed if x <= 200)
    print(f"\n## 4. 对 Headroom 的解读\n")
    print(f"主实验报 `U_full = 41.56%`（池内可达）vs 最强基线 `FC@20 = 8.95%`，Headroom = 32.61pp。")
    print(f"本诊断把它拆成两段：")
    print(f"- **排序可达段**（K=20 内按现有 BM25 全局序就能全覆盖）：{within20} 题 = {within20/N*100:.2f}%")
    print(f"- **需更大预算或更好排序**：K=50 → {within50} 题（{within50/N*100:.2f}%）、"
          f"K=200 → {within200} 题（{within200/N*100:.2f}%）")
    print(f"- 因此 32.61pp 中，**只有约 {max(0.0, within200/N*100 - 8.95):.2f}pp 在「不改召回、只改预算/排序」"
          f"的可及范围内**（以 K=200 为界），其余需要提高召回本身。")

    res = {
        "n_main": N,
        "gold_rank_quantiles": {"p25": q(0.25), "p50": q(0.5), "p75": q(0.75), "p90": q(0.9)},
        "gold_rank_buckets": {k: buckets.get(k, 0) for k in
                              ("1-20", "21-50", "51-100", "101-200", ">200", "缺失")},
        "full_coverage_by_budget": {str(K): sum(1 for x in needed if x <= K) for K in SCAN_KS},
        "worst_rank_buckets": {k: bb.get(k, 0) for k in
                               ("<=20", "21-50", "51-100", "101-200", ">200", "缺失")},
        "note": ("事后补充诊断，不改 G1–G4 判定。"
                 "用于把 U_full（乐观上界）拆成「排序/预算可达」与「需提高召回」两段。"),
    }
    p = os.path.join(args.rundir, "headroom_diag.json")
    json.dump(res, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
