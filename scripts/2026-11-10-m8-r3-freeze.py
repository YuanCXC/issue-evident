"""冻结 R3 探针输出：在当前代码上跑 R3，存成基线，供改动后逐位比对。

为什么需要它（验收第 5 项）：
  改动加在 m8_state / m8_constraint_adaptive 上，R3 与 R5 共用同一份代码。
  必须证明 R3 的行为**一个字节都没变**，否则历史 R3 读数（stall-probe 的 G1–G4）
  不能与 R5 并排比较。

做法：把 R3 在 6 题上的 read_keys / action_counts / round_records 关键字段写成 JSON。
用 git stash 切到改动前，再跑同一脚本，两个 JSON 必须逐字节相同。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# **必须在任何 import 之前固定 hash 种子。**
# 实测：本工程多处用 set 迭代产生读序（_usable / cov / unresolved 的差集），
# Python 的 str hash 每进程随机 -> 同一份代码、同一批题，跨进程读序不同。
# 三个 seed 得到三种读序（0: _separable / 1: separability_matrix / 12345: _cdot）。
# 不固定种子时，「改动前后逐位比对」必然误报差异。这是验收第 5 项的前提。
if os.environ.get("PYTHONHASHSEED") is None:
    os.environ["PYTHONHASHSEED"] = "0"
    os.execv(sys.executable, [sys.executable] + sys.argv)

sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8")

import importlib.util

import evaluate as E
import m8_constraint_adaptive as M8
import p1_access as P1
import pool as P0

_spec = importlib.util.spec_from_file_location(
    "stall", str(ROOT / "scripts" / "2026-11-09-m8-stall-probe.py"))
stall = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stall)


def freeze(arm, iid, terms, text, mode):
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm(arm)()
        m.caller = stall.make_stub(stall.issue_anchors(text), mode)
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
    finally:
        w.close()
    rr = rep.get("round_records") or []
    return {
        "read_keys": [list(k) for k in (rep.get("read_keys") or [])],
        "n_actions": rep.get("n_actions"),
        "action_counts": rep.get("action_counts"),
        "n_judgments": rep.get("n_judgments"),
        "h1": rep.get("h1"),
        "rounds": [
            {
                "round": r.get("round"),
                "read_keys": [list(k) for k in (r.get("read_keys") or [])],
                "n_actions": r.get("n_actions"),
                "actions": r.get("actions"),
                "round_stalled": r.get("round_stalled"),
                "stalled_reason": r.get("stalled_reason"),
                "n_judgments": r.get("n_judgments"),
                "unresolved_before": r.get("unresolved_before"),
                "unresolved_after": r.get("unresolved_after"),
            } for r in rr
        ],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--arms", default="R3,R3s,R3p")
    ap.add_argument("--mode", default="dense")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: args.limit]
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    dump = {}
    for iid in iids:
        try:
            terms, text = P0.issue_terms(iid)
        except Exception as e:
            dump[iid] = {"error": str(e)}
            continue
        dump[iid] = {}
        for arm in arms:
            try:
                dump[iid][arm] = freeze(arm, iid, terms, text, args.mode)
            except Exception as e:
                dump[iid][arm] = {"error": "%s: %s" % (type(e).__name__, e)}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dump, ensure_ascii=False, indent=1, sort_keys=True),
                    encoding="utf-8")
    print("已冻结 %d 题 x %d 臂 -> %s" % (len(dump), len(arms), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())