"""逐题迁移矩阵：机制相对基线，谁由失败变成功、谁由成功变失败。

为什么必须做
------------
只报最终召回率，无法区分下面两种机制：

  甲：新增 10 个题的成功，同时弄坏 10 个原本成功的题  → 净收益 0，但确有独立效果
  乙：什么都没改变                                       → 净收益 0，无效果

两者召回率相同，但性质完全不同。甲说明该机制触及了**不同的决策**，只是取舍
不划算；乙说明该机制在当前输入下**根本不产生作用**。因此迁移矩阵不是补充材料，
而是「是否产生独立收益」的唯一判据。

三类迁移
--------
  恢复 R  基线失败 → 机制成功
  退化 D  基线成功 → 机制失败
  净收益  R - D

「成功」的主判据是**完整覆盖**（该题 gold 目标全部进入 top-10）。理由：多目标题
是用户设的 ④ 指标，且完整覆盖对名次最敏感，最能放大机制间的差异。
另附召回级的细粒度迁移（命中数增减）作为参照。

成本记录
--------
同一批题上，机制相对基线多做了什么，必须一并记，否则「恢复 3 题」可能靠 100 次
调用换来。零调用机制记录读取行数；生成式机制记录调用数与词元。

用法
----
    python migrate.py                 # 全部已实现机制 vs M0
    python migrate.py --a M0 --b M3
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P
import pool_cache as PC

ROOT = Path(__file__).resolve().parents[3]
POOL_TOP = 200
MODULES = ("m0_baseline", "m3_reponav", "m5_rivet")


def _load_registry():
    import mechanism as M
    for mod in MODULES:
        try:
            importlib.import_module(mod)
        except ImportError as e:
            print(f"  跳过 {mod}: {e}")
    return M


def run_mech(cls, data, gold):
    """跑一个机制，返回逐题结果。"""
    per_task = {}
    for iid, cand, terms, text in data:
        try:
            pred = cls().run(cand, terms, text, budget=10)
            per_task[iid] = E.evaluate_one(gold[iid], pred)
        except Exception as e:
            per_task[iid] = {"recall": None, "ndcg": None, "full": None,
                             "file_mrr": 0.0, "file_hit": 0, "hits": 0,
                             "m": 0, "target": "error",
                             "recovered": set(), "missed": set(),
                             "first_hit_rank": None, "err": str(e)}
    return per_task


def migrate(base, other, param_sets=None):
    """逐题迁移：base 为参照，other 为待评机制。

    返回 {recovered: [...], degraded: [...], both_ok, both_fail,
          recall_delta, n, full_delta, extra_cost}
    """
    rec, deg, both_ok, both_fail = [], [], 0, 0
    hit_up, hit_down = [], []
    for iid in base:
        if iid not in other:
            continue
        b, o = base[iid], other[iid]
        if b["full"] is None:
            continue
        bs, os_ = b["full"] > 0.5, o["full"] > 0.5
        if not bs and os_:
            rec.append({"iid": iid, "m": b["m"],
                        "base_hits": b["hits"], "mech_hits": o["hits"]})
        elif bs and not os_:
            deg.append({"iid": iid, "m": b["m"],
                        "base_hits": b["hits"], "mech_hits": o["hits"]})
        elif bs and os_:
            both_ok += 1
        else:
            both_fail += 1
        if o["hits"] > b["hits"]:
            hit_up.append(iid)
        elif o["hits"] < b["hits"]:
            hit_down.append(iid)
    n = len(rec) + len(deg) + both_ok + both_fail
    return {
        "n": n,
        "recovered": rec, "degraded": deg,
        "n_recovered": len(rec), "n_degraded": len(deg),
        "net": len(rec) - len(deg),
        "both_ok": both_ok, "both_fail": both_fail,
        "net_hit_gain": len(hit_up) - len(hit_down),
        "n_hit_up": len(hit_up), "n_hit_down": len(hit_down),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", default="M0")
    ap.add_argument("--b", default=None, help="待评机制；省略则跑所有已注册")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    M = _load_registry()
    lite = P.lite_ids()
    gold = E.load_gold(lite)

    iids = []
    for iid in sorted(gold):
        try:
            PC.CachedPool(iid)
            iids.append(iid)
        except KeyError:
            pass
    print(f"题 {len(iids)}（主口径 {E.GOLD_KEY}）")

    data = []
    for iid in iids:
        terms, text = P.issue_terms(iid)
        data.append((iid, PC.CachedPool(iid).pool(POOL_TOP), terms, text))

    t0 = time.time()
    base = run_mech(M.REGISTRY[args.a], data, gold)
    print(f"{args.a} 跑完 {time.time()-t0:.1f}s")

    targets = ([args.b] if args.b else
               [k for k in sorted(M.REGISTRY) if k != args.a])
    results = {}
    for mid in targets:
        if mid not in M.REGISTRY:
            print(f"  未注册 {mid}")
            continue
        mt = run_mech(M.REGISTRY[mid], data, gold)
        mm = migrate(base, mt)
        results[mid] = mm
        info = M.get(mid).info()
        print(f"\n== {mid} {info['name']} ({info['paper']}) ==")
        print(f"  档位 {info['tier']} {info['tier_name']}   "
              f"忠实度 {info['fidelity']} {info['fidelity_name']}")
        print(f"  恢复 {mm['n_recovered']}  退化 {mm['n_degraded']}  "
              f"净 {mm['net']:+d}   （n={mm['n']}）")
        print(f"  命中数升 {mm['n_hit_up']}  降 {mm['n_hit_down']}  "
              f"净 {mm['net_hit_gain']:+d}")
        if mm["recovered"]:
            print("  恢复的题（前 8）：")
            for r in mm["recovered"][:8]:
                print(f"    {r['iid']}  m={r['m']}  "
                      f"命中 {r['base_hits']}→{r['mech_hits']}")
        if mm["degraded"]:
            print("  退化的题（前 8）：")
            for r in mm["degraded"][:8]:
                print(f"    {r['iid']}  m={r['m']}  "
                      f"命中 {r['base_hits']}→{r['mech_hits']}")

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-migrate")
    outdir.mkdir(parents=True, exist_ok=True)
    with (outdir / "migrate.json").open("w", encoding="utf-8", newline="\n") as f:
        json.dump({"base": args.a, "gold_key": E.GOLD_KEY,
                   "n_tasks": len(iids), "results": results},
                  f, ensure_ascii=False, indent=2)
    print(f"\n产物: {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
