"""S1d 关联扩展诊断探针：三路关联的覆盖与转向容量（零 API、零 gold 参与决策）。

**这是诊断脚本，不是 task-8 的正式读数。** 正式读数在
scripts/2026-11-09-m8-gold-capture.py（同等读预算下捕获多少 gold）。

为什么单独成一个文件
--------------------
最初我把这些诊断写进了 scripts/2026-11-09-m8-steering-capacity.py，
但那文件是 Lead 已提交的，我整体覆盖了它——那是错的（覆盖别人已提交的文件且
未说明）。已用 git checkout 恢复原文件，本脚本另立，不再动那个文件。

本脚本回答的问题（全部是诊断，M1 已由 Lead 撤回去留门槛资格）:
  M2 关联覆盖   未读候选里有多大比例 linked 到某条 cid
  M1 转向容量   value 的 argmax 是否偏离 BM25 序头名（**只测偏离、不测方向**）
  分路归因      name_only / struct_only / lex_only / three_way 各自的读数
  W4 恒等检验   词面路的候选序与 BM25 序的 Spearman
  W6           结构路扩出的候选里含 gold 的比例（只报数、不作判据）

M1 的缺陷（Lead 已测实并撤回，此处保留记录）:
  同一批题、同样 16 次读，R3(three_way) 的 M1 = 91.7%，但离线统计读到的集合里
  含 gold 的比例并不高于 BM25 序前 16（40 题：16/43 vs 17/43）。
  故 M1 抓到的是「有偏离、无方向」。任何以 M1 为去留判据的结论都不成立。

用法
----
    python scripts/2026-11-09-m8-link-coverage-probe.py --n 12
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import pool as P0
import p1_access as P1
import evaluate as E
import m8_constraint_adaptive as M8
import m8_state as S

GOLD = {}   # 仅用于 W6 离线统计（只报数、不作判据），不参与任何决策


def issue_anchors(text, k=3):
    """从 issue 抽锚点。只用 issue 原文，不碰 gold。"""
    toks = [w.strip(".,;:`'\"()[]") for w in text.split()]
    out, seen = [], set()
    for w in toks:
        if len(w) > 6 and (("_" in w) or w[:1].islower()) and w not in seen:
            seen.add(w)
            out.append(w)
        if len(out) >= k:
            break
    return out or ["main"]


def make_stub(anchors, n_cons=3):
    """确定性桩。固定约束数（M1/M2 都对约束数敏感，必须固定）。

    判断一律给 unknown：让状态里只有**关联**没有 evidence，
    这样测的是关联扩展本身，不被判断内容干扰。
    """
    def stub(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            cons = []
            for i in range(n_cons):
                a = anchors[i % len(anchors)]
                cons.append({"cid": "C%d" % (i + 1),
                             "trigger": "when " + a + " is used",
                             "actual": "the " + a + " path",
                             "expected": a + " should behave correctly",
                             "anchors": [a],
                             "source_span": a})
            return ({"constraints": cons, "start_symbol": "S1",
                     "relation": "contain", "edit_hypothesis": "h"}, {})
        return ({"judgments": []}, {})
    return stub


def spearman(a, b):
    """两序列 Spearman（W4 恒等检验）。"""
    pos_b = {x: i for i, x in enumerate(b)}
    pairs = [(i, pos_b[x]) for i, x in enumerate(a) if x in pos_b]
    m = len(pairs)
    if m < 5:
        return None
    ra = {i: r for r, (i, _) in enumerate(sorted(pairs))}
    rb = {j: r for r, (_, j) in enumerate(sorted(pairs, key=lambda t: t[1]))}
    d2 = sum((ra[i] - rb[j]) ** 2 for i, j in pairs)
    return 1 - (6 * d2) / (m * (m * m - 1))


def probe_one(iid, link_mode, n_cons):
    terms, text = P0.issue_terms(iid)
    anchors = issue_anchors(text)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm("A4")()
        m.caller = make_stub(anchors, n_cons)
        old = M8.LINK_MODE
        M8.LINK_MODE = link_mode
        try:
            m.run_world(w, terms, text, budget=10)
        finally:
            M8.LINK_MODE = old
        st = m.last_state
        rep = m.last_arm_report
        read = set(tuple(k) for k in (rep.get("read_keys") or []))
        unres = set(st.unresolved("claimed"))
        unread = [k for k in st.funcs if k not in read]

        n_any = n_unres = n_strong = n_weak = 0
        route_hits = {S.LINK_SRC_NAME: 0, S.LINK_SRC_STRUCT: 0,
                      S.LINK_SRC_LEX: 0}
        for k in unread:
            fs = st.funcs[k]
            if fs.linked:
                n_any += 1
            if fs.linked & unres:
                n_unres += 1
            if fs.linked_strong:
                n_strong += 1
            if fs.linked_weak:
                n_weak += 1
            for cid, srcs in fs.link_src.items():
                for s in srcs:
                    route_hits[s] = route_hits.get(s, 0) + 1

        m1 = None
        bm_order = sorted(unread, key=lambda k: st.funcs[k].s0_rank)
        if unread:
            vbest = max(unread, key=lambda k: (st.value(k, "claimed"),
                                               -st.funcs[k].s0_rank))
            m1 = (vbest != bm_order[0])

        # W4：词面路候选序（有 lex 弱关联的排前，其余按 s0）vs BM25 序
        lex_hit = [k for k in unread
                   if S.LINK_SRC_LEX in st.funcs[k].link_src.get(
                       next((c for c, sl in st.funcs[k].link_src.items()
                             if S.LINK_SRC_LEX in sl), ""), [])]
        lex_hit.sort(key=lambda k: st.funcs[k].s0_rank)
        rest = [k for k in bm_order if k not in set(lex_hit)]
        w4 = spearman(lex_hit + rest, bm_order)

        # W6：结构路 / 词面路扩展候选里含 gold 的比例（只报数）
        gold = GOLD.get(iid) or set()
        w6 = {}
        for route in (S.LINK_SRC_STRUCT, S.LINK_SRC_LEX):
            hit = [k for k in unread
                   if any(route in sl for sl in st.funcs[k].link_src.values())]
            w6[route] = {"n": len(hit),
                         "n_gold": sum(1 for k in hit if k in gold)}

        return {
            "iid": iid,
            "link_mode": link_mode,
            "n_unread": len(unread),
            "n_linked_any": n_any,
            "n_linked_unresolved": n_unres,
            "n_strong": n_strong,
            "n_weak": n_weak,
            "route_hits": route_hits,
            "m1_diverged": m1,
            "w4_spearman": w4,
            "w6": w6,
            "n_unresolved": len(unres),
            "cand_mode": rep.get("cand_mode"),
        }
    finally:
        w.close()


def summarize(per):
    ok = [r for r in per if "error" not in r]
    n = len(ok)
    if not n:
        return {"n": 0}
    tu = sum(r["n_unread"] for r in ok)
    m1 = [r for r in ok if r["m1_diverged"] is not None]
    rhos = [r["w4_spearman"] for r in ok if r["w4_spearman"] is not None]
    return {
        "n": n,
        "M2_linked_any_rate": sum(r["n_linked_any"] for r in ok) / tu if tu else None,
        "M2_linked_unresolved_rate": (sum(r["n_linked_unresolved"] for r in ok) / tu
                                      if tu else None),
        "M1_diverged_tasks": sum(1 for r in m1 if r["m1_diverged"]),
        "M1_rate": (sum(1 for r in m1 if r["m1_diverged"]) / len(m1) if m1 else None),
        "W4_spearman_mean": (sum(rhos) / len(rhos)) if rhos else None,
        "W4_n_ge_095": sum(1 for x in rhos if x >= 0.95),
        "W4_n": len(rhos),
        "tasks_with_zero_unres_linked": sum(
            1 for r in ok if r["n_linked_unresolved"] == 0),
        "route_totals": {
            k: sum(r["route_hits"].get(k, 0) for r in ok)
            for k in ("name", "struct", "lex")},
        "W6_struct": {
            "n": sum(r["w6"]["struct"]["n"] for r in ok),
            "n_gold": sum(r["w6"]["struct"]["n_gold"] for r in ok)},
        "W6_lex": {
            "n": sum(r["w6"]["lex"]["n"] for r in ok),
            "n_gold": sum(r["w6"]["lex"]["n_gold"] for r in ok)},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--n-cons", type=int, default=3,
                    help="固定约束数（M1/M2 对约束数敏感，正式读数必须固定）")
    ap.add_argument("--link-mode", default="both",
                    choices=list(S.LINK_MODES) + ["both"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    modes = (list(S.LINK_MODES) if args.link_mode == "both"
             else [args.link_mode])
    gd = E.load_gold(P0.lite_ids())
    iids = sorted(gd)[: args.n]
    for iid in iids:
        GOLD[iid] = {(t[0], t[1]) for t in (gd.get(iid) or {}).get("targets") or []
                     if isinstance(t, (list, tuple)) and len(t) >= 2}

    print("=" * 78)
    print("S1d 关联覆盖诊断（零 API；候选 %s；%d 题；固定 %d 条约束）"
          % (M8.CAND_MODE, len(iids), args.n_cons))
    print("预注册：W_LINK_STRONG=%.2f  W_LINK_WEAK=%.2f  N_STRUCT=%d  LEX_MIN_SHARED=%d"
          % (S.W_LINK_STRONG, S.W_LINK_WEAK, S.N_STRUCT, S.LEX_MIN_SHARED))
    print("=" * 78)

    out = {"n_tasks": len(iids), "n_cons": args.n_cons,
           "cand_mode": M8.CAND_MODE, "modes": {}}
    for mode in modes:
        per = []
        for iid in iids:
            try:
                per.append(probe_one(iid, mode, args.n_cons))
            except Exception as e:
                per.append({"iid": iid,
                            "error": "%s: %s" % (type(e).__name__, e)})
        sm = summarize(per)
        out["modes"][mode] = {"summary": sm, "per_task": per}
        rt = sm.get("route_totals") or {}
        print("\n===== link_mode=%s =====" % mode)
        print("  M2 未读 linked 任一 cid      : %.2f%%" %
              (100 * (sm.get("M2_linked_any_rate") or 0)))
        print("  M2 未读 linked 到 unresolved : %.2f%%" %
              (100 * (sm.get("M2_linked_unresolved_rate") or 0)))
        print("  M1(DEPRECATED, 只测偏离)     : %d/%d = %.1f%%" %
              (sm.get("M1_diverged_tasks", 0), sm.get("n", 0),
               100 * (sm.get("M1_rate") or 0)))
        print("  W4 词面路 Spearman 均值 %s，>=0.95 的题 %d/%d" % (
              ("%.4f" % sm["W4_spearman_mean"]) if sm.get("W4_spearman_mean") is not None else "n/a",
              sm.get("W4_n_ge_095", 0), sm.get("W4_n", 0)))
        print("  各路命中: name=%d struct=%d lex=%d" %
              (rt.get("name", 0), rt.get("struct", 0), rt.get("lex", 0)))
        w6s, w6l = sm.get("W6_struct") or {}, sm.get("W6_lex") or {}
        print("  W6 扩展候选含 gold（只报数）: struct %d/%d  lex %d/%d" % (
              w6s.get("n_gold", 0), w6s.get("n", 0),
              w6l.get("n_gold", 0), w6l.get("n", 0)))

    print("\n" + "=" * 78)
    print("提示：M1 已被 Lead 撤回去留门槛资格（只测偏离、不测方向）。")
    print("      正式读数请用 scripts/2026-11-09-m8-gold-capture.py。")
    print("=" * 78)

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print("产物 %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())