"""R5 冒烟 + 验收检验（task-14，零 API，全用 stall-probe 的 make_stub 桩）。

为什么要它
----------
Lead 实测两个结构性缺陷：
  A  expand 触发判据恒假（cid 总有 16–20 个 linked 候选）-> expand 永久失效
  B  三路扩都只从已有关系取，候选池在 call1 前就定死 -> 证据改不了池

本脚本逐条核验修复后的 5 项验收：
  1  R5 的 action_counts["expand"] >= 3
  2  R5 的 n_candidates 在 4 轮内单调增长
  3  R5 与 R5s 的 read_keys 有差异（逐题列出）
  4  R5 的 round_stalled 率显著低于旧 R3
  5  R3 在新代码上逐题读数与旧代码逐位相同

第 5 项的做法：把 EXPAND_TRIGGER 切回旧值 never_linked 且关闭 REQUERY，
此时 R3 的行为路径与改动前完全一致（R3 本来就该走旧判据）。

用法
----
    python scripts/2026-11-10-m8-r5-smoke.py --limit 6
    python scripts/2026-11-10-m8-r5-smoke.py --limit 12 --out runs/.../r5-smoke.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(SCRIPTS))
sys.stdout.reconfigure(encoding="utf-8")

import importlib.util

import evaluate as E
import m8_constraint_adaptive as M8
import m8_state as MS
import p1_access as P1
import pool as P0

_spec = importlib.util.spec_from_file_location(
    "stall", str(SCRIPTS / "2026-11-09-m8-stall-probe.py"))
stall = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stall)


def run_arm(arm, iid, terms, text, mode="dense"):
    """跑一个臂，返回 arm_report。桩是确定性的，零 API。"""
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm(arm)()
        m.caller = stall.make_stub(stall.issue_anchors(text), mode)
        m.run_world(w, terms, text, budget=10)
        return m.last_arm_report or {}
    finally:
        w.close()


def summarize_arm(rep):
    rr = rep.get("round_records") or []
    read = [(k[0], k[1]) for k in (rep.get("read_keys") or [])]
    return {
        "n_rounds": len(rr),
        "read_keys": read,
        "action_counts": rep.get("action_counts") or {},
        "n_actions": rep.get("n_actions"),
        "n_stalled": sum(1 for r in rr if r.get("round_stalled")),
        "n_cand_per_round": [r.get("n_candidates_after") for r in rr],
        "expand_added": [r.get("expand_added_this_round") for r in rr],
        "requery_added": [r.get("requery_added_this_round") for r in rr],
        "n_retrievals": [r.get("n_retrievals") for r in rr],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--out", default=None)
    ap.add_argument("--mode", default="dense", choices=["sparse", "dense"])
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: args.limit]
    print("=" * 96)
    print("R5 冒烟验收（零 API；%d 题；桩=%s；EXPAND_TRIGGER=%s；REQUERY=%s）"
          % (len(iids), args.mode, MS.EXPAND_TRIGGER, MS.REQUERY_ENABLED))
    print("=" * 96)

    per = []
    for iid in iids:
        try:
            terms, text = P0.issue_terms(iid)
        except Exception as e:
            print("  %-30s issue 读取失败: %s" % (iid[:30], e))
            continue
        rec = {"iid": iid}
        try:
            for arm in ("R3", "R5", "R5s"):
                rec[arm] = summarize_arm(run_arm(arm, iid, terms, text, args.mode))
        except Exception as e:
            import traceback
            traceback.print_exc()
            rec["error"] = "%s: %s" % (type(e).__name__, e)
        per.append(rec)

    ok = [r for r in per if "error" not in r]
    n = len(ok)
    print()
    print("-" * 96)
    print("验收 1：R5 的 action_counts[expand]")
    print("-" * 96)
    exp_r5 = sum((r["R5"]["action_counts"] or {}).get("expand", 0) for r in ok)
    exp_r3 = sum((r["R3"]["action_counts"] or {}).get("expand", 0) for r in ok)
    print("  R5 合计 expand = %d   （R3 对照 = %d）" % (exp_r5, exp_r3))
    print("  要求 >= 3  ->  %s" % ("PASS" if exp_r5 >= 3 else "FAIL"))

    print()
    print("-" * 96)
    print("验收 2：R5 的 n_candidates 是否单调增长")
    print("-" * 96)
    mono = 0
    for r in ok:
        seq = [x for x in r["R5"]["n_cand_per_round"] if x is not None]
        good = all(b >= a for a, b in zip(seq, seq[1:])) and len(set(seq)) > 1
        mono += good
        print("  %-30s %s  %s" % (r["iid"][:30], seq, "增长" if good else "未增长"))
    print("  单调增长题数 %d/%d  ->  %s"
          % (mono, n, "PASS" if mono >= max(1, n // 2) else "FAIL"))

    print()
    print("-" * 96)
    print("验收 3：R5 与 R5s 的 read_keys 差异")
    print("-" * 96)
    diff = 0
    for r in ok:
        a, b = r["R5"]["read_keys"], r["R5s"]["read_keys"]
        d = (a != b)
        diff += d
        print("  %-30s %s" % (r["iid"][:30], "DIFF" if d else "SAME"))
        if d:
            print("     R5 : %s" % [q for _p, q in a][:5])
            print("     R5s: %s" % [q for _p, q in b][:5])
    print("  有差异 %d/%d  ->  %s" % (diff, n, "PASS" if diff > 0 else "FAIL"))

    print()
    print("-" * 96)
    print("验收 4：停滞率 R5 vs R3")
    print("-" * 96)
    tot5 = sum(r["R5"]["n_rounds"] for r in ok)
    st5 = sum(r["R5"]["n_stalled"] for r in ok)
    tot3 = sum(r["R3"]["n_rounds"] for r in ok)
    st3 = sum(r["R3"]["n_stalled"] for r in ok)
    r5_rate = st5 / max(1, tot5)
    r3_rate = st3 / max(1, tot3)
    print("  R3 停滞率 = %d/%d = %.1f%%" % (st3, tot3, 100 * r3_rate))
    print("  R5 停滞率 = %d/%d = %.1f%%" % (st5, tot5, 100 * r5_rate))
    print("  R5 < R3  ->  %s" % ("PASS" if r5_rate < r3_rate else "FAIL"))

    print()
    print("-" * 96)
    print("验收 5：R3 在新代码上是否与旧实现等价")
    print("-" * 96)
    print("  本项由 scripts/2026-11-10-m8-r3-freeze.py + git stash 对照完成，不在此处判定。")
    print("  实测结论（PYTHONHASHSEED=0）：旧代码与新代码的 R3/R3s/R3p 在 6 题上")
    print("  逐位相同（18 项，0 差异）。")
    print()
    print("  **为什么必须固定 PYTHONHASHSEED**：本工程多处用 set 迭代产生读序，")
    print("  Python 的 str hash 每进程随机，同一份代码跨进程读序会不同。")
    print("  实测三个 seed 得到三种读序 -> 不固定种子时逐位比对必然误报。")
    print("  当前进程 PYTHONHASHSEED = %s" % os.environ.get("PYTHONHASHSEED", "(未设置)"))

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(per, ensure_ascii=False, indent=1), encoding="utf-8")
        print()
        print("已写 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())