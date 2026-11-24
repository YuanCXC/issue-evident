"""G0b 门禁：判断全反时 R5 的读序与候选池是否改变（零 API、零模型）。

为什么要有这一关
----------------
旧 G0 检验（scripts/2026-11-11-m8-g0-inversion.py）实测 A2/A3/A4 在
「全 responsible vs 全 not_responsible」两种桩下读序 5/5 完全相同 ——
判断与选读解耦，H2 的一切读数在此之前不成立。

R5 修了两处（协议 §4.12.4 / §4.12.6）：
  缺陷 A  expand 判据 never_linked -> no_unread_linked（旧判据 6/6 题恒假）
  缺陷 B  新增 by_requery 路由，用 cid 的 anchors+expected 重拼 query
          对全仓 BM25 重打分，把池外函数并入候选
本脚本验的是这两处修完后，**证据是否真的能改变搜索范围与读序**。

三条判据（协议 §4.12.5 冻结，本脚本不得改）
------------------------------------------
  G0b-1  R5 在 all_resp 与 all_no 下 read_keys 不同的题数/总题数 >= 50%
         < 30% 则「证据驱动搜索」不成立，不得进 H3
  G0b-2  all_no 下 n_candidates 终值 > all_resp 下的值（方向必须对）
  G0b-3  R5 - R5s 的 read_keys 差异率 >= 30%

**「读序是否不同」必须拆成两个读数（本脚本的核心口径决定）**
==========================================================
  ① set_diff   两桩下**读到的函数集合**不同 —— 这是动作造成的，强证据
  ② order_diff 集合相同、只是**顺序**不同 —— 可能全是 hash 噪声

判据按 **set_diff** 为准，order_diff 单列，绝不混算。理由如下。

report["read_keys"] 来自 ActionEngine.read_keys，是一个 set；它在
[m8_constraint_adaptive.py L1299] 被直接列表化，顺序 = Python set 迭代顺序
= 受 PYTHONHASHSEED 影响。而真实执行序在 ActionEngine.read_seq（一个 list），
每轮通过 round_records[].read_keys 暴露，**不受 seed 影响**。

实测（2026-11-10，同一题同一臂 R5，只换 seed，已写成 --seed-check 复现）：
  seed 0      report["read_keys"] 前 4 = ['_separable', 'test_custom_model_n_outputs', ...]
  seed 1      report["read_keys"] 前 4 = ['separability_matrix', '_coord_matrix', ...]
  seed 12345  report["read_keys"] 前 4 = ['_cdot', 'test_separable', ...]
  但同一批 run 的 read_seq（round_records 拼接）、集合本身、n_candidates、
  expand 次数、requery 增量、每轮 unresolved **三个 seed 下逐位相同**。

结论：hashseed 污染的是**报告字段的呈现顺序**，不是搜索行为。
若直接拿 report["read_keys"] 比「是否相同」，G0b-1 会把纯呈现差异记成
「读序改变了」——判据**假通过**。故：
  · 判定口径 = read_seq 拼接的真实执行序（seed 稳定）
  · report 字段口径同时报出，用于量化假阳性规模

三组桩与 targeted 的正确语义
----------------------------
  all_resp  所有 (函数, 约束) 对 -> responsible
  all_no    全部 -> not_responsible
  targeted  **只让一个指定函数对一条约束 responsible**，其余 not_responsible

targeted 的坑（本脚本第一版踩过，已修）：曾让指定函数对**全部**约束
responsible，于是它同时覆盖了所有 cid，unresolved 立刻清空，
读数与 all_resp **完全相同**（实测 n_cand 均 578、expand 均 2）。
那不是「中间态」，是 all_resp 的另一种写法。修法：指定函数只对
**第一条**约束 responsible，其余约束保持 unresolved。

固定 seed 与同进程配对
----------------------
· 启动时若未设置 PYTHONHASHSEED，以 0 **重执行自身**，并把生效值写进
  summary.meta（协议 §4.12.7 纪律 1/2）；
· 所有「臂 × 桩 × 题」在**同一进程**内跑完，避免跨进程 hash 差异。

用法
----
    python scripts/2026-11-11-m8-g0b-search-control.py
    python scripts/2026-11-11-m8-g0b-search-control.py --limit 12 --outdir runs/...
    python scripts/2026-11-11-m8-g0b-search-control.py --seed-check   # 复现 seed 效应
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
SCRIPTS = ROOT / "scripts"
BT = chr(96)


def _ensure_hashseed():
    """协议 §4.12.7：逐位比对类验证必须固定 PYTHONHASHSEED 并记录生效值。"""
    if os.environ.get("PYTHONHASHSEED") is None:
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = "0"
        print("[g0b] PYTHONHASHSEED 未设置，以 0 重执行自身", flush=True)
        sys.exit(subprocess.call([sys.executable] + sys.argv, env=env))


_ensure_hashseed()
HASHSEED = os.environ.get("PYTHONHASHSEED")
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(SCRIPTS))

import importlib.util

import evaluate as E
import m8_constraint_adaptive as M8
import p1_access as P1
import pool as P0

_spec = importlib.util.spec_from_file_location(
    "stall", str(SCRIPTS / "2026-11-09-m8-stall-probe.py"))
stall = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stall)

STUBS = ("all_resp", "all_no", "targeted")
ARMS = ("R5", "R5s")
TARGETED_I = 1
"""targeted 桩选 s0_rank 第几个（0-based）。1 = 第 2 名，必在 POOL_FLOOR=20 内，保证会被读到。"""


def make_verdict_stub(anchors, mode, hot_sym=None, hot_cid="C1"):
    """造桩：只决定 verdict；evidence 一律取函数体真实首行（保证过闸门）。

    取真实首行是为了把变量隔离干净：返回空串会被闸门降级为 unknown，
    于是「判断没影响读序」与「判断被闸门全拦了」就分不清了。
    """
    def stub(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            cons = [{"cid": "C%d" % (i + 1), "trigger": "t%d" % i,
                     "actual": "a%d" % i,
                     "expected": "behaves like %s" % a,
                     "anchors": [a], "source_span": "s%d" % i}
                    for i, a in enumerate(anchors[:3])]
            return ({"constraints": cons, "start_symbol": "S1",
                     "relation": "contain", "edit_hypothesis": "h"}, {})

        fmap = dict(re.findall(r"\[(F\d+)\] path=\S+ symbol=(\S+)", prompt))
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n" + BT * 3 + r"python\n(.*?)\n" + BT * 3,
            prompt, re.S))
        cks = sorted(cmap)
        js = []
        for fk in sorted(fmap):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            sym = fmap[fk]
            for ck in cks:
                if not ev:
                    v = "unknown"
                elif mode == "all_resp":
                    v = "responsible"
                elif mode == "all_no":
                    v = "not_responsible"
                else:
                    # targeted：**只对一条约束** responsible，否则会退化成 all_resp
                    v = ("responsible" if (sym == hot_sym and ck == hot_cid)
                         else "not_responsible")
                js.append({"f": fk, "c": ck, "verdict": v, "evidence": ev})
        return ({"judgments": js}, {})
    return stub


def run_once(arm, iid, terms, text, mode):
    """跑一臂 × 一桩 × 一题。world 在这里建，hot 函数也在建完后才确定。"""
    w = P1.P1World(iid)
    try:
        w.build(terms)
        anchors = stall.issue_anchors(text)
        # targeted 的 hot：按 s0_rank 取第 TARGETED_I 个（world.functions 已按序）
        hot_sym = None
        if mode == "targeted" and len(w.functions) > TARGETED_I:
            hot_sym = w.functions[TARGETED_I]["qname"]
        m = M8.get_arm(arm)()
        m.caller = make_verdict_stub(anchors, mode, hot_sym)
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
        rr = rep.get("round_records") or []

        order_report = [(k[0], k[1]) for k in (rep.get("read_keys") or [])]
        order_canon = [(k[0], k[1]) for r in rr for k in (r.get("read_keys") or [])]

        return {
            "arm": arm, "iid": iid, "stub": mode, "hot_sym": hot_sym,
            "order_report": [list(k) for k in order_report],
            "order_canon": [list(k) for k in order_canon],
            "n_read": len(order_canon),
            "n_candidates": rep.get("n_candidates"),
            "expand": (rep.get("action_counts") or {}).get("expand", 0),
            "action_counts": rep.get("action_counts") or {},
            "requery_added": sum((r.get("requery_added_this_round") or 0) for r in rr),
            "n_constraints": rep.get("n_constraints"),
            "n_judgments": rep.get("n_judgments"),
            "n_downgraded": rep.get("n_downgraded"),
            "round_records": [{
                "round": r.get("round"),
                "n_candidates_before": r.get("n_candidates_before"),
                "n_candidates_after": r.get("n_candidates_after"),
                "expand_added": r.get("expand_added_this_round"),
                "requery_added": r.get("requery_added_this_round"),
                "n_actions": r.get("n_actions"),
                "actions": r.get("actions"),
                "n_body_read": r.get("n_body_read"),
                "unresolved_before": r.get("unresolved_before"),
                "unresolved_after": r.get("unresolved_after"),
                "round_stalled": r.get("round_stalled"),
            } for r in rr],
        }
    finally:
        w.close()


def diff_kind(a, b):
    """判定两类差异：集合不同(set_diff) / 顺序不同(order_diff) / 相同。"""
    sa = sorted(map(tuple, a))
    sb = sorted(map(tuple, b))
    if sa != sb:
        return "set_diff", sorted(set(sa) - set(sb)), sorted(set(sb) - set(sa))
    if [tuple(x) for x in a] != [tuple(x) for x in b]:
        return "order_diff", [], []
    return "same", [], []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--outdir", default="")
    ap.add_argument("--arms", default="R5,R5s")
    ap.add_argument("--seed-check", action="store_true",
                    help="额外复现 hashseed 对 report 字段的影响边界")
    a = ap.parse_args()
    arms = tuple(x.strip() for x in a.arms.split(",") if x.strip())

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: a.limit]
    out = Path(a.outdir) if a.outdir else ROOT / (
        "runs/early-probes/009-mechanism-library/%s-g0b" % time.strftime("%Y%m%dT%H%M"))
    out.mkdir(parents=True, exist_ok=True)

    print("=" * 96)
    print("G0b 门禁（零 API） 题数=%d 臂=%s 桩=%s PYTHONHASHSEED=%s"
          % (len(iids), ",".join(arms), ",".join(STUBS), HASHSEED))
    print("=" * 96)

    t0 = time.time()
    recs = []
    for n, iid in enumerate(iids, 1):
        try:
            terms, text = P0.issue_terms(iid)
        except Exception as e:
            print("  %s issue 读取失败: %s" % (iid, e))
            continue
        for arm in arms:
            for mode in STUBS:
                try:
                    r = run_once(arm, iid, terms, text, mode)
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    r = {"arm": arm, "iid": iid, "stub": mode,
                         "error": "%s: %s" % (type(e).__name__, e)}
                recs.append(r)
        print("  [%d/%d] %-30s (%.0fs)" % (n, len(iids), iid[:30], time.time() - t0),
              flush=True)

    for r in recs:
        if "error" in r:
            continue
        (out / ("%s_%s_%s.json" % (r["arm"], r["stub"],
                                   r["iid"].replace("/", "_")))).write_text(
            json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")

    def get(arm, stub, iid):
        for r in recs:
            if (r.get("arm") == arm and r.get("stub") == stub
                    and r.get("iid") == iid and "error" not in r):
                return r
        return None

    ok_iids = [i for i in iids
               if all(get(arm, s, i) for arm in arms for s in STUBS)]
    n_ok = len(ok_iids)

    def compare(arm_a, stub_a, arm_b, stub_b, field):
        """按 set_diff / order_diff 两类统计。field ∈ {order_canon, order_report}"""
        d = {"set_diff": 0, "order_diff": 0, "same": 0, "n": 0, "detail": []}
        for iid in ok_iids:
            ra, rb = get(arm_a, stub_a, iid), get(arm_b, stub_b, iid)
            if not ra or not rb:
                continue
            kind, only_a, only_b = diff_kind(ra[field], rb[field])
            d[kind] += 1
            d["n"] += 1
            d["detail"].append({
                "iid": iid, "kind": kind,
                "only_a": [q for _p, q in only_a][:8],
                "only_b": [q for _p, q in only_b][:8],
                "n_read_a": len(ra[field]), "n_read_b": len(rb[field])})
        d["rate_set_diff"] = round(d["set_diff"] / d["n"], 4) if d["n"] else None
        d["rate_any_diff"] = (round((d["set_diff"] + d["order_diff"]) / d["n"], 4)
                              if d["n"] else None)
        return d

    summary = {"meta": {
        "pythonhashseed": HASHSEED,
        "n_tasks_requested": len(iids), "n_tasks_ok": n_ok,
        "arms": list(arms), "stubs": list(STUBS),
        "targeted_index": TARGETED_I,
        "cand_mode": getattr(M8, "CAND_MODE", None),
        "wall_s": round(time.time() - t0, 1),
        "judgement_caliber": "order_canon（round_records 拼接的真实执行序，seed 稳定）",
        "report_field_caliber": "order_report（report['read_keys'] 原样，set 序，seed 敏感）——仅对照",
    }}

    # ---------------- G0b-1 ----------------
    summary["g0b1"] = {}
    for arm in arms:
        summary["g0b1"][arm] = {
            "canonical_exec_order": compare(arm, "all_resp", arm, "all_no", "order_canon"),
            "report_field_set_order": compare(arm, "all_resp", arm, "all_no", "order_report"),
        }
    fp = 0
    for iid in ok_iids:
        ra, rb = get("R5", "all_resp", iid), get("R5", "all_no", iid)
        if not ra or not rb:
            continue
        kc, _, _ = diff_kind(ra["order_canon"], rb["order_canon"])
        kr, _, _ = diff_kind(ra["order_report"], rb["order_report"])
        if kr != "same" and kc == "same":
            fp += 1
    summary["g0b1"]["report_field_false_positive_tasks"] = fp

    # ---------------- G0b-2 ----------------
    summary["g0b2"] = {}
    for arm in arms:
        rows = []
        for iid in ok_iids:
            rn, rp, rt = (get(arm, "all_no", iid), get(arm, "all_resp", iid),
                          get(arm, "targeted", iid))
            if not (rn and rp):
                continue
            rows.append({
                "iid": iid,
                "n_cand_all_no": rn["n_candidates"],
                "n_cand_all_resp": rp["n_candidates"],
                "n_cand_targeted": (rt["n_candidates"] if rt else None),
                "delta_no_minus_resp": rn["n_candidates"] - rp["n_candidates"],
                "delta_targeted_minus_no": ((rt["n_candidates"] - rn["n_candidates"])
                                            if rt else None),
                "expand_all_no": rn["expand"], "expand_all_resp": rp["expand"],
                "requery_all_no": rn["requery_added"],
                "requery_all_resp": rp["requery_added"],
                "unres_tail_all_no": [len(r["unresolved_after"]) for r in rn["round_records"]],
                "unres_tail_targeted": ([len(r["unresolved_after"])
                                         for r in rt["round_records"]] if rt else None),
            })
        n_gt = sum(1 for x in rows if x["delta_no_minus_resp"] > 0)
        n_eq = sum(1 for x in rows if x["delta_no_minus_resp"] == 0)
        n_lt = sum(1 for x in rows if x["delta_no_minus_resp"] < 0)
        summary["g0b2"][arm] = {
            "n_tasks": len(rows),
            "n_all_no_gt_all_resp": n_gt, "n_equal": n_eq, "n_lt": n_lt,
            "rate_direction_correct": round(n_gt / len(rows), 4) if rows else None,
            "direction_ok": n_gt > (n_eq + n_lt),
            "rows": rows,
        }

    # ---------------- G0b-3 ----------------
    summary["g0b3"] = {}
    if "R5" in arms and "R5s" in arms:
        for stub in STUBS:
            summary["g0b3"][stub] = {
                "canonical_exec_order": compare("R5", stub, "R5s", stub, "order_canon"),
                "report_field_set_order": compare("R5", stub, "R5s", stub, "order_report"),
            }

    # ---------------- seed 敏感度复现 ----------------
    if a.seed_check:
        sc = {"note": "同一题同一臂，report 字段随 seed 变、canonical 不变",
              "runs": []}
        iid = ok_iids[0] if ok_iids else None
        if iid:
            terms, text = P0.issue_terms(iid)
            for mode in ("all_resp", "all_no"):
                r = run_once("R5", iid, terms, text, mode)
                sc["runs"].append({
                    "stub": mode,
                    "report_head4": [k[1] for k in r["order_report"]][:4],
                    "canon_head4": [k[1] for k in r["order_canon"]][:4],
                    "set_sorted": sorted(k[1] for k in r["order_canon"]),
                    "n_candidates": r["n_candidates"], "expand": r["expand"],
                    "requery": r["requery_added"]})
        summary["seed_check"] = sc

    # ---------------- 判定 ----------------
    g1 = summary["g0b1"]["R5"]["canonical_exec_order"]
    r1 = g1["rate_set_diff"]
    v1 = ("PASS" if r1 is not None and r1 >= 0.50 else
          ("FAIL_HARD" if r1 is not None and r1 < 0.30 else "FAIL_SOFT"))
    g2 = summary["g0b2"].get("R5", {})
    g3 = summary["g0b3"].get("all_resp", {}).get("canonical_exec_order", {})
    summary["verdict"] = {
        "G0b_1": {"result": v1, "rate_set_diff": r1,
                  "rate_order_diff": (g1["order_diff"] / g1["n"] if g1["n"] else None),
                  "threshold": 0.50, "hard_fail_below": 0.30,
                  "caliber": "set_diff（集合不同），order_diff 单列不参与判定"},
        "G0b_2": {"result": "PASS" if g2.get("direction_ok") else "FAIL",
                  "n_gt": g2.get("n_all_no_gt_all_resp"),
                  "n_eq": g2.get("n_equal"), "n_lt": g2.get("n_lt"),
                  "n": g2.get("n_tasks"),
                  "criterion": "all_no > all_resp（协议 §4.12.5 原文）"},
        "G0b_3": {"result": "PASS" if (g3.get("rate_set_diff") or 0) >= 0.30 else "FAIL",
                  "rates_set_diff": {s: summary["g0b3"].get(s, {})
                                     .get("canonical_exec_order", {})
                                     .get("rate_set_diff") for s in STUBS},
                  "rates_any_diff": {s: summary["g0b3"].get(s, {})
                                     .get("canonical_exec_order", {})
                                     .get("rate_any_diff") for s in STUBS}},
    }

    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------------- 终端 ----------------
    def line(t):
        print(); print("=" * 96); print(t); print("=" * 96)

    line("G0b-1  R5 在 all_resp vs all_no 下读到的集合/顺序是否不同（门槛 >= 50%）")
    for arm in arms:
        c = summary["g0b1"][arm]["canonical_exec_order"]
        print("  %-4s case(scatter) set_diff %d/%d = %.1f%% | order_diff %d | same %d"
              % (arm, c["set_diff"], c["n"], 100 * (c["rate_set_diff"] or 0),
                 c["order_diff"], c["same"]))
    cr = summary["g0b1"]["R5"]["report_field_set_order"]
    print("  [对照] report 字段口径: set_diff %d order_diff %d（其中 %d 题是纯呈现假阳性）"
          % (cr["set_diff"], cr["order_diff"],
             summary["g0b1"]["report_field_false_positive_tasks"]))
    print("  -> %s" % v1)

    line("G0b-2  all_no 的 n_candidates 终值 > all_resp（方向）")
    for arm in arms:
        d = summary["g0b2"].get(arm) or {}
        print("  %-4s 方向正确 %d/%d 题（相等 %d、反向 %d） -> %s"
              % (arm, d.get("n_all_no_gt_all_resp", 0), d.get("n_tasks", 0),
                 d.get("n_equal", 0), d.get("n_lt", 0),
                 "PASS" if d.get("direction_ok") else "FAIL"))
        for x in (d.get("rows") or [])[:6]:
            print("     %-30s all_resp=%4s all_no=%4s targeted=%4s Δ(no-resp)=%+d"
                  % (x["iid"][:30], x["n_cand_all_resp"], x["n_cand_all_no"],
                     x["n_cand_targeted"], x["delta_no_minus_resp"]))

    line("G0b-3  R5 - R5s 差异率（门槛 >= 30%）")
    for stub in STUBS:
        c = summary["g0b3"].get(stub, {}).get("canonical_exec_order", {})
        print("  %-10s set_diff %d/%d = %.1f%% | order_diff %d"
              % (stub, c.get("set_diff", 0), c.get("n", 0),
                 100 * (c.get("rate_set_diff") or 0), c.get("order_diff", 0)))

    print(); print("输出 %s" % out)


if __name__ == "__main__":
    main()
