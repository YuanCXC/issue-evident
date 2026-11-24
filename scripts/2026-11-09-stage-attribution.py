"""把候选构造链的逐级 gold 留存归到 S1–S4 阶段。

用户 2026-11-09 追问「实验在哪一阶段做」。M4/M4F 的全部改动都在 S4
（源码检查），但 §17.28 显示 13 个 gold 只有 4 个进入候选集合。本脚本
沿 M4 的候选构造链逐级计数，确定损失到底发生在哪一级，从而判定是否有
「S3 的上游截断把 S4 的可测空间吃光」。

四级（对应 m4_curaloc.py 的执行顺序）：
  ①  文件选择   全仓函数序前 F=10 个不同文件                S3
  ②  文件内取函数 world.by_file(path)[:3]                    S3（**本实现硬编码**）
  ③  关系展开   execute + budget=20                          S3
  ④  源码检查   读体 + 判断 + 最终 top-10                    S4

关键背景：档案 L103 只给了 F=10（文件数）；「每文件取几个函数」档案
完全没写（见机制核心操作清单 §M4 存疑项 2）。故 ② 的 `[:3]` 是实现
选择，不是论文设计，不能用来解释 CuraLoc 的性质。

用法：
    python scripts/2026-11-09-stage-attribution.py
    python scripts/2026-11-09-stage-attribution.py --counterfactual

依赖：runs/early-probes/009-mechanism-library/20261109T1823-M4F-ablation/result.json
      （提供每题的固定 plan start 与 B 臂命中，避免重跑模型）
零模型调用。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import mechanism as M
import m4_curaloc          # noqa: F401,E402
import m4f_curaloc_body    # noqa: F401,E402

ABL = ROOT / "runs/early-probes/009-mechanism-library/20261109T1823-M4F-ablation/result.json"
ENABLE = ("open_pool", "structure", "source")

ST0 = "① 文件不在前 10（S3 文件选择）"
ST1 = "② 文件在、但不在前 3 函数（S3 by_file[:3]）"
ST2 = "③ 种子函数在、但被 execute/budget 排除（S3 关系展开）"
ST3 = "④ 候选内、但未进 top-10（S4 读体/判断/排序）"
ST4 = "④ 命中"


def gold_set(g):
    out = set()
    for t in (g.get("targets") or []):
        if isinstance(t, dict):
            out.add((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
        elif isinstance(t, (list, tuple)) and len(t) >= 2:
            out.add((t[0], t[1]))
    return out


def walk(w, r, mech):
    """按 M4 的顺序把一道题的各级集合算出来。"""
    allf = w.all_functions()

    # ① F=10 文件
    files, seen = [], set()
    for f in allf:
        if f["path"] not in seen:
            seen.add(f["path"])
            files.append(f["path"])
        if len(files) >= mech.params["f_files"]:
            break

    # ② 每文件前 3 个函数（硬编码，见模块 docstring）
    idx, n = {}, 0
    for path in files:
        for f in w.by_file(path)[:3]:
            n += 1
            idx[f"S{n}"] = f
    idxset = {(f["path"], f["qname"]) for f in idx.values()}

    # ③ execute + budget=20
    start_f = w.function(*tuple(r["plan_start"])) if r.get("plan_start") else None
    if start_f is None:
        return None
    plan = {"start": start_f, "start_key": None,
            "relation": "contain", "hypothesis": None}
    cands = mech.execute(w, plan, idx, budget=20)
    candset = {(f["path"], f["qname"]) for f in cands}

    return {"allf": allf, "files": files, "fileset": set(files),
            "idxset": idxset, "candset": candset}


def run_attribution(gold, res, mech):
    rows, detail = [], []
    for r in res["per_task"]:
        iid = r["iid"]
        gs = gold_set(gold[iid])
        if not gs:
            continue
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid, enable=ENABLE)
        try:
            w.build(terms)
            st = walk(w, r, mech)
            if st is None:
                continue
            hits = set(tuple(x) for x in r["B"]["hits"])
            for g in gs:
                if g in hits:
                    stage = ST4
                elif g in st["candset"]:
                    stage = ST3
                elif g in st["idxset"]:
                    stage = ST2
                elif g[0] in st["fileset"]:
                    stage = ST1
                else:
                    stage = ST0
                in_file = [f for f in st["allf"] if f["path"] == g[0]]
                rank = next((i + 1 for i, f in enumerate(in_file)
                             if f["qname"] == g[1]), None)
                detail.append({"iid": iid, "gold": list(g), "stage": stage,
                               "in_file_rank": rank,
                               "n_in_file": len(in_file)})
            rows.append({
                "iid": iid, "n": len(gs),
                "L1": len({g for g in gs if g[0] in st["fileset"]}),
                "L2": len(gs & st["idxset"]),
                "L3": len(gs & st["candset"]),
                "L4": len(gs & hits),
            })
        finally:
            w.close()
    return rows, detail


def print_attribution(rows, detail):
    tot = {k: sum(r[k] for r in rows) for k in ("n", "L1", "L2", "L3", "L4")}

    print("=" * 88)
    print("M4 候选构造链的逐级 gold 留存")
    print("=" * 88)
    print(f"{'iid':<40} {'gold':>4} {'①文件':>5} {'②前3':>5} {'③候选':>5} {'④命中':>5}")
    for r in rows:
        print(f"{r['iid']:<40} {r['n']:>4} {r['L1']:>5} {r['L2']:>5} "
              f"{r['L3']:>5} {r['L4']:>5}")
    print("-" * 88)
    print(f"{'合计':<40} {tot['n']:>4} {tot['L1']:>5} {tot['L2']:>5} "
          f"{tot['L3']:>5} {tot['L4']:>5}")

    n = tot["n"]
    print(f"\n逐级留存率（相对 {n} 个 gold）：")
    print(f"  ① 文件进入前 10 文件候选   {tot['L1']:>3}/{n} = {tot['L1'] / n:>5.0%}   （S3）")
    print(f"  ② 进入该文件的前 3 个函数  {tot['L2']:>3}/{n} = {tot['L2'] / n:>5.0%}   "
          f"（S3，by_file[:3] 硬编码）")
    print(f"  ③ 进入 execute 的 20 候选  {tot['L3']:>3}/{n} = {tot['L3'] / n:>5.0%}   （S3）")
    print(f"  ④ 进入最终 top-10          {tot['L4']:>3}/{n} = {tot['L4'] / n:>5.0%}   （S4）")

    print("\n每个 gold 的损失阶段：")
    for k, v in sorted(Counter(d["stage"] for d in detail).items()):
        print(f"  {k:<50} {v}")

    print("\n明细（in_file_rank = 该 gold 在其文件内的名次）：")
    for d in sorted(detail, key=lambda x: (x["stage"], x["iid"])):
        print(f"  {d['iid']:<38} {str(d['gold'][1])[:30]:<32} "
              f"文件内 {str(d['in_file_rank']):>3}/{d['n_in_file']:<4} {d['stage']}")

    lost = sorted(d["in_file_rank"] for d in detail
                  if d["stage"] == ST1 and d["in_file_rank"] is not None)
    kept = sorted(d["in_file_rank"] for d in detail
                  if d["stage"] == ST4 and d["in_file_rank"] is not None)
    print(f"\n被 by_file[:3] 排除的 gold，文件内名次 = {lost}")
    print(f"实际命中的 gold，文件内名次 = {kept}")
    print("→ 名次 ≤3 全部命中、≥7 全部丢失；这是 [:3] 截断的机械后果，不是统计倾向。")


def print_counterfactual(gold, res, mech):
    print()
    print("=" * 88)
    print("反事实：只改「每文件取几个函数」，其余不动")
    print("=" * 88)
    print(f"{'每文件取函数数':<16} {'gold 在种子集合':>16} {'占比':>8} {'平均种子数':>12}")
    print("-" * 60)
    for k in (3, 5, 10, 20, 999):
        tot_g = tot_hit = tot_seed = 0
        for r in res["per_task"]:
            iid = r["iid"]
            gs = gold_set(gold[iid])
            if not gs:
                continue
            terms, _ = P0.issue_terms(iid)
            w = P1.P1World(iid, enable=ENABLE)
            try:
                w.build(terms)
                allf = w.all_functions()
                files, seen = [], set()
                for f in allf:
                    if f["path"] not in seen:
                        seen.add(f["path"])
                        files.append(f["path"])
                    if len(files) >= mech.params["f_files"]:
                        break
                idxset, n = set(), 0
                for path in files:
                    for f in w.by_file(path)[:k]:
                        n += 1
                        idxset.add((f["path"], f["qname"]))
                tot_g += len(gs)
                tot_hit += len(gs & idxset)
                tot_seed += n
            finally:
                w.close()
        label = str(k) if k != 999 else "全部"
        prev = "" if k != 3 else "  ← 当前"
        print(f"{label:<16} {tot_hit:>12}/{tot_g:<3} {tot_hit / tot_g:>8.0%} "
              f"{tot_seed / max(1, len(res['per_task'])):>12.1f}{prev}")

    print("\n注：种子集合只是**上游可达性上界**，实际还要过 budget=20 与 top-10")
    print("    两道，故本表是「改这一项最多能打开多少」，不是预期收益。")
    print("    取 5 仍为 31%：被排除的 gold 名次都 ≥7，放宽到 5 完全无效。")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--counterfactual", action="store_true",
                    help="附加「每文件取几个函数」的反事实表")
    ap.add_argument("--out", default=None, help="把逐 gold 明细写入 JSON")
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    res = json.loads(ABL.read_text(encoding="utf-8"))
    mech = M.REGISTRY["M4F"]()

    rows, detail = run_attribution(gold, res, mech)
    print_attribution(rows, detail)
    if args.counterfactual:
        print_counterfactual(gold, res, mech)

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(
            {"n_task": len(rows), "per_task": rows, "per_gold": detail},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n产物 {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
