"""机制运行器：一个机制 × 一批题 → 指标 + 三条记录。

用法
----
    python runner.py --mech M3 --limit 30
    python runner.py --mech M3 --limit 30 --also M3nogroup   # 做互补性对比

产物写入 runs/early-probes/009-mechanism-library/<ts>-<mech>/。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P

try:
    import pool_cache as PC
    _HAS_CACHE = PC.has_cache()
except Exception:
    PC, _HAS_CACHE = None, False

ROOT = Path(__file__).resolve().parents[3]
POOL_TOP = 200


def _load_pool(iid):
    """优先用池缓存（建池与本机制无关，可跨机制复用）。"""
    if _HAS_CACHE:
        return PC.CachedPool(iid), None
    p = P.Pool(iid)
    terms, _ = P.issue_terms(iid)
    p.build(terms)
    return p, terms


def run_mech(mech_factory, iids, gold, verbose=True, **kw):
    per_task, costs, errs = {}, [], {}
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        if iid not in gold:
            continue
        try:
            p, terms = _load_pool(iid)
            if terms is None:
                terms, text = P.issue_terms(iid)
            else:
                _, text = P.issue_terms(iid)
            cand = p.pool(POOL_TOP)
            pred = mech_factory().run(p=cand, q_terms=terms, text=text,
                                      budget=10, **kw)
            per_task[iid] = E.evaluate_one(gold[iid], pred)
            p.close()
        except Exception as e:
            errs[iid] = f"{type(e).__name__}: {e}"
            if verbose:
                print(f"  ! {iid}: {errs[iid]}")
        if verbose and n % 25 == 0:
            print(f"  ... {n}/{len(iids)}  {time.time()-t0:.1f}s", flush=True)
    costs.append(E.cost_record(wall_s=time.time() - t0))
    return per_task, costs, errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", required=True)
    ap.add_argument("--limit", type=int, default=0,
                    help="调试抽样题数；默认 0 = 全量（函数级 294 / 文件级 300）")
    ap.add_argument("--also", default=None, help="对照机制 id（用于互补性）")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    import mechanism as M
    import importlib

    # 加载所有机制模块以完成注册
    for mod in ("m0_baseline", "m3_reponav", "m5_rivet"):
        try:
            importlib.import_module(mod)
        except ImportError:
            pass

    if args.mech not in M.REGISTRY:
        print(f"未注册机制 {args.mech}；已注册: {sorted(M.REGISTRY)}")
        return 1
    cls = M.REGISTRY[args.mech]

    lite = P.lite_ids()
    gold = E.load_gold(lite)
    # 默认全量；--limit 仅用于调试
    if args.limit and args.limit < len(gold):
        by_repo = {}
        for iid in sorted(gold):
            by_repo.setdefault(iid.split("__")[0], []).append(iid)
        iids, i = [], 0
        while len(iids) < args.limit:
            moved = False
            for repo in sorted(by_repo, key=lambda r: -len(by_repo[r])):
                if i < len(by_repo[repo]) and len(iids) < args.limit:
                    iids.append(by_repo[repo][i])
                    moved = True
            if not moved:
                break
            i += 1
        iids.sort()
        print(f"[调试抽样 {len(iids)} 题]")
    else:
        iids = sorted(gold)

    n_func = sum(1 for x in iids if gold[x]["function_level"])
    print(f"题数 {len(iids)}：函数级可评 {n_func}，文件级可评 {len(iids)}")

    # 包一层：机制签名是 run(pool, q_terms, text, budget)
    def factory():
        inst = cls()
        class W:
            def run(self, p, q_terms, text, budget=10, **kw):
                return inst.run(p, q_terms, text, budget=budget, **kw)
        return W()

    print(f"机制 {args.mech}  池 {POOL_TOP}\n")
    per_task, costs, errs = run_mech(factory, iids, gold, **{})

    agg = E.aggregate(per_task)
    print("\n== 主指标 ==")
    print(f"  文件级 n={agg['n_file_level']}  文件 MRR {agg['file_mrr']:.4f}  "
          f"文件命中@10 {agg['file_hit@10']:.2%}")
    if "recall@10" in agg:
        print(f"  函数级 n={agg['n_function_level']}  召回@10 {agg['recall@10']:.2%}  "
              f"NDCG@10 {agg['ndcg@10']:.4f}  完整覆盖@10 {agg['full@10']:.2%}")
        print(f"  命中 {agg['total_hits']}/{agg['total_gold']}")

    print("\n== 记录一：能力边界 ==")
    cb = E.capability_boundary(per_task, E.XCHECK)
    print(f"  恢复 {cb['n_recovered']}  遗漏 {cb['n_missed']}  "
          f"遗漏率 {cb['miss_rate']:.2%}")
    for tag in ("recovered", "missed"):
        if tag in cb:
            print(f"  {tag}: {cb[tag]}")

    print("\n== 记录三：成本 ==")
    print(f"  {costs[0]}")

    print("\n== 分层（按 m）==")
    for k, v in E.stratified(per_task, gold).items():
        if "recall@10" in v:
            print(f"  {k:<10s} n={v['n']:<3d} 召回 {v['recall@10']:.2%}  "
                  f"覆盖 {v['full@10']:.2%}")
        else:
            print(f"  {k:<10s} n={v['n']:<3d} 文件 MRR {v['file_mrr']:.4f}  "
                  f"文件命中 {v['file_hit@10']:.2%}")

    if errs:
        print(f"\n异常 {len(errs)} 题: {list(errs)[:5]}")

    # 对照
    comp = None
    if args.also and args.also in M.REGISTRY:
        print(f"\n== 对照 {args.also}（互补性）==")
        cls2 = M.REGISTRY[args.also]
        def factory2():
            inst = cls2()
            class W2:
                def run(self, p, q_terms, text, budget=10, **kw):
                    return inst.run(p, q_terms, text, budget=budget, **kw)
            return W2()
        pt2, _, _ = run_mech(factory2, iids, gold, verbose=False)
        agg2 = E.aggregate(pt2)
        if "recall@10" in agg2:
            print(f"  {args.also}: 召回 {agg2['recall@10']:.2%}  "
                  f"覆盖 {agg2['full@10']:.2%}  文件MRR {agg2['file_mrr']:.4f}")
        comp = E.complementarity(per_task, pt2)
        print(f"  配对: both={comp['both']} only_{args.mech}={comp['only_a']} "
              f"only_{args.also}={comp['only_b']} neither={comp['neither']}")
        print(f"  并集命中 {comp['union_hits']}  Jaccard {comp['jaccard']}")

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-{args.mech}")
    outdir.mkdir(parents=True, exist_ok=True)
    # 可达性拆分：A0 读数必须报「池内可达 / 池内不可达」两档，否则会被误读
    try:
        pool_of = {iid: PC.CachedPool(iid).pool(POOL_TOP)
                   for iid in per_task if _HAS_CACHE}
    except Exception:
        pool_of = {}
    reach = E.reach_split(per_task, pool_of) if pool_of else None
    with (outdir / "result.json").open("w", encoding="utf-8", newline="\n") as f:
        json.dump({
            "mech": args.mech,
            "mech_info": M.get(args.mech).info(),
            "gold_key": E.GOLD_KEY,          # 口径必须留档，否则无法判断是否可比
            "pool_top": POOL_TOP,
            "n": len(per_task),
            "aggregate": agg,
            "capability": cb,
            "reach_split": reach,
            "cost": costs[0],
            "stratified": E.stratified(per_task, gold),
            "complementarity": comp,
            "errors": errs,
        }, f, ensure_ascii=False, indent=2)
    with (outdir / "per_task.jsonl.gz").open("wb") as raw:
        import gzip as _gz
        with _gz.GzipFile(fileobj=raw, mode="wb") as f:
            for iid, v in per_task.items():
                f.write((json.dumps({
                    "iid": iid, "recall": v["recall"], "ndcg": v["ndcg"],
                    "file_mrr": v["file_mrr"], "file_hit": v["file_hit"],
                    "full": v["full"],
                    "hits": v["hits"], "m": v["m"], "target": v["target"],
                    "recovered": sorted([list(x) for x in v["recovered"]]),
                    "missed": sorted([list(x) for x in v["missed"]]),
                }, ensure_ascii=False) + "\n").encode("utf-8"))
    print(f"\n产物: {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
