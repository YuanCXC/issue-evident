"""P1 机制的运行与评测：与 P0 同一套指标、同一口径，只换信息权限。

设计要点
--------
1. **指标定义不变**：仍用 `evaluate.py`、S1 主口径、top-10 输出。
   变的只有信息权限。若连评价定义都变，就无法判断差异来自权限还是评价。
2. **可达性拆分必须报**：P1 机制在池外目标上也能命中，故「池内可达/不可达」
   的拆分含义与 P0 不同——对 P1 而言，池外可达才算真正的新增能力。
3. **成本必须随分数一起报**：P1 机制读源码、调模型都是要花钱的。
   只报「提升 X pp」不报成本，等于把开销藏起来。

退化对照
--------
`--enable ""` 跑出的结果必须与 P0 基线逐题一致（见 `verify_p1.py` 的 D1）。
这是「收益来自机制而非底座」的唯一证明方式。

用法
----
    python p1_runner.py --mech M4 --limit 0
    python p1_runner.py --mech M4 --enable open_pool,source --limit 30
    python p1_runner.py --mech M4 --compare M0     # 与 P0 基线做迁移矩阵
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
import pool as P0
import p1_access as P1
import p1_mechanism as PM
import trace as TRACE

ROOT = Path(__file__).resolve().parents[3]
ALL_CAPS = ("open_pool", "structure", "source")
P1_MODULES = ("m0_baseline", "m3_reponav", "m5_rivet", "m4_curaloc", "m1_blagent")


def load_p1_mechanisms():
    """加载所有 P1 机制模块以完成注册。"""
    import mechanism as M
    for mod in P1_MODULES:
        try:
            importlib.import_module(mod)
        except ImportError:
            pass
    return M


def run_one(mech, iid, gold, enable, verbose=False, trace_on=False):
    """跑单题。返回 (eval_result, ledger_summary, trace)。

    **隔离的关键顺序**：先 `mech.run_world` 产出定位结果并收集轨迹，
    **然后才**调 `E.evaluate_one` 关联 gold。轨迹在 `evaluate_one` 之前就已
    完整，故轨迹在时间顺序上不可能包含答案。
    """
    terms, text = P0.issue_terms(iid)
    tr = TRACE.Trace(iid=iid) if trace_on else None
    w = P1.P1World(iid, enable=enable, trace=tr)
    try:
        w.build(terms)
        pred = mech.run_world(w, terms, text, budget=10)
        # 到此为止轨迹已定型；evaluate 在构造上无法回写轨迹（Trace 不接受 gold）
        ev = E.evaluate_one(gold[iid], pred)
        return ev, w.ledger.summary(), tr
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--enable", default=",".join(ALL_CAPS),
                    help="开启的能力，逗号分隔；留空字符串 = 全关（退化对照）")
    ap.add_argument("--compare", default=None,
                    help="对照的 P0 机制 id（如 M0），用于迁移矩阵")
    ap.add_argument("--trace", action="store_true",
                    help="落盘检查轨迹到 <outdir>/trace.jsonl.gz；不影响任何行为")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    M = load_p1_mechanisms()
    if args.mech not in M.REGISTRY:
        print(f"未注册 {args.mech}；已注册 {sorted(M.REGISTRY)}")
        return 1
    mech = M.REGISTRY[args.mech]()
    if not isinstance(mech, PM.P1Mechanism):
        print(f"{args.mech} 不是 P1 机制（{type(mech).__name__}）")
        return 1

    enable = tuple(x.strip() for x in args.enable.split(",") if x.strip())
    unknown = set(enable) - set(ALL_CAPS)
    if unknown:
        print(f"未知能力 {unknown}；可选 {ALL_CAPS}")
        return 1

    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]

    info = mech.info_p1()
    print(f"机制 {args.mech} {info['name']} ({info['paper']})")
    print(f"  档位 {info['tier']} {info['tier_name']}  "
          f"忠实度 {info['fidelity']} {info['fidelity_name']}")
    print(f"  阶段 {'+'.join(info['spans'])}  可单阶段消融 {info['isolatable']}")
    print(f"  开启能力: {enable if enable else '(全关，退化对照)'}")
    if info["dropped"]:
        print(f"  已知丢弃: {list(info['dropped'])}")
    print(f"\n题 {len(iids)}（主口径 {E.GOLD_KEY}）\n")

    per_task, ledgers, errs = {}, [], {}
    traces = []
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        try:
            ev, lg, tr = run_one(mech, iid, gold, enable, trace_on=args.trace)
            per_task[iid] = ev
            ledgers.append(lg)
            if tr is not None:
                traces.append(tr)
        except Exception as e:
            errs[iid] = f"{type(e).__name__}: {e}"
            if n <= 5:
                print(f"  ! {iid}: {errs[iid]}")
        if n % 25 == 0:
            print(f"  ... {n}/{len(iids)}  {time.time()-t0:.0f}s  "
                  f"err={len(errs)}", flush=True)

    agg = E.aggregate(per_task)
    print("\n== 主指标 ==")
    if agg.get("file_mrr") is not None:
        print(f"  文件级 n={agg['n_file_level']}  文件 MRR {agg['file_mrr']:.4f}  "
              f"命中@10 {agg['file_hit@10']:.2%}")
    if "recall@10" in agg:
        print(f"  函数级 n={agg['n_function_level']}  "
              f"召回@10 {agg['recall@10']:.2%}  NDCG@10 {agg['ndcg@10']:.4f}  "
              f"覆盖@10 {agg['full@10']:.2%}")
        print(f"  命中 {agg['total_hits']}/{agg['total_gold']}")

    # 成本汇总
    def tot(k):
        return sum(x.get(k, 0) for x in ledgers)

    cost = {k: tot(k) for k in
            ("retrievals", "gen_calls", "funcs_read", "lines_read",
             "chars_read", "read_tokens_est", "gen_prompt_tokens",
             "gen_output_tokens", "embed_tokens", "total_tokens_est")}
    cost["wall_s"] = round(time.time() - t0, 1)
    cost["per_task_tokens"] = round(cost["total_tokens_est"] / max(1, len(per_task)))
    print("\n== 成本 ==")
    print(f"  检索 {cost['retrievals']}  读函数 {cost['funcs_read']}  "
          f"读行 {cost['lines_read']:,}")
    print(f"  模型调用 {cost['gen_calls']}  "
          f"token(源码估) {cost['read_tokens_est']:,}  "
          f"token(模型) {cost['gen_prompt_tokens'] + cost['gen_output_tokens']:,}")
    print(f"  合计 {cost['total_tokens_est']:,}  "
          f"单题均 {cost['per_task_tokens']:,}  {cost['wall_s']}s")

    # 分层
    print("\n== 分层（按 m）==")
    for k, v in E.stratified(per_task).items():
        if "recall@10" in v:
            print(f"  {k:<10s} n={v['n']:<3d} 召回 {v['recall@10']:.2%}  "
                  f"覆盖 {v['full@10']:.2%}")
        else:
            print(f"  {k:<10s} n={v['n']:<3d} 文件MRR {v['file_mrr']:.4f}")

    # 对照迁移
    comp = None
    if args.compare:
        base = {}
        cp = P1.P1World  # 仅用于提示
        M0cls = M.REGISTRY.get(args.compare)
        if not M0cls:
            print(f"\n对照 {args.compare} 未注册")
        else:
            print(f"\n== 对照 {args.compare}（P0 基线，迁移矩阵）==")
            for iid in iids:
                try:
                    terms, text = P0.issue_terms(iid)
                    import pool_cache as PC
                    cand = PC.CachedPool(iid).pool(200)
                    pred = M0cls().run(cand, terms, text, budget=10)
                    base[iid] = E.evaluate_one(gold[iid], pred)
                except Exception:
                    pass
            mm = {"recovered": [], "degraded": [], "both_ok": 0, "both_fail": 0}
            for iid in per_task:
                if iid not in base:
                    continue
                b, o = base[iid], per_task[iid]
                if b["full"] is None:
                    continue
                bs, os_ = b["full"] > 0.5, o["full"] > 0.5
                if not bs and os_:
                    mm["recovered"].append(iid)
                elif bs and not os_:
                    mm["degraded"].append(iid)
                elif bs and os_:
                    mm["both_ok"] += 1
                else:
                    mm["both_fail"] += 1
            nr, nd = len(mm["recovered"]), len(mm["degraded"])
            print(f"  恢复 {nr}  退化 {nd}  净 {nr-nd:+d}")
            if mm["recovered"]:
                print(f"  恢复样例: {mm['recovered'][:8]}")
            if mm["degraded"]:
                print(f"  退化样例: {mm['degraded'][:8]}")
            comp = {"base": args.compare, "n_recovered": nr, "n_degraded": nd,
                    "net": nr - nd,
                    "recovered": mm["recovered"][:50],
                    "degraded": mm["degraded"][:50],
                    "both_ok": mm["both_ok"], "both_fail": mm["both_fail"]}

    if errs:
        print(f"\n异常 {len(errs)} 题: {list(errs)[:5]}")

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-{args.mech}-p1")
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "result.json").write_text(json.dumps({
        "mech": args.mech,
        "mech_info": info,
        "tier": "P1",
        "enable": list(enable),
        "gold_key": E.GOLD_KEY,
        "n": len(per_task),
        "aggregate": agg,
        "cost": cost,
        "stratified": E.stratified(per_task),
        "complementarity": comp,
        "errors": errs,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # 轨迹落盘：**在评测结果写完之后**，且与 result.json 分开存放。
    # 轨迹只含事实，不含 gold；`trace_verify.py` 负责校验这一点。
    if args.trace:
        sink = TRACE.TraceSink(outdir / "trace.jsonl.gz")
        sink.write(traces)
        tot_reads = sum(t.stats()["n_reads"] for t in traces)
        tot_recs = sum(t.stats()["n_records"] for t in traces)
        print(f"\n轨迹: {len(traces)} 题 -> {sink.path}")
        print(f"  记录 {tot_recs:,} 条，其中内容读取 {tot_reads:,} 条 "
              f"（读函数 {cost['funcs_read']:,}，读行 {cost['lines_read']:,}）")
        jud = {j: sum(t.stats()["judgments"][j] for t in traces)
               for j in TRACE.JUDGMENTS}
        print(f"  判断分布: {jud}（本轮应全部为 undetermined）")

    print(f"\n产物: {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
