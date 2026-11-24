# -*- coding: utf-8 -*-
"""五臂等预算对照 runner（用户 2026-11-14 授权实施）。

预注册（运行前冻结，不随结果调整）：
  研究问题：固定 plan、等预算、同框架下，「按行为解释分歧成组选择关联证据」
            是否比简单回填 / 相关性装包 / 扩大上下文 / 仅签名 更能改善最终定位。
  底座：M4/M4F 统一框架（P1/F2），不做 1:1 复现。
  臂：A 简单回填 / B 相关性装包 / C 扩大上下文 / D 仅签名 / E 成组关联证据
  冻结：同一 iid、同一固定 plan、同一 judge 提示与 max_tokens、同一 budget=10、
        同一最终排序规则、同一 gold 口径 S1。
  唯一允许变化：第二次调用看到的源码集合/形态。
  主指标顺序（§17.11 第4条）：函数召回@10 → NDCG@10 → 文件MRR → 多函数完整覆盖@10
                              → 调用/词元/时间。
  三类测量分开（§17.11 第3条）：S2 候选覆盖 / S3 可见源码覆盖 / 最终函数排序。
  有效判据：仅中间覆盖提高而最终排名未改善，不判为方法有效。

AGENTS.md §7：memguard.watch()、逐轮 w.close()+del+gc.collect()、逐题落盘 rows.jsonl
（可断点续跑）、每 N 题打印 RSS 与 Pool._cache。起长任务前报耗时/内存量级。
"""
from __future__ import annotations

import argparse
import gc
import json
import statistics as st
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import trace as TRACE
import mechanism as M
import memguard
import m4_curaloc                # noqa: F401  (注册 M4)
import m4f_curaloc_body          # noqa: F401  (M4FPlanner)
import m4f_five_arms             # noqa: F401  (注册 A-E)

ROOT = HERE.parents[2]
ARMS = ("A", "B", "C", "D", "E")
ARM_MID = {"A": "M4F-A", "B": "M4F-B", "C": "M4F-C", "D": "M4F-D", "E": "M4F-E"}
ENABLE = ("open_pool", "structure", "source")
NL = chr(10)
LOGEVERY = 10


def sampling(gold, n):
    by_repo = {}
    for iid in sorted(gold):
        by_repo.setdefault(iid.split("__")[0], []).append(iid)
    out, i = [], 0
    while len(out) < n:
        moved = False
        for repo in sorted(by_repo, key=lambda r: -len(by_repo[r])):
            if i < len(by_repo[repo]) and len(out) < n:
                out.append(by_repo[repo][i]); moved = True
        if not moved: break
        i += 1
    return sorted(out)


def gold_set(iid, gold):
    return {tuple(t) for t in (gold[iid].get("targets") or [])}


def make_plan(iid, enable):
    """一次 M4 规划，固定下来给五臂复用（1 次 API/题）。"""
    terms, text = P0.issue_terms(iid)
    mech = M.REGISTRY["M4"]()
    w = P1.P1World(iid, enable=enable)
    try:
        w.build(terms)
        allf = w.all_functions()
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"]); files.append(f["path"])
            if len(files) >= mech.params["f_files"]: break
        plan, idx = mech.plan(w, terms, text, files)
    finally:
        w.close()
    del w; gc.collect()
    if not plan: return None
    start = plan.get("start")
    return {"start": (start["path"], start["qname"]) if start else None,
            "start_key": plan.get("start_key"),
            "relation": plan.get("relation"),
            "hypothesis": plan.get("hypothesis")}


def run_arm(arm, iid, fixed_plan, gold, enable, repeats=1):
    """用固定 plan 跑一臂；逐轮 close+gc；返回逐题读数。"""
    terms, text = P0.issue_terms(iid)
    gset = gold_set(iid, gold)
    outs = []
    for _ in range(repeats):
        cls = M.REGISTRY[ARM_MID[arm]]
        mech = cls()
        tr = TRACE.Trace(iid=iid)
        w = P1.P1World(iid, enable=enable, trace=tr)
        try:
            w.build(terms)
            pred = mech.run_world_fixed_plan(w, terms, text, fixed_plan, budget=10)
            ev = E.evaluate_one(gold[iid], pred)
            led = w.ledger.summary()
            # 三类覆盖（机制执行后、gold 关联后；不回写轨迹）
            cands = getattr(mech, "last_cands", None)
            bodies = getattr(mech, "last_bodies", None) or []
            s2 = len({(f["path"], f["qname"]) for f in cands} & gset) if cands else None
            s3 = len({(b["func"]["path"], b["func"]["qname"]) for b in bodies} & gset) if bodies else 0
            final = len(set(tuple(x) for x in pred[:10]) & gset)
            outs.append({"pred": [list(x) for x in pred], "ev": ev, "ledger": led,
                         "s2_cover": s2, "s3_visible": s3, "final_hit": final,
                         "judge_ok": getattr(mech, "last_judge_ok", None),
                         "judgments": getattr(mech, "last_judgments", None),
                         "groups": getattr(mech, "last_groups", None)})
        finally:
            w.close()
        del w, mech, tr
        gc.collect()
    return outs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="0=全量300")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--iids", default=None)
    ap.add_argument("--spec", default=None,
                    help="冻结批次 spec.json（含 iids），优先于 --iids/--limit")
    args = ap.parse_args()
    memguard.watch()

    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    if args.spec:
        iids = json.loads(Path(args.spec).read_text(encoding="utf-8"))["iids"]
        print("载入冻结题单 %s -> %d 题" % (args.spec, len(iids)))
    elif args.iids:
        iids = [x.strip() for x in args.iids.split(",") if x.strip()]
    elif args.limit:
        iids = sampling(gold, args.limit)
    else:
        iids = sorted(gold)

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        time.strftime("%Y%m%dT%H%M") + "-M4F-five-arms")
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    plans_path = outdir / "fixed-plans.jsonl"

    done = set()
    if args.resume and rows_path.exists():
        for line in rows_path.open(encoding="utf-8"):
            try: done.add(json.loads(line)["iid"])
            except Exception: pass
        print("断点续跑：已完成 %d 题" % len(done))

    print("五臂对照：A简单回填 / B相关性装包 / C扩大上下文 / D仅签名 / E成组关联证据")
    print("题数 %d，每臂重复 %d，固定 plan；每次定位 = 1 规划 + 1 判断 = 2 次调用" % (
          len(iids), args.repeats))
    print("预计：零调用校验后全量约 300×(1规划+5判断)=1800 次 API；峰值 RSS < 1 GB")
    print("输出 %s" % outdir)
    print("=" * 88, flush=True)

    t0 = time.time()
    fh = rows_path.open("a", encoding="utf-8")
    pf = plans_path.open("a", encoding="utf-8")
    try:
        for n, iid in enumerate(iids, 1):
            if iid in done: continue
            fp = make_plan(iid, ENABLE)
            if fp is None:
                print("  [%d/%d] %s 规划失败，跳过" % (n, len(iids), iid), flush=True)
                continue
            pf.write(json.dumps({"iid": iid, "plan": fp}, ensure_ascii=False) + NL); pf.flush()
            row = {"iid": iid, "m": gold[iid].get("m", 0),
                   "n_gold": len(gold_set(iid, gold)), "plan_start": fp["start"],
                   "arms": {}}
            for arm in ARMS:
                outs = run_arm(arm, iid, fp, gold, ENABLE, args.repeats)
                row["arms"][arm] = {
                    "recall": st.mean(o["ev"]["recall"] for o in outs if o["ev"]["recall"] is not None)
                             if any(o["ev"]["recall"] is not None for o in outs) else None,
                    "ndcg": st.mean(o["ev"]["ndcg"] for o in outs if o["ev"]["ndcg"] is not None)
                           if any(o["ev"]["ndcg"] is not None for o in outs) else None,
                    "full": st.mean(o["ev"]["full"] for o in outs if o["ev"]["full"] is not None)
                           if any(o["ev"]["full"] is not None for o in outs) else None,
                    "file_mrr": st.mean(o["ev"]["file_mrr"] for o in outs),
                    "tokens": st.mean(o["ledger"]["total_tokens_est"] for o in outs),
                    "gen_calls": st.mean(o["ledger"]["gen_calls"] for o in outs),
                    "funcs_read": st.mean(o["ledger"]["funcs_read"] for o in outs),
                    "lines_read": st.mean(o["ledger"]["lines_read"] for o in outs),
                    "s2_cover": outs[0]["s2_cover"],
                    "s3_visible": st.mean(o["s3_visible"] for o in outs),
                    "final_hit": st.mean(o["final_hit"] for o in outs),
                    "pred_first": outs[0]["pred"],
                    "judge_ok": outs[0]["judge_ok"],
                    "groups": outs[0]["groups"] if arm == "E" else None,
                }
            fh.write(json.dumps(row, ensure_ascii=False) + NL); fh.flush()
            if n % LOGEVERY == 0:
                cur = memguard.check(note="five-arms")
                print("  %3d/%d  RSS=%.0fMB  Pool._cache=%d  %.0fs" % (
                      n, len(iids), cur, len(P0.Pool._cache), time.time()-t0), flush=True)
            else:
                print("  [%d/%d] %s  A=%s B=%s C=%s D=%s E=%s (%.0fs)" % (
                      n, len(iids), iid,
                      row["arms"]["A"]["final_hit"], row["arms"]["B"]["final_hit"],
                      row["arms"]["C"]["final_hit"], row["arms"]["D"]["final_hit"],
                      row["arms"]["E"]["final_hit"], time.time()-t0), flush=True)
    finally:
        fh.close(); pf.close()

    # 汇总（去重）
    rows = {}
    for line in rows_path.open(encoding="utf-8"):
        try: r = json.loads(line); rows[r["iid"]] = r
        except Exception: pass
    rows = list(rows.values())
    tot_g = sum(r["n_gold"] for r in rows)
    n_eval = sum(1 for r in rows if r["m"] > 0)
    agg = {}
    for arm in ARMS:
        hits = sum(r["arms"][arm]["final_hit"] for r in rows)
        agg[arm] = {
            "hits": hits,
            "recall": round(hits/tot_g, 6) if tot_g else None,
            "ndcg": round(st.mean(r["arms"][arm]["ndcg"] for r in rows if r["arms"][arm]["ndcg"] is not None), 6) if n_eval else None,
            "full": round(st.mean(r["arms"][arm]["full"] for r in rows if r["arms"][arm]["full"] is not None), 6) if n_eval else None,
            "file_mrr": round(st.mean(r["arms"][arm]["file_mrr"] for r in rows), 6),
            "tokens": round(st.mean(r["arms"][arm]["tokens"] for r in rows), 1),
            "gen_calls": round(st.mean(r["arms"][arm]["gen_calls"] for r in rows), 2),
            "s2_cover": sum(r["arms"][arm]["s2_cover"] or 0 for r in rows),
            "s3_visible": round(st.mean(r["arms"][arm]["s3_visible"] for r in rows), 4),
        }
    # 配对 E vs 各臂（命中至少一个 gold，n=可评价题）
    paired = {}
    for other in ("A","B","C","D"):
        e_only = b_only = both = 0
        for r in rows:
            if r["m"] <= 0: continue
            eh = r["arms"]["E"]["final_hit"] > 0
            oh = r["arms"][other]["final_hit"] > 0
            if eh and not oh: e_only += 1
            elif oh and not eh: b_only += 1
            elif eh and oh: both += 1
        paired["E_vs_"+other] = {"e_only": e_only, "other_only": b_only, "both": both}
    summary = {"meta": {"n_tasks": len(rows), "gold_total": tot_g,
                        "n_evaluable": n_eval, "wall_s": round(time.time()-t0,1),
                        "repeats": args.repeats, "arms": list(ARMS),
                        "note": "固定 plan 跨五臂；仅第二次调用证据集合/形态不同"},
               "aggregate": agg, "paired": paired}
    (outdir/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(NL + "===== 主结果（%d 题，gold %d）=====" % (len(rows), tot_g))
    print("%-3s %8s %8s %8s %9s %9s %9s" % ("臂","命中","召回","NDCG","文件MRR","S2覆盖","S3可见"))
    for arm in ARMS:
        a = agg[arm]
        print("%-3s %8d %8.4f %8s %9.4f %9d %9s" % (
              arm, a["hits"], a["recall"] or 0, a["ndcg"], a["file_mrr"],
              a["s2_cover"], a["s3_visible"]))
    print(NL + "配对 E vs 各臂（e_only / other_only / both）：")
    for k, v in paired.items(): print("  %-8s %s" % (k, v))
    print(NL + "写出 %s / rows.jsonl / fixed-plans.jsonl" % (outdir/"summary.json"))


if __name__ == "__main__":
    main()