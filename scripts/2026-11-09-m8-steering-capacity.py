"""M8 转向容量探针：为什么多轮动作会停滞（零 API、零 gold、不写 runs/）。

背景
----
S1c 停滞率探针在 12 题上给出 stall_rate = 47.9%，G1/G2 未过，按预注册规则
不允许进真实运行。但「停滞」是一个需要解释的观察，不是结论。
本脚本回答停滞是 (a) 轮数不够 (b) 约束太少 (c) 状态根本没有改变读序的能力。

三个度量
--------
M1 转向容量   value 给出的最优未读候选 是否等于 BM25 序的下一个。
              这是「状态能否改变读序」的直接度量，与桩的判别力无关。
M2 关联覆盖   未读候选中有多大比例 linked 到某条约束。
              这是 M1 的结构上限：没有 linked 的候选，value 里只有 0.1*s0norm。
M3 停滞率     两种桩下的 round_stalled 占比（复现 S1c 的 G1）。

为什么必须区分这三者
--------------------
若 M2 很低，则对绝大多数未读候选 value = 0.1*s0norm，argmax 必然落在
BM25 名次最靠前的那个 —— 此时 M1 接近 0 是恒等后果，不是经验发现。
那么「加轮数」「放宽停滞门槛」都不会改变任何东西，因为状态本来就无法
改变读序。反过来说，若 M2 高而 M1 低，问题才在 value 的形状上。

用法
----
    python scripts/2026-11-09-m8-steering-capacity.py [--n 12] [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import pool as P0                      # noqa: E402
import p1_access as P1                 # noqa: E402
import m8_constraint_adaptive as M8    # noqa: E402

_probe = SourceFileLoader(
    "m8_stall_probe", str(ROOT / "scripts/2026-11-09-m8-stall-probe.py"),
).load_module()


def one_task(iid, mode):
    """单题：跑 R3，再算 M1/M2。gold 不参与。"""
    terms, text = P0.issue_terms(iid)
    anchors = _probe.issue_anchors(text)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm("R3")()
        m.caller = _probe.make_stub(anchors, mode)
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report
        st = m.last_state
        read = {tuple(k) for k in (rep.get("read_keys") or [])}

        all_keys = list(st.funcs)
        n_all = len(all_keys)
        n_linked_all = sum(1 for k in all_keys if st.funcs[k].linked)
        unread = [k for k in all_keys if k not in read]
        n_unread = len(unread)
        n_linked_unread = sum(1 for k in unread if st.funcs[k].linked)

        steer_diff = None
        best_value = best_bm25 = None
        if len(unread) >= 2:
            best_value = max(unread,
                             key=lambda k: (st.value(k, "claimed"),
                                            -st.funcs[k].s0_rank))
            best_bm25 = min(unread, key=lambda k: st.funcs[k].s0_rank)
            steer_diff = best_value != best_bm25

        rounds = rep["round_records"]
        n_stalled = sum(1 for r in rounds if r["round_stalled"])

        return {
            "iid": iid, "mode": mode,
            "n_candidates": rep.get("n_candidates"),
            "n_constraints": rep.get("n_constraints"),
            "n_rounds": len(rounds), "n_stalled": n_stalled,
            "n_all": n_all, "n_linked_all": n_linked_all,
            "n_unread": n_unread, "n_linked_unread": n_linked_unread,
            "steer_diff": steer_diff,
            "best_value": list(best_value) if best_value else None,
            "best_bm25": list(best_bm25) if best_bm25 else None,
            "unresolved": st.unresolved("claimed"),
        }
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    iids = sorted(P0.lite_ids())[: args.n]
    rows = []
    for mode in ("dense", "sparse"):
        for iid in iids:
            try:
                rows.append(one_task(iid, mode))
            except Exception as e:
                rows.append({"iid": iid, "mode": mode,
                             "error": "%s: %s" % (type(e).__name__, e)})

    ok = [r for r in rows if "error" not in r]
    print("=" * 78)
    print("M8 steering capacity probe (%d tasks x 2 stub modes; zero API; cand %s)"
          % (len(iids), M8.CAND_MODE))
    print("=" * 78)

    print("")
    print("[M1] steering capacity: tasks where value-argmax != BM25-argmax")
    for mode in ("dense", "sparse"):
        sub = [r for r in ok if r["mode"] == mode and r["steer_diff"] is not None]
        n_diff = sum(1 for r in sub if r["steer_diff"])
        print("  %-6s %2d/%2d = %.1f%%"
              % (mode, n_diff, len(sub), 100.0 * n_diff / max(1, len(sub))))

    print("")
    print("[M2] linked coverage of candidates")
    sub = [r for r in ok if r["mode"] == "dense"]
    ta = sum(r["n_all"] for r in sub)
    la = sum(r["n_linked_all"] for r in sub)
    tu = sum(r["n_unread"] for r in sub)
    lu = sum(r["n_linked_unread"] for r in sub)
    print("  all    %6d  linked %4d = %.2f%%" % (ta, la, 100.0 * la / max(1, ta)))
    print("  unread %6d  linked %4d = %.2f%%" % (tu, lu, 100.0 * lu / max(1, tu)))

    print("")
    print("[M3] stall rate (reproduces S1c G1)")
    for mode in ("dense", "sparse"):
        sub = [r for r in ok if r["mode"] == mode]
        tr = sum(r["n_rounds"] for r in sub)
        ts = sum(r["n_stalled"] for r in sub)
        print("  %-6s %d/%d = %.1f%%" % (mode, ts, tr, 100.0 * ts / max(1, tr)))

    print("")
    print("=" * 78)
    print("Reading: M2 bounds M1. For unread candidates without linked cids,")
    print("  value = 0.5*|unresolved & linked| + 0.1*s0norm = 0.1*s0norm,")
    print("  so argmax falls on the BM25-top candidate -- low M1 is a")
    print("  consequence of M2, not an independent empirical finding.")
    print("=" * 78)

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"n": len(iids), "cand_mode": M8.CAND_MODE,
                                 "rows": rows}, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print("")
        print("out %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())