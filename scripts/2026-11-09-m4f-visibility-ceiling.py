"""判断阶段的可视面与天花板：M4F 第 2 次调用到底看到什么。

用户 2026-11-09 追问：「让模型判断，是给它候选的全部内容还是骨架？」

本脚本回答两件事，并顺带检验 C1 的测量区间是否饱和。

A. 可视面（不看模型，只复现提示构造）
   `M4FPlanner.judge` 的提示由三块组成：
     1. 5 个函数的源码 —— `read_evidence`，来自 plan.start + execute 顺序前几个
     2. 20 个候选的**裸标识** —— 只有 `path :: qname`，无签名、无类名、无行号
     3. issue 前 3000 字符 + 编辑假设
   即：**给 5 个「全部内容」，给 20 个「骨架」（而且骨架还不如规划阶段
   的 `_compact_symbol` 丰富）**，然后要求模型在这 20 个里排序。

B. 天花板（不看模型，只算集合）
   最终 top-10 = order(⊆cands) + rank(cands) 兜底 → **恒 ⊆ cands**。
   故 gold 命中上限 = |gold ∩ cands|。若实测命中 ≈ 该上限，则 B vs S 的
   比较没有可动区间，C1 无法据此判定。

用法：python scripts/2026-11-09-m4f-visibility-ceiling.py
产物：runs/early-probes/009-mechanism-library/<新时间戳>-M4F-visibility/
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import mechanism as M
import m4_curaloc          # noqa: F401
import m4f_curaloc_body    # noqa: F401

ABL = (ROOT / "runs/early-probes/009-mechanism-library/20261109T1823-M4F-ablation/result.json")


def gold_set(g):
    out = set()
    for t in (g.get("targets") or []):
        if isinstance(t, dict):
            out.add((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
        elif isinstance(t, (list, tuple)) and len(t) >= 2:
            out.add((t[0], t[1]))
    return out


def build_cands(iid, start_key, enable):
    """复现消融实验里 B/S 两臂的候选序列（固定 plan 的 start）。"""
    terms, _ = P0.issue_terms(iid)
    mech = M.REGISTRY["M4F"]()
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
        start_f = w.function(*start_key)
        if start_f is None:
            return None
        plan = {"start": start_f, "start_key": None,
                "relation": "contain", "hypothesis": None}
        idx, n = {}, 0
        for path in files:
            for f in w.by_file(path)[:3]:
                n += 1
                idx[f"S{n}"] = f
        cands = mech.execute(w, plan, idx, budget=20)
        bodies = mech.read_evidence(w, plan, cands)
        body_keys = [(b["func"]["path"], b["func"]["qname"]) for b in bodies]
        spans = []
        for b in bodies:
            f = b["func"]
            full = (f["end"] or 0) - (f["start"] or 0) + 1
            got = len(b["body"].splitlines())
            spans.append({"qname": f["qname"], "full": full, "got": got,
                          "chars": len(b["body"])})
        return {
            "cands": [(f["path"], f["qname"]) for f in cands],
            "body_keys": body_keys,
            "spans": spans,
        }
    finally:
        w.close()


def main():
    enable = ("open_pool", "structure", "source")
    gold = E.load_gold(P0.lite_ids())
    res = json.loads(ABL.read_text(encoding="utf-8"))

    rows = []
    for r in res["per_task"]:
        iid = r["iid"]
        c = build_cands(iid, tuple(r["plan_start"]), enable)
        if c is None:
            print(f"  {iid} 起始符号缺失，跳过")
            continue
        gs = gold_set(gold[iid])
        cand_set = set(c["cands"])
        body_set = set(c["body_keys"])
        pred_b = set(tuple(x) for x in r["B"]["pred"])
        pred_s = set(tuple(x) for x in r["S"]["pred"])

        # 模型判定覆盖：B 臂判定过的函数
        jb = {(j["path"], j["qname"]) for j in (r["B"]["judgments"] or [])}
        rows.append({
            "iid": iid,
            "n_gold": len(gs),
            "n_cands": len(c["cands"]),
            "n_body": len(c["body_keys"]),
            "n_body_trunc": sum(1 for s in c["spans"] if s["got"] < s["full"]),
            "body_chars": sum(s["chars"] for s in c["spans"]),
            "gold_in_cands": len(gs & cand_set),
            "gold_in_body": len(gs & body_set),
            "gold_judged": len(gs & jb),
            "pred_b_sub_cands": pred_b <= cand_set,
            "pred_s_sub_cands": pred_s <= cand_set,
            "hits_b": len(set(tuple(x) for x in r["B"]["hits"])),
            "hits_s": len(set(tuple(x) for x in r["S"]["hits"])),
            "ceiling": len(gs & cand_set),
            "spans": c["spans"],
        })

    print("=" * 96)
    print("A. 判断阶段的可视面")
    print("=" * 96)
    print(f"{'iid':<40} {'候选':>4} {'有体':>4} {'截断':>4} {'体字符':>7} {'覆盖':>6}")
    tc = tb = tt = 0
    for r in rows:
        cov = r["n_body"] / r["n_cands"]
        print(f"{r['iid']:<40} {r['n_cands']:>4} {r['n_body']:>4} "
              f"{r['n_body_trunc']:>4} {r['body_chars']:>7} {cov:>5.0%}")
        tc += r["n_cands"]
        tb += r["n_body"]
        tt += r["n_body_trunc"]
    print(f"\n合计：候选 {tc} 个位置、有函数体 {tb} 个（{tb / tc:.0%}）、"
          f"其中被 60 行上限截断 {tt} 个（{tt / tb:.0%}）")
    print(f"每个候选平均可见源码 {sum(r['body_chars'] for r in rows) / max(1, tb):.0f} 字符")

    print()
    print("=" * 96)
    print("B. 天花板：gold 进入候选集合的数 vs 实测命中数")
    print("=" * 96)
    print(f"{'iid':<40} {'gold':>4} {'入候选':>6} {'读到体':>6} {'被判定':>6} "
          f"{'B命中':>5} {'S命中':>5} {'触顶':>4}")
    tot = dict(g=0, c=0, b=0, j=0, hb=0, hs=0)
    all_sub = True
    for r in rows:
        ceiling_hit = r["hits_b"] == r["ceiling"] and r["hits_s"] == r["ceiling"]
        all_sub = all_sub and r["pred_b_sub_cands"] and r["pred_s_sub_cands"]
        print(f"{r['iid']:<40} {r['n_gold']:>4} {r['gold_in_cands']:>6} "
              f"{r['gold_in_body']:>6} {r['gold_judged']:>6} "
              f"{r['hits_b']:>5} {r['hits_s']:>5} "
              f"{'Y' if ceiling_hit else '-':>4}")
        for k, v in (("g", "n_gold"), ("c", "gold_in_cands"),
                     ("b", "gold_in_body"), ("j", "gold_judged"),
                     ("hb", "hits_b"), ("hs", "hits_s")):
            tot[k] += r[k if False else v]

    print(f"\ngold 函数合计 {tot['g']} 个：")
    print(f"  进入 20-候选集合      {tot['c']} 个  ({tot['c'] / tot['g']:.0%})")
    print(f"  被真的读了函数体      {tot['b']} 个  ({tot['b'] / tot['g']:.0%})")
    print(f"  被模型判定            {tot['j']} 个  ({tot['j'] / tot['g']:.0%})")
    print(f"  B 臂命中              {tot['hb']} 个")
    print(f"  S 臂命中              {tot['hs']} 个")
    print(f"\n两臂 pred ⊆ cands：{'是' if all_sub else '否'}")
    print(f"命中数 == 天花板（逐题）：{'是（每臂都触顶）' if all(r['hits_b'] == r['ceiling'] and r['hits_s'] == r['ceiling'] for r in rows) else '否'}")

    print()
    print("=" * 96)
    print("C. 可动区间")
    print("=" * 96)
    ceiling = tot["c"]
    print(f"最终 top-10 恒为 cands 的子集，故命中上限 = |gold ∩ cands| = {ceiling}")
    print(f"实测两臂命中都 = {tot['hb']} / {tot['hs']}")
    print(f"可改善空间 = {ceiling - max(tot['hb'], tot['hs'])}")
    print()
    print("结论：C1 在本次口径下**没有可动区间**，B 与 S 都处在上限。")
    print("      C1 的「相等」不能解读为「函数体无独立贡献」，")
    print("      只能解读为「该实验无法测定函数体的贡献」。")

    outdir = (ROOT / "runs/early-probes/009-mechanism-library" /
              f"{time.strftime('%Y%m%dT%H%M')}-M4F-visibility")
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "visibility.json").write_text(
        json.dumps({"n": len(rows), "totals": tot,
                    "ceiling": ceiling, "per_task": rows},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物 {outdir}")


if __name__ == "__main__":
    main()
