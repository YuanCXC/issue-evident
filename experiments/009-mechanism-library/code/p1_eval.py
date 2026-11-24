"""P1 机制的小样本评测：先验可用性，再决定是否值得全量。

为什么要分层抽样而不是取前 N 题
------------------------------
`lite_ids()` 按字母序排列，前 N 题全部落在 astropy/django，跨 repo 偏差极大。
本脚本按 repo 分层轮转抽样，保证每个 repo 都被覆盖。

为什么必须先小样本
----------------
P1 机制要调模型。全量 294 题 × 每题 1 次调用 = 294 次，受 RPM 限制需数十分钟。
更关键的是：**如果机制在 40 题上就没有任何信号，全量只是把同一个负结果放大**。
小样本的作用是尽早发现「管线跑不通」「规划失败率高」「成本失控」这类硬问题，
不是用来挑参数——参数挑选必须另行预注册，不能在小样本上试到好看为止。

用法
----
    python p1_eval.py --mech M4 --limit 40
    python p1_eval.py --mech M4 --limit 40 --enable ""     # 退化对照
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import pool_cache as PC
import p1_access as P1
import p1_mechanism as PM

ROOT = Path(__file__).resolve().parents[3]
ALL_CAPS = ("open_pool", "structure", "source")
# 别名模块：M0 基线在前（P1 评测必须与 P0 基线对照），P1 机制在后。
P1_MODULES = ("m0_baseline", "m3_reponav", "m5_rivet", "m4_curaloc", "m1_blagent")


def load_modules():
    import importlib
    import mechanism as M
    for mod in P1_MODULES:
        try:
            importlib.import_module(mod)
        except ImportError:
            pass
    return M


def stratified_ids(gold, n, seed=20261109):
    """按 repo 分层轮转抽样。"""
    by_repo = {}
    for iid in sorted(gold):
        by_repo.setdefault(iid.split("__")[0], []).append(iid)
    out, i = [], 0
    repos = sorted(by_repo, key=lambda r: -len(by_repo[r]))
    while len(out) < n:
        moved = False
        for r in repos:
            if i < len(by_repo[r]) and len(out) < n:
                out.append(by_repo[r][i])
                moved = True
        if not moved:
            break
        i += 1
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", required=True)
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--enable", default=",".join(ALL_CAPS))
    ap.add_argument("--compare", default="M0")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    M = load_modules()
    if args.mech not in M.REGISTRY:
        print(f"未注册 {args.mech}；有 {sorted(M.REGISTRY)}")
        return 1
    mech = M.REGISTRY[args.mech]()
    enable = tuple(x.strip() for x in args.enable.split(",") if x.strip())

    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    iids = stratified_ids(gold, args.limit)

    info = mech.info_p1() if isinstance(mech, PM.P1Mechanism) else mech.info()
    print(f"机制 {args.mech} {info['name']} ({info['paper']})")
    print(f"  档位 {info['tier']}  忠实度 {info['fidelity']}")
    print(f"  开启能力 {enable if enable else '(全关)'}")
    nrepo = len({i.split("__")[0] for i in iids})
    print(f"\n分层抽样 {len(iids)} 题，覆盖 {nrepo} 个 repo\n")

    # 基线：M0（池内截断），零调用
    M0 = M.REGISTRY[args.compare]
    base = {}
    for iid in iids:
        terms, text = P0.issue_terms(iid)
        cand = PC.CachedPool(iid).pool(200)
        pred = M0().run(cand, terms, text, budget=10)
        base[iid] = E.evaluate_one(gold[iid], pred)

    per_task, ledgers, plan_fail = {}, [], []
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid, enable=enable)
        try:
            w.build(terms)
            pred = mech.run_world(w, terms, text, budget=10)
            per_task[iid] = E.evaluate_one(gold[iid], pred)
            ledgers.append(w.ledger.summary())
            ok = getattr(mech, "last_plan_ok", None)
            if ok is False:
                plan_fail.append(iid)
        except Exception as e:
            print(f"  ! {iid}: {type(e).__name__}: {e}")
        finally:
            w.close()
        if n % 5 == 0:
            print(f"  ... {n}/{len(iids)}  {time.time()-t0:.0f}s", flush=True)

    def agg_of(d):
        return E.aggregate(d)

    a_mech = agg_of(per_task)
    a_base = agg_of(base)

    def show(tag, a):
        if "recall@10" in a:
            print(f"  {tag:<8s} n={a['n_function_level']}  "
                  f"召回 {a['recall@10']:.2%}  NDCG {a['ndcg@10']:.4f}  "
                  f"覆盖 {a['full@10']:.2%}  文件MRR {a['file_mrr']:.4f}")
        else:
            print(f"  {tag:<8s} 文件MRR {a['file_mrr']}")

    print("\n== 主指标 ==")
    show(args.compare, a_base)
    show(args.mech, a_mech)

    # 迁移
    rec, deg, both_ok, both_fail = [], [], 0, 0
    for iid in per_task:
        b, o = base[iid], per_task[iid]
        if b["full"] is None:
            continue
        bs, os_ = b["full"] > 0.5, o["full"] > 0.5
        if not bs and os_:
            rec.append(iid)
        elif bs and not os_:
            deg.append(iid)
        elif bs and os_:
            both_ok += 1
        else:
            both_fail += 1
    print(f"\n== 迁移矩阵 ==")
    print(f"  恢复 {len(rec)}  退化 {len(deg)}  净 {len(rec)-len(deg):+d}")
    if rec:
        print(f"  恢复: {rec}")
    if deg:
        print(f"  退化: {deg}")

    # 成本
    def tot(k):
        return sum(x.get(k, 0) for x in ledgers)

    nt = max(1, len(per_task))
    print(f"\n== 成本 ==")
    print(f"  生成式调用 {tot('gen_calls')}  检索 {tot('retrievals')}  "
          f"读函数 {tot('funcs_read')}")
    print(f"  token: 提示 {tot('gen_prompt_tokens'):,}  "
          f"输出 {tot('gen_output_tokens'):,}  "
          f"源码估 {tot('read_tokens_est'):,}")
    print(f"  合计 {tot('total_tokens_est'):,}  "
          f"单题均 {tot('total_tokens_est')//nt:,}  耗时 {time.time()-t0:.0f}s")
    if plan_fail:
        print(f"  规划失败 {len(plan_fail)}/{nt} 题（{len(plan_fail)/nt:.1%}）"
              f" ← 退回基线，**必须报**，不能算作机制无效")

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-{args.mech}-p1-smoke")
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "result.json").write_text(json.dumps({
        "mech": args.mech, "mech_info": info, "tier": "P1",
        "enable": list(enable), "gold_key": E.GOLD_KEY,
        "n": len(per_task), "iids": iids,
        "aggregate": a_mech, "baseline": a_base,
        "migrate": {"recovered": rec, "degraded": deg,
                    "both_ok": both_ok, "both_fail": both_fail,
                    "net": len(rec) - len(deg)},
        "cost": {k: tot(k) for k in
                 ("gen_calls", "retrievals", "funcs_read", "lines_read",
                  "chars_read", "read_tokens_est", "gen_prompt_tokens",
                  "gen_output_tokens", "embed_tokens", "total_tokens_est")},
        "plan_fail": plan_fail,
        "wall_s": round(time.time() - t0, 1),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物: {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
