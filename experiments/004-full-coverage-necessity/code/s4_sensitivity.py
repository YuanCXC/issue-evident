"""实验 004：S4_from_S1 敏感性分析（只重算与 S1 真值不同的题）。

原理：`S4_from_S1 ⊆ S1`（S4 由 S1 过滤掉「被同 path 另一目标严格包含」的条目得到）。
故「计数相等 ⟹ 集合相等」。已逐题实测确认：2,294 题里只有 **53 题**的 S4_from_S1 与 S1 不同。
因此敏感性分析只需在那 53 题上用 S4 真值重算完整覆盖率，其余 2,241 题结果与主表完全相同。

本脚本：
  1. 校验 `S4_from_S1 ⊆ S1` 与「53 题」这两个前提；
  2. 对 53 题重跑候选生成（与主跑同代码、同冻结参数）；
  3. 与主跑的 S1 结果对比，输出 `s4_sensitivity.json`。

用法：python s4_sensitivity.py --rundir runs/early-probes/004/<ts>-<hash> --workers 8
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections import Counter
from multiprocessing import Pool

import importlib.util

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
COV = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

_spec = importlib.util.spec_from_file_location("cov004", COV)
cov = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cov)

K_MAIN, K_SECOND = cov.K_MAIN, cov.K_SECOND
BASES = ("B0", "B1", "B2", "B3")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    # --- 前提 1：S4 ⊆ S1 且只有 53 题不同 ---
    differing, bad_subset = [], []
    for iid, rec in labels.items():
        s1 = {(p, q) for p, q in rec["targets"]["S1"]}
        s4 = cov.reconstruct_s4_from_s1(rec)
        if not s4.issubset(s1):
            bad_subset.append(iid)
        if s4 != s1:
            differing.append(iid)
    assert not bad_subset, f"S4 ⊄ S1 的题: {bad_subset[:5]}"
    assert len(differing) == 53, f"预期 53 题不同，实际 {len(differing)}"
    print(f"[前提校验] S4 ⊆ S1 全部成立；与 S1 不同的题 = {len(differing)}（与 002 记录一致）")

    # 只保留 m>=1 且需重算的题
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            rows[d["instance_id"]] = d

    jobs = []
    for iid in differing:
        rec = labels[iid]
        s4 = [tuple(x) for x in cov.reconstruct_s4_from_s1(rec)]
        if not s4:
            continue
        src = rows[iid]
        jobs.append((iid, rec["repo"], src["base_commit"],
                     cov.tokenize_text(src.get("problem_statement") or ""), s4))
    print(f"[重算] {len(jobs)} 题（S4 真值，冻结参数与主跑一致）")

    new = {}
    # 串行执行：multiprocessing 的 spawn 模式要求 worker 函数所在模块可被导入，
    # 而这里是按路径动态加载的模块，无法 pickle；53 题串行约 1–2 分钟，可接受。
    cov._init_worker(DB)
    for j, job in enumerate(jobs):
        res = cov.process_one(job)
        new[res["iid"]] = res
        if (j + 1) % 10 == 0 or j + 1 == len(jobs):
            print(f"  [{j+1}/{len(jobs)}] {res['iid']}", flush=True)
    print(f"[重算] 完成 {len(new)} 题")

    old = {}
    for line in open(os.path.join(args.rundir, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        old[r["iid"]] = r

    # S4 下各题的真实 m 分层（S4 改变 m，可能跨层）
    def layer(m):
        if m == 1:
            return "single"
        if 2 <= m <= K_MAIN:
            return "main"
        if m > K_MAIN:
            return "over20"
        return "m0"

    moved = Counter()
    for iid, r in new.items():
        m_s1 = labels[iid]["m"]["S1"]
        m_s4 = labels[iid]["m"]["S4_from_S1"]
        if layer(m_s1) != layer(m_s4):
            moved[f"{layer(m_s1)} -> {layer(m_s4)}"] += 1

    def getfull(rec, b, k):
        """new（内存态）的键是 int，old（json 回读）的键是 str，统一取值。"""
        d = rec["baselines"][b]
        return d[k]["full"] if k in d else d[str(k)]["full"]

    # 完整覆盖率对比（只在这 53 题上）
    cmp_rows = []
    for b in BASES:
        for k in (K_MAIN, K_SECOND):
            n_s1 = sum(1 for iid in new if getfull(old[iid], b, k))
            n_s4 = sum(1 for iid in new if getfull(new[iid], b, k))
            cmp_rows.append({"baseline": b, "K": k,
                             "full_s1": n_s1, "full_s4": n_s4,
                             "delta": n_s4 - n_s1})

    print("\n## S4 敏感性：53 题上的完整覆盖变化\n")
    print("| 基线 | K | S1 真值 | S4 真值 | Δ |")
    print("|---|---:|---:|---:|---:|")
    for r in cmp_rows:
        print(f"| {r['baseline']} | {r['K']} | {r['full_s1']} | {r['full_s4']} | "
              f"{r['delta']:+d} |")

    print(f"\n分层迁移（S1 → S4）：{dict(moved) if moved else '无跨层迁移'}")

    # 主评测集完整覆盖率在 S4 口径下的估汁（只对这 53 题替换）
    main_s1 = [iid for iid in old if layer(labels[iid]["m"]["S1"]) == "main"]
    est = {}
    for b in BASES:
        n_s1 = sum(1 for iid in main_s1 if getfull(old[iid], b, K_MAIN))
        tweak = 0
        for iid in new:
            if layer(labels[iid]["m"]["S1"]) == "main" and layer(labels[iid]["m"]["S4_from_S1"]) == "main":
                a = getfull(old[iid], b, K_MAIN)
                c = getfull(new[iid], b, K_MAIN)
                tweak += (int(c) - int(a))
        est[b] = {"main_n": len(main_s1), "fc20_s1": n_s1,
                  "fc20_s4_est": n_s1 + tweak,
                  "pct_s1": round(n_s1 / len(main_s1) * 100, 2),
                  "pct_s4": round((n_s1 + tweak) / len(main_s1) * 100, 2)}

    print("\n## 主评测集完整覆盖@20：S1 vs S4（近似，仅替换同层 53 题）\n")
    print("| 基线 | S1 | S4（估算） | Δpp |")
    print("|---|---:|---:|---:|")
    for b in BASES:
        e = est[b]
        print(f"| {b} | {e['pct_s1']:.2f}% | {e['pct_s4']:.2f}% | "
              f"{e['pct_s4']-e['pct_s1']:+.2f} |")
    print("\n> 注：S4 会改变部分题的 `m`，从而改变它们所属的分层；"
          "此处的估算**只替换仍留在主评测集的题**，跨层迁移计在 `layer_migration`。"
          "因此这是近似值，不是严格重算。")

    out = {
        "premise": {"n_differing": len(differing), "s4_subset_of_s1": True,
                    "n_recomputed": len(new)},
        "layer_migration": dict(moved),
        "per_baseline_on_53": cmp_rows,
        "main_estimate": est,
        "note": ("S4 敏感性为**近似**：只在 53 题上用 S4 真值重算，"
                 "其余题 S1 与 S4 集合相同（已证 S4 ⊆ S1 且计数相等）。"
                 "跨层迁移的题未重新计入分母。"),
    }
    p = os.path.join(args.rundir, "s4_sensitivity.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
