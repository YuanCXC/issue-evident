"""M4F-Body vs M4F-Signature：隔离「第二次调用看到什么」的贡献。

用户 2026-11-09 指定的最重要一项（C）。目的：区分
  · 源码内容的贡献（函数体 vs 仅签名）
  · 多一次模型思考的贡献（两者都调 2 次）
并保留原 M4 作参考基线。

设计
----
三个臂，**固定第一次规划的输出**（用户要求：避免两次实验从不同规划开始）：
  B  M4F-Body      第 2 次调用看到真实函数体（≤5 个，每个 ≤60 行）
  S  M4F-Signature 第 2 次调用**只看到签名**（同样的 5 个函数、同样的提示结构）
  A  M4              原版，1 次调用，确定性排序（参考）

**固定规划的做法**：先跑一次 M4 得到 plan，把 plan 序列化成固定字典，
三个臂都用这一份 plan，不再各自调模型生成。这样 B 与 S 的差异只剩
「第 2 次调用看到什么」，A 的规划也完全一致。

判据（先写死）
  C1 内容是否有独立贡献：B 的 gold 命中 **严格多于** S
  C2 是否存在错误排除：B 相对 A 丢失的 gold 数量 > 0 时，须逐条列出
  C3 判断是否随内容变化：B 的 judgment 分布与 S 显著不同（counter 差 ≥ 3 条）
  C4 稳定性：同一臂重复运行时，gold 命中集合不变的题占比

  C1 不过 → 增益来自「多一次思考」而非源码内容，不支持基于源码反馈的剪枝。
  C1 过但 C2 损失大 → 研究证据判断为何失准。
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import trace as TRACE
import mechanism as M
import m4_curaloc              # noqa: F401
import m4f_curaloc_body       # noqa: F401
import m4f_ablation           # noqa: F401
import llm

ROOT = Path(__file__).resolve().parents[3]


def gold_set(iid, gold):
    g = gold[iid]
    out = set()
    for t in (g.get("targets") or []):
        if isinstance(t, dict):
            out.add((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
        elif isinstance(t, (list, tuple)) and len(t) >= 2:
            out.add((t[0], t[1]))
    return out


def make_plan(iid, gold, enable):
    """跑一次 M4，取它的 plan 并固定下来。"""
    terms, text = P0.issue_terms(iid)
    mech = M.REGISTRY["M4"]()
    w = P1.P1World(iid, enable=enable)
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
        plan, idx = mech.plan(w, terms, text, files)
    finally:
        w.close()
    if not plan:
        return None
    # plan 里含函数 dict，序列化只保留身份键，供各臂重建
    start = plan.get("start")
    return {
        "start": (start["path"], start["qname"]) if start else None,
        "start_key": plan.get("start_key"),
        "relation": plan.get("relation"),
        "hypothesis": plan.get("hypothesis"),
    }


def run_arm(arm, iid, fixed_plan, gold, enable, repeats):
    """用固定 plan 跑指定臂。"""
    terms, text = P0.issue_terms(iid)
    outs = []
    for _ in range(repeats):
        cls = M.REGISTRY[arm]
        mech = cls()
        tr = TRACE.Trace(iid=iid)
        w = P1.P1World(iid, enable=enable, trace=tr)
        try:
            w.build(terms)
            if arm == "M4":
                pred = mech.run_world(w, terms, text, budget=10)
            else:
                pred = mech.run_world_fixed_plan(
                    w, terms, text, fixed_plan, budget=10)
            ev = E.evaluate_one(gold[iid], pred)
            led = w.ledger.summary()
        finally:
            w.close()
        outs.append({"pred": [(a, b) for a, b in pred], "ev": ev,
                     "ledger": led, "judgments": getattr(mech, "last_judgments", None),
                     "judge_ok": getattr(mech, "last_judge_ok", None)})
    return outs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--iids", default=None, help="逗号分隔的 iid，覆盖 --limit")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    enable = ("open_pool", "structure", "source")
    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    if args.iids:
        iids = [x.strip() for x in args.iids.split(",") if x.strip()]
    else:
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

    print(f"三臂消融：B=Body / S=Signature / A=M4 参考")
    print(f"题 {len(iids)}，每臂重复 {args.repeats} 次，固定第一次规划输出\n")

    rows = []
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        fp = make_plan(iid, gold, enable)
        if fp is None:
            print(f"  [{n}/{len(iids)}] {iid}  规划失败，跳过")
            continue
        rec = {"iid": iid, "m": gold[iid].get("m", 0),
               "n_gold": len(gold_set(iid, gold)), "plan_start": fp["start"]}
        for arm in ("B", "S", "A"):
            mid = {"B": "M4F", "S": "M4Fsig", "A": "M4"}[arm]
            runs = run_arm(mid, iid, fp, gold, enable, args.repeats)
            rec[arm] = {
                "recall": st.mean(r["ev"]["recall"] for r in runs
                                  if r["ev"]["recall"] is not None)
                if any(r["ev"]["recall"] is not None for r in runs) else None,
                "hits": sorted({h for r in runs for h in
                                (set(r["pred"]) & gold_set(iid, gold))}),
                "pred_first": runs[0]["pred"],
                "tokens": st.mean(r["ledger"]["total_tokens_est"] for r in runs),
                "gen_calls": st.mean(r["ledger"]["gen_calls"] for r in runs),
                "judgments": runs[0]["judgments"],
                "judge_ok": runs[0]["judge_ok"],
                "hit_stable": len({tuple(sorted(set(r["pred"]) &
                                                 gold_set(iid, gold)))
                                   for r in runs}) == 1,
            }
        rows.append(rec)
        print(f"  [{n}/{len(iids)}] {iid}  m={rec['m']}  "
              f"B命中{len(rec['B']['hits'])}  S命中{len(rec['S']['hits'])}  "
              f"A命中{len(rec['A']['hits'])}  ({time.time()-t0:.0f}s)",
              flush=True)

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-M4F-ablation")
    outdir.mkdir(parents=True, exist_ok=True)

    tot_g = sum(r["n_gold"] for r in rows)
    print(f"\n===== 主结果（{len(rows)} 题，gold 函数 {tot_g} 个）=====")
    print(f"{'臂':>3} {'gold命中':>9} {'召回':>8} {'tokens':>8} {'gen_calls':>10}")
    agg = {}
    for arm in ("B", "S", "A"):
        hits = sum(len(r[arm]["hits"]) for r in rows)
        rec = hits / max(1, tot_g)
        tk = st.mean(r[arm]["tokens"] for r in rows)
        gc = st.mean(r[arm]["gen_calls"] for r in rows)
        agg[arm] = {"hits": hits, "recall": rec, "tokens": tk, "gen_calls": gc}
        print(f"{arm:>3} {hits:>9} {rec:>7.2%} {tk:>8.0f} {gc:>10.1f}")

    print("\n===== C1 内容是否有独立贡献 =====")
    c1 = agg["B"]["hits"] > agg["S"]["hits"]
    print(f"  B 命中 {agg['B']['hits']}  vs  S 命中 {agg['S']['hits']}")
    print(f"  C1: {'PASS（函数体有独立贡献）' if c1 else 'FAIL（无独立贡献）'}")
    if not c1:
        print("  → 增益不来自源码内容，而来自「多一次模型思考」")

    print("\n===== C2 错误排除检查 =====")
    any_loss = False
    for r in rows:
        gs = gold_set(r["iid"], gold)
        hb, ha = set(r["B"]["hits"]), set(r["A"]["hits"])
        lost = ha - hb
        gained = hb - ha
        if lost:
            any_loss = True
            print(f"  {r['iid']}: B 丢失 {sorted(lost)}")
        if gained:
            print(f"  {r['iid']}: B 新增 {sorted(gained)}")
    if not any_loss:
        print("  无 gold 被错误排除（B 未丢失 A 的任何命中）")
    c2 = not any_loss

    print("\n===== C3 判断是否随内容变化 =====")
    vb, vs = Counter(), Counter()
    for r in rows:
        for j in (r["B"]["judgments"] or []):
            vb[j["verdict"]] += 1
        for j in (r["S"]["judgments"] or []):
            vs[j["verdict"]] += 1
    print(f"  B(Body) 判定 {dict(vb)}")
    print(f"  S(Sig)  判定 {dict(vs)}")
    d = abs(vb.get("counter", 0) - vs.get("counter", 0))
    c3 = d >= 3
    print(f"  counter 差 {d}（门槛 ≥3）  C3: {'PASS' if c3 else 'FAIL'}")

    print("\n===== C4 稳定性 =====")
    for arm in ("B", "S", "A"):
        stable = sum(1 for r in rows if r[arm]["hit_stable"])
        print(f"  {arm}: gold 命中集合在多跑中稳定 {stable}/{len(rows)} 题")

    print("\n===== 判定汇总 =====")
    verdict = {"C1": c1, "C2": c2, "C3": c3}
    for k, v in verdict.items():
        print(f"  {k}: {'PASS' if v else 'FAIL'}")

    slim = []
    for r in rows:
        d = {"iid": r["iid"], "m": r["m"], "n_gold": r["n_gold"],
             "plan_start": list(r["plan_start"]) if r["plan_start"] else None}
        for arm in ("B", "S", "A"):
            a = r[arm]
            d[arm] = {"recall": a["recall"],
                      "hits": [list(x) for x in a["hits"]],
                      "tokens": a["tokens"], "gen_calls": a["gen_calls"],
                      "hit_stable": a["hit_stable"],
                      "judgments": [{"path": j["func"]["path"],
                                     "qname": j["func"]["qname"],
                                     "verdict": j["verdict"],
                                     "evidence": j["evidence"]}
                                    for j in (a["judgments"] or [])],
                      "pred": [list(x) for x in a["pred_first"]]}
        slim.append(d)
    (outdir / "result.json").write_text(json.dumps({
        "n": len(rows), "repeats": args.repeats, "gold_key": E.GOLD_KEY,
        "aggregate": agg, "verdict": verdict,
        "judgment_B": dict(vb), "judgment_S": dict(vs),
        "per_task": slim,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物 {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
