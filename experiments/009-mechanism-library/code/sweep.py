"""变体扫描：一个机制的参数空间 → 能力边界曲线。

不满足于「机制 X 跑出一个分数」。单个配置无法回答「它能覆盖什么、
遗漏什么」，只能回答「这一次它得了多少分」。本脚本对同一机制扫参数，
给出：
  · 该机制**最好能到多少**（参数上限）
  · 哪个参数是真正的开关（敏感度）
  · 随参数变化的完整曲线（能力边界）

用法
----
    python sweep.py --mech M3
    python sweep.py --mech M3 --limit 60      # 调试
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool_cache as PC
import pool as P

ROOT = Path(__file__).resolve().parents[3]
POOL_TOP = 200


def sweep_points(mech_id: str):
    """每个机制的扫描点（参数组合）。只扫该机制真实存在的参数。"""
    if mech_id == "M3":
        # RepoNav 三块的规模参数：锚点上限 × 兄弟符号上限
        return [{"anchor_max": a, "glimpse_max": g, "target_max": t}
                for a, g, t in product((1, 2), (0, 3, 5), (2, 4))]
    if mech_id == "M5":
        return [{"span_cap": s, "marginal_gain": m}
                for s, m in product((40, 80, 120, 240), (True, False))]
    return [{}]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    import importlib
    import mechanism as M
    for mod in ("m0_baseline", "m3_reponav", "m5_rivet"):
        try:
            importlib.import_module(mod)
        except ImportError:
            pass
    if args.mech not in M.REGISTRY:
        print(f"未注册 {args.mech}；有 {sorted(M.REGISTRY)}")
        return 1

    lite = P.lite_ids()
    gold = E.load_gold(lite)
    all_iids = sorted(gold)
    if args.limit:
        all_iids = all_iids[: args.limit]

    # 缓存里可能缺题：只用有缓存的
    iids = []
    for iid in all_iids:
        try:
            PC.CachedPool(iid)
            iids.append(iid)
        except KeyError:
            pass
    print(f"机制 {args.mech}  可用题 {len(iids)}/{len(all_iids)}  池 {POOL_TOP}\n")
    if not iids:
        print("缓存为空，先跑 pool_cache.py")
        return 1

    # 一次性载入（避免每题重复读文件）
    data = []
    for iid in iids:
        terms, text = P.issue_terms(iid)
        cp = PC.CachedPool(iid)
        data.append((iid, cp.pool(POOL_TOP), terms, text))

    cls = M.REGISTRY[args.mech]
    rows = []
    t_all = time.time()
    for params in sweep_points(args.mech):
        t0 = time.time()
        per_task = {}
        for iid, cand, terms, text in data:
            try:
                pred = cls().run(cand, terms, text, budget=10, **params)
                per_task[iid] = E.evaluate_one(gold[iid], pred)
            except Exception as e:
                per_task[iid] = {"recall": None, "ndcg": None, "full": None,
                                 "file_mrr": 0.0, "file_hit": 0,
                                 "hits": 0, "m": 0, "target": "error",
                                 "recovered": set(), "missed": set(),
                                 "first_hit_rank": None}
        agg = E.aggregate(per_task)
        agg["params"] = params
        agg["wall_s"] = round(time.time() - t0, 1)
        rows.append(agg)
        print(f"  {json.dumps(params, ensure_ascii=False):<40s} "
              f"召回 {agg.get('recall@10') or 0:.2%}  "
              f"NDCG {agg.get('ndcg@10') or 0:.4f}  "
              f"覆盖 {agg.get('full@10') or 0:.2%}  "
              f"文件MRR {agg.get('file_mrr') or 0:.4f}  "
              f"{agg['wall_s']}s", flush=True)

    best = max(rows, key=lambda r: (r.get("recall@10") or 0))
    print(f"\n最优: {json.dumps(best['params'], ensure_ascii=False)}  "
          f"召回 {best.get('recall@10') or 0:.2%}")

    # 敏感度：每个参数取值对召回的影响幅度
    print("\n参数敏感度（各取值下的召回@10）:")
    keys = sorted({k for r in rows for k in r["params"]})
    for k in keys:
        by = {}
        for r in rows:
            by.setdefault(str(r["params"][k]), []).append(r.get("recall@10") or 0)
        vals = {v: sum(x) / len(x) for v, x in by.items()}
        lo, hi = min(vals.values()), max(vals.values())
        print(f"  {k:<14s} " + "  ".join(f"{v}={r:.2%}" for v, r in sorted(vals.items()))
              + f"   跨度 {(hi-lo)*100:.2f}pp")

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-sweep-{args.mech}")
    outdir.mkdir(parents=True, exist_ok=True)
    with (outdir / "sweep.json").open("w", encoding="utf-8", newline="\n") as f:
        json.dump({"mech": args.mech, "n_tasks": len(iids), "pool_top": POOL_TOP,
                   "points": rows, "best": best,
                   "mech_info": M.get(args.mech).info()},
                  f, ensure_ascii=False, indent=2)
    print(f"\n产物: {outdir}  总 {time.time()-t_all:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
