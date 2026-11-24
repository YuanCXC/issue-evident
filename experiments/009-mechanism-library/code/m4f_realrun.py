"""M4F 真实模型实验：小样本 + 重复运行，观察随机性与定位变化。

预注册（**运行前冻结**，用户 2026-11-09 要求）
============================================
研究问题：**同一批候选，在真正读取函数体之后，定位器的判断和最终定位是否
发生有价值的变化？**

臂（三臂，同题、同预算、同 gold 口径 S1）：
  A  M4   原版（不读函数体，1 次模型调用，确定性排序）
  B  M4F  读函数体 + 二次判断（2 次模型调用）
  C  M4R  重复 M4 对照（A/A 基线，用于量模型噪声，**不是新机制**）

指标：函数 Recall@10、NDCG@10、完整覆盖@10、文件 MRR、成本。
重复：每臂每题重复 `--repeats` 次，报告均值与逐题翻转情况。

**判据（先写死）**
  J1 变化存在性   B 与 A 的逐题输出至少 20% 不同（否则「读完没改变任何东西」）
  J2 定位不退化   B 的 Recall@10 不低于 A（允许在噪声内，用 C 的噪声幅度界定）
  J3 判断可用性   B 的 judgment 中 counter 占比 ≥ 10%，且 evidence 非空率 ≥ 80%
  J4 成本可控     B 的单题 token 不超过 A 的 3 倍

  J1 不过 → 「读了函数体但决策没变」，属检查链路未接通，先修链路。
  J2 不过 → 读函数体有害或无效，须查原因（不看剪枝）。
  J3 不过 → 判断不可用，P1 仍无原料。
  判据全部通过才谈「有了动态决策的反馈基础」。

**不作声明**：本节不宣称 M4F 优于 M4，不改 F2 忠实度，不做剪枝。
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
import m4_curaloc           # noqa: F401
import m4f_curaloc_body     # noqa: F401

ROOT = Path(__file__).resolve().parents[3]


def sampling(gold, n):
    """按 repo 分层抽样，与既有口径一致。"""
    by_repo = {}
    for iid in sorted(gold):
        by_repo.setdefault(iid.split("__")[0], []).append(iid)
    out, i = [], 0
    while len(out) < n:
        moved = False
        for repo in sorted(by_repo, key=lambda r: -len(by_repo[r])):
            if i < len(by_repo[repo]) and len(out) < n:
                out.append(by_repo[repo][i])
                moved = True
        if not moved:
            break
        i += 1
    return sorted(out)


def run_arm(mech_id, iid, terms, text, gold, repeats):
    cls = M.REGISTRY[mech_id]
    runs = []
    for _ in range(repeats):
        mech = cls()
        tr = TRACE.Trace(iid=iid)
        w = P1.P1World(iid, enable=("open_pool", "structure", "source"),
                       trace=tr)
        try:
            w.build(terms)
            pred = mech.run_world(w, terms, text, budget=10)
            ev = E.evaluate_one(gold[iid], pred)
            led = w.ledger.summary()
        finally:
            w.close()
        runs.append({
            "pred": pred, "ev": ev, "ledger": led,
            "records": tr.records,
            "judgments": getattr(mech, "last_judgments", None),
            "judge_ok": getattr(mech, "last_judge_ok", None),
        })
    return runs


def _m(vals):
    vals = [v for v in vals if v is not None]
    return st.mean(vals) if vals else None


def agg_runs(runs):
    """一题多跑 → 取均值 + 取一致率。**函数级指标可能为 None**（该题无函数级目标）。"""
    out = {
        "recall": _m(r["ev"]["recall"] for r in runs),
        "ndcg": _m(r["ev"]["ndcg"] for r in runs),
        "full": _m(r["ev"]["full"] for r in runs),
        "file_mrr": _m(r["ev"]["file_mrr"] for r in runs),
        "tokens": st.mean(r["ledger"]["total_tokens_est"] for r in runs),
        "gen_calls": st.mean(r["ledger"]["gen_calls"] for r in runs),
        "funcs_read": st.mean(r["ledger"]["funcs_read"] for r in runs),
        "lines_read": st.mean(r["ledger"]["lines_read"] for r in runs),
        "n_distinct": len({json.dumps([list(x) for x in r["pred"]])
                           for r in runs}),
        "pred_first": runs[0]["pred"],
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    iids = sampling(gold, args.limit)

    print(f"题 {len(iids)}，每臂重复 {args.repeats} 次，三臂 = "
          f"{len(iids)*args.repeats*3} 次机制运行\n")

    rows = []
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        terms, text = P0.issue_terms(iid)
        rec = {"iid": iid, "m": gold[iid].get("m", 0)}
        for arm in ("M4", "M4F", "M4"):
            runs = run_arm(arm, iid, terms, text, gold, args.repeats)
            key = arm if arm not in rec else "M4R"
            rec[key] = agg_runs(runs)
            rec[key + "_runs"] = runs
        rows.append(rec)

        def _p(x):
            return "n/a" if x is None else f"{x:.0%}"

        print(f"  [{n}/{len(iids)}] {iid}  "
              f"M4 {_p(rec['M4']['recall'])}  M4F {_p(rec['M4F']['recall'])}  "
              f"M4R {_p(rec['M4R']['recall'])}  ({time.time()-t0:.0f}s)",
              flush=True)

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        f"{time.strftime('%Y%m%dT%H%M')}-M4F-real")
    outdir.mkdir(parents=True, exist_ok=True)

    def mean_of(arm, key):
        vals = [r[arm][key] for r in rows if r[arm][key] is not None]
        return st.mean(vals) if vals else float("nan")

    def _f(x, spec):
        if x is None or (isinstance(x, float) and x != x):
            return "n/a"
        return format(x, spec)

    print("\n===== 主指标（各臂均值）=====")
    print(f"{'臂':>5} {'Recall@10':>10} {'NDCG@10':>9} {'覆盖@10':>9} "
          f"{'文件MRR':>9} {'tokens':>9} {'gen_calls':>10}")
    for arm in ("M4", "M4F", "M4R"):
        print(f"{arm:>5} {_f(mean_of(arm,'recall'),'.2%'):>10} "
              f"{_f(mean_of(arm,'ndcg'),'.4f'):>9} "
              f"{_f(mean_of(arm,'full'),'.2%'):>9} "
              f"{_f(mean_of(arm,'file_mrr'),'.4f'):>9} "
              f"{_f(mean_of(arm,'tokens'),'.0f'):>9} "
              f"{_f(mean_of(arm,'gen_calls'),'.1f'):>10}")

    # J1：输出变化存在性
    print("\n===== J1 变化存在性 =====")
    diff = sum(1 for r in rows
               if [list(x) for x in r["M4"]["pred_first"]]
               != [list(x) for x in r["M4F"]["pred_first"]])
    print(f"  M4F 与 M4 首跑输出不同的题: {diff}/{len(rows)} = {diff/len(rows):.0%}"
          f"（门槛 20%）")
    j1 = diff / len(rows) >= 0.20
    print(f"  J1: {'PASS' if j1 else 'FAIL'}")

    # 噪声幅度（C 臂）
    print("\n===== 噪声幅度（M4R 对照）=====")
    noise = sum(1 for r in rows if r["M4"]["n_distinct"] > 1)
    noise2 = sum(1 for r in rows
                 if [list(x) for x in r["M4"]["pred_first"]]
                 != [list(x) for x in r["M4R"]["pred_first"]])
    print(f"  M4 自身多跑出现不同输出的题: {noise}/{len(rows)}")
    print(f"  M4 首跑 vs M4R 首跑不同: {noise2}/{len(rows)}")
    print(f"  → 这是「两次运行天然会不同」的基线，J1 的 {diff} 需与它比较")

    # J2：定位不退化
    print("\n===== J2 定位不退化 =====")
    dr = mean_of("M4F", "recall") - mean_of("M4", "recall")
    dn = mean_of("M4F", "ndcg") - mean_of("M4", "ndcg")
    print(f"  Recall@10 差 {dr:+.2%}   NDCG@10 差 {dn:+.4f}")
    j2 = dr >= -0.02
    print(f"  J2: {'PASS' if j2 else 'FAIL'}（允许 -2pp 内，需与噪声幅度对比）")

    # J3：判断可用性
    print("\n===== J3 判断可用性 =====")
    verds = Counter()
    n_ev = n_ev_nonempty = 0
    for r in rows:
        for run in r["M4F_runs"]:
            for j in (run["judgments"] or []):
                verds[j["verdict"]] += 1
                if j["verdict"] == "counter":
                    n_ev += 1
                    if j.get("evidence"):
                        n_ev_nonempty += 1
    tot = sum(verds.values())
    print(f"  判定分布: {dict(verds)}  共 {tot} 条")
    if tot:
        cr = verds.get("counter", 0) / tot
        ev = n_ev_nonempty / max(1, n_ev)
        print(f"  counter 占比 {cr:.1%}（门槛 10%）  "
              f"counter 带 evidence {ev:.0%}（门槛 80%）")
        j3 = cr >= 0.10 and ev >= 0.80
    else:
        print("  无任何判定")
        j3 = False
    print(f"  J3: {'PASS' if j3 else 'FAIL'}")

    # J4：成本
    print("\n===== J4 成本 =====")
    ratio = mean_of("M4F", "tokens") / max(1, mean_of("M4", "tokens"))
    print(f"  token 比 M4F/M4 = {ratio:.2f}（门槛 ≤3）")
    j4 = ratio <= 3.0
    print(f"  J4: {'PASS' if j4 else 'FAIL'}")

    print("\n===== 总判定 =====")
    verdict = {"J1": j1, "J2": j2, "J3": j3, "J4": j4}
    for k, v in verdict.items():
        print(f"  {k}: {'PASS' if v else 'FAIL'}")

    # 落盘
    slim = []
    for r in rows:
        d = {"iid": r["iid"], "m": r["m"]}
        for arm in ("M4", "M4F", "M4R"):
            a = r[arm]
            d[arm] = {k: a[k] for k in ("recall", "ndcg", "full", "file_mrr",
                                        "tokens", "gen_calls", "funcs_read",
                                        "lines_read", "n_distinct")}
            d[arm]["pred"] = [list(x) for x in a["pred_first"]]
        slim.append(d)
    (outdir / "result.json").write_text(json.dumps({
        "n": len(iids), "repeats": args.repeats,
        "gold_key": E.GOLD_KEY,
        "aggregate": {arm: {k: mean_of(arm, k) for k in
                            ("recall", "ndcg", "full", "file_mrr", "tokens",
                             "gen_calls", "funcs_read", "lines_read")}
                      for arm in ("M4", "M4F", "M4R")},
        "verdict": verdict,
        "j1_diff": diff, "noise_within_m4": noise,
        "noise_m4_vs_m4r": noise2,
        "judgment_dist": dict(verds),
        "per_task": slim,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # 轨迹单独落盘
    traces = []
    for r in rows:
        for run in r["M4F_runs"]:
            traces.append((r["iid"], run["records"]))
    with (outdir / "trace-M4F.jsonl.gz").open("wb") as raw:
        import gzip as _gz
        with _gz.GzipFile(fileobj=raw, mode="wb") as f:
            for iid, recs in traces:
                f.write((json.dumps({"iid": iid, "records": recs},
                                    ensure_ascii=False) + "\n").encode("utf-8"))

    print(f"\n产物 {outdir}")
    print(f"总判定: {'全部通过' if all(verdict.values()) else '有未通过项'}")
    return 0 if all(verdict.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
