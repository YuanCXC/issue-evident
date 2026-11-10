"""G0b 门禁：判断全反时 R5 的读序与候选池是否改变（零 API、零模型）。

为什么要有这一关
----------------
旧 G0 检验（scripts/2026-11-11-m8-g0-inversion.py）实测 A2/A3/A4 在
「全 responsible vs 全 not_responsible」两种桩下读序 5/5 完全相同 ——
判断与选读解耦，H2 的一切读数在此之前不成立。

R5 修了两处（协议 §4.12.4/4.12.6）：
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

**关于「read_keys 是否相同」的口径（本脚本的关键决定）**
=======================================================
report["read_keys"] 来自 ActionEngine.read_keys，是一个 **set**；它被
[m8_constraint_adaptive.py](L1299) 直接列表化，因此顺序 = Python 的 set
迭代顺序 = 受 PYTHONHASHSEED 影响。

实测（2026-11-10，1 题 × 3 seed，同一份代码）：
  seed 0      report_read_keys 前 4 = ['_separable', 'test_custom_model_n_outputs', ...]
  seed 1      report_read_keys 前 4 = ['separability_matrix', '_coord_matrix', ...]
  seed 12345  report_read_keys 前 4 = ['_cdot', 'test_separable', ...]
  —— 但同一批 run 的 **真实执行序**（round_records 里每轮的 read_keys，取自
     eng.read_seq 这个 list）在 3 个 seed 下**完全相同**，集合本身、n_candidates、
     expand 次数、requery 增量、每轮 unresolved 也全部逐位相同。

即：hashseed 污染的是**报告字段的呈现顺序**，不是搜索行为。
若直接拿 report["read_keys"] 比「是否相同」，G0b-1 会把纯呈现差异记成
「读序改变了」——判据会**假通过**。

故本脚本对每题同时算两个口径并**都报**：
  order_report   report["read_keys"] 原样（set 序，seed 敏感）—— 仅作对照，不用于判定
  order_canon    从 round_records 按轮次拼接的真实执行序（list 序，seed 稳定）—— **判定口径**
两条口径的差异本身也落盘（n_tasks_order_report_only_diff），用来量化该
假阳性风险有多大。

运行方式与确定性
----------------
脚本在**同一进程**内跑完所有「臂 × 桩 × 题」，避免跨进程差异；
启动时若未设置 PYTHONHASHSEED，会以 PYTHONHASHSEED=0 **重执行自身**，
并把实际生效的 seed 写进 summary（协议 §4.12.7 纪律 1/2）。

用法
----
    python scripts/2026-11-11-m8-g0b-search-control.py
    python scripts/2026-11-11-m8-g0b-search-control.py --limit 12
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
SCRIPTS = ROOT / "scripts"

# ---------------------------------------------------------------- hashseed 固定
def _ensure_hashseed():
    """协议 §4.12.7：逐位比对类验证必须显式固定 PYTHONHASHSEED 并记录。

    未设置就以 0 重新执行自身；已设置则沿用（允许外部指定别的值做敏感性检查）。
    """
    cur = os.environ.get("PYTHONHASHSEED")
    if cur is None:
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
"""targeted 桩选第几个（按 s0_rank 升序）。1 = 第二个，避开 start_symbol 常占的第 0 位。"""


# ---------------------------------------------------------------- 三组桩
def make_verdict_stub(anchors, mode, target_i=TARGETED_I):
    """造桩：只决定 verdict，evidence 一律取函数体首行（保证过闸门）。

    mode:
      all_resp  全部 responsible
      all_no    全部 not_responsible
      targeted  只让「本轮读到的这批里 s0_rank 第 target_i 小」的那个函数 responsible

    evidence 取函数体真实首行，是为了把变量隔离干净：若返回空串会被闸门降级
    为 unknown，于是「判断没影响读序」与「判断被闸门全拦了」分不清。
    """
    import re

    def stub(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            cons = []
            for i, a in enumerate(anchors[:3]):
                cons.append({"cid": "C%d" % (i + 1), "trigger": "t%d" % i,
                             "actual": "a%d" % i,
                             "expected": "behaves like %s" % a,
                             "anchors": [a], "source_span": "s%d" % i})
            return ({"constraints": cons, "start_symbol": "S1",
                     "relation": "contain", "edit_hypothesis": "h"}, {})

        fmap = dict(re.findall(r"\[(F\d+)\] path=\S+ symbol=(\S+)", prompt))
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n" + chr(96) * 3 + r"python\n(.*?)\n" + chr(96) * 3,
            prompt, re.S))
        fk_sorted = sorted(fmap)
        # targeted：按 prompt 里出现的顺序无法拿到 s0_rank，改用稳定下标
        # （prompt 中 F 编号本身即按候选序生成，故第 target_i 个可复现）
        hot = fk_sorted[target_i] if len(fk_sorted) > target_i else (
            fk_sorted[0] if fk_sorted else None)

        js = []
        for fk in fk_sorted:
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in sorted(cmap):
                if not ev:
                    v = "unknown"
                elif mode == "all_resp":
                    v = "responsible"
                elif mode == "all_no":
                    v = "not_responsible"
                else:
                    v = "responsible" if fk == hot else "not_responsible"
                js.append({"f": fk, "c": ck, "verdict": v, "evidence": ev})
        return ({"judgments": js}, {})

    return stub


# ---------------------------------------------------------------- 单次运行
def run_once(arm, iid, terms, text, mode):
    """跑一臂一桩一题，抽取读数。调用方负责建 world 的开销。"""
    w = P1.P1World(iid)
    try:
        w.build(terms)
        anchors = stall.issue_anchors(text)
        m = M8.get_arm(arm)()
        m.caller = make_verdict_stub(anchors, mode)
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
        rr = rep.get("round_records") or []

        order_report = [(k[0], k[1]) for k in (rep.get("read_keys") or [])]
        order_canon = []
        for r in rr:
            for k in (r.get("read_keys") or []):
                order_canon.append((k[0], k[1]))

        return {
            "arm": arm, "iid": iid, "stub": mode,
            "order_report": [list(k) for k in order_report],
            "order_canon": [list(k) for k in order_canon],
            "set_canon": sorted(list(k) for k in set(map(tuple, order_canon))),
            "n_read": len(order_canon),
            "n_candidates": rep.get("n_candidates"),
            "action_counts": rep.get("action_counts") or {},
            "expand": (rep.get("action_counts") or {}).get("expand", 0),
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--outdir", default="")
    ap.add_argument("--arms", default="R5,R5s")
    a = ap.parse_args()

    arms = tuple(x.strip() for x in a.arms.split(",") if x.strip())

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: a.limit]

    out = Path(a.outdir) if a.outdir else ROOT / (
        "runs/009-mechanism-library/%s-g0b" % time.strftime("%Y%m%dT%H%M"))
    out.mkdir(parents=True, exist_ok=True)

    print("=" * 96)
    print("G0b 门禁（零 API）  题数=%d  臂=%s  桩=%s  PYTHONHASHSEED=%s"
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

    # ------------------------------------------------------------ 落盘逐条
    for r in recs:
        if "error" in r:
            continue
        name = "%s_%s_%s.json" % (r["arm"], r["stub"], r["iid"].replace("/", "_"))
        (out / name).write_text(
            json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ 汇总
    def get(arm, stub, iid):
        for r in recs:
            if r.get("arm") == arm and r.get("stub") == stub and r.get("iid") == iid:
                return r if "error" not in r else None
        return None

    ok_iids = [i for i in iids
               if all(get(arm, s, i) for arm in arms for s in STUBS)]

    def cmp_field(arm, stub_a, stub_b, field):
        """两桩下 field 不同 / 相同的题数。"""
        diff, same, detail = 0, 0, []
        for iid in ok_iids:
            ra, rb = get(arm, stub_a, iid), get(arm, stub_b, iid)
            if ra is None or rb is None:
                continue
            va, vb = ra[field], rb[field]
            d = (va != vb)
            diff += d
            same += (not d)
            detail.append({"iid": iid, "same": not d,
                           "a_head": (va[:3] if isinstance(va, list) else va),
                           "b_head": (vb[:3] if isinstance(vb, list) else vb),
                           "a": va, "b": vb})
        return {"n_diff": diff, "n_same": same, "n": diff + same,
                "rate": (round(diff / (diff + same), 4) if (diff + same) else None),
                "detail": detail}

    n_ok = len(ok_iids)
    summary = {
        "meta": {
            "pythonhashseed": HASHSEED,
            "n_tasks_requested": len(iids), "n_tasks_ok": n_ok,
            "arms": list(arms), "stubs": list(STUBS),
            "cand_mode": getattr(M8, "CAND_MODE", None),
            "wall_s": round(time.time() - t0, 1),
            "note": "read_keys 判定口径 = round_records 拼接的真实执行序（seed 稳定）；"
                    "order_report 为 report['read_keys'] 原样（set 序，seed 敏感），仅作对照",
        },
        "g0b1": {},
        "g0b2": {},
        "g0b3": {},
    }

    # ---- G0b-1：all_resp vs all_no ----
    for arm in arms:
        for field, label in (("order_canon", "canonical_exec_order"),
                             ("order_report", "report_field_set_order")):
            c = cmp_field(arm, "all_resp", "all_no", field)
            summary["g0b1"].setdefault(arm, {})[label] = {
                "n_diff": c["n_diff"], "n": c["n"], "rate": c["rate"],
                "detail": c["detail"]}
    # 两口径差异计数：说明 set 序会误报多少题
    fp = 0
    for iid in ok_iids:
        ra, rb = get("R5", "all_resp", iid), get("R5", "all_no", iid)
        if not ra or not rb:
            continue
        canon_diff = ra["order_canon"] != rb["order_canon"]
        report_diff = ra["order_report"] != rb["order_report"]
        if report_diff and not canon_diff:
            fp += 1
    summary["g0b1"]["order_report_false_positive_tasks"] = fp
    summary["g0b1"]["order_report_false_positive_note"] = (
        "order_report 判 DIFF 但 canonical 判 SAME 的题数：这些是纯 set 迭代序"
        "造成的假阳性，若用 report 字段做判据会被误计为「读序改变」")

    # ---- G0b-2：all_no 的 n_candidates 终值 > all_resp ----
    for arm in arms:
        rows = []
        for iid in ok_iids:
            rn = get(arm, "all_no", iid)
            rr_ = get(arm, "all_resp", iid)
            rt = get(arm, "targeted", iid)
            if not (rn and rr_):
                continue
            rows.append({
                "iid": iid,
                "n_cand_all_no": rn["n_candidates"],
                "n_cand_all_resp": rr_["n_candidates"],
                "n_cand_targeted": (rt["n_candidates"] if rt else None),
                "delta_no_minus_resp": rn["n_candidates"] - rr_["n_candidates"],
                "expand_all_no": rn["expand"], "expand_all_resp": rr_["expand"],
                "requery_all_no": rn["requery_added"],
                "requery_all_resp": rr_["requery_added"],
            })
        n_gt = sum(1 for x in rows if x["delta_no_minus_resp"] > 0)
        n_eq = sum(1 for x in rows if x["delta_no_minus_resp"] == 0)
        summary["g0b2"][arm] = {
            "n_tasks": len(rows),
            "n_all_no_gt_all_resp": n_gt,
            "n_equal": n_eq,
            "rate_direction_correct": round(n_gt / len(rows), 4) if rows else None,
            "direction_ok": n_gt > n_eq,
            "rows": rows,
        }

    # ---- G0b-3：R5 vs R5s ----
    if "R5" in arms and "R5s" in arms:
        for stub in STUBS:
            for field, label in (("order_canon", "canonical_exec_order"),
                                 ("order_report", "report_field_set_order")):
                diff, n = 0, 0
                det = []
                for iid in ok_iids:
                    a_ = get("R5", stub, iid)
                    b_ = get("R5s", stub, iid)
                    if not a_ or not b_:
                        continue
                    d = a_[field] != b_[field]
                    diff += d
                    n += 1
                    det.append({"iid": iid, "diff": d})
                summary["g0b3"].setdefault(stub, {})[label] = {
                    "n_diff": diff, "n": n,
                    "rate": round(diff / n, 4) if n else None,
                    "detail": det}

    # ---- 判据判定 ----
    def verdict_g0b1():
        v = summary["g0b1"]["R5"]["canonical_exec_order"]["rate"]
        return ("PASS" if v is not None and v >= 0.50 else
                ("FAIL_HARD" if v is not None and v < 0.30 else "FAIL_SOFT")), v

    v1, r1 = verdict_g0b1()
    summary["verdict"] = {
        "G0b_1": {"result": v1, "rate": r1, "threshold": 0.50,
                  "hard_fail_below": 0.30},
        "G0b_2": {"result": "PASS" if summary["g0b2"].get("R5", {}).get("direction_ok")
                  else "FAIL",
                  "detail": {a: {"n_gt": summary["g0b2"][a]["n_all_no_gt_all_resp"],
                                 "n_eq": summary["g0b2"][a]["n_equal"],
                                 "n": summary["g0b2"][a]["n_tasks"]}
                             for a in summary["g0b2"]}},
        "G0b_3": {"result": ("PASS" if (summary["g0b3"].get("all_resp", {})
                                        .get("canonical_exec_order", {})
                                        .get("rate") or 0) >= 0.30 else "FAIL"),
                  "rates": {s: summary["g0b3"].get(s, {})
                            .get("canonical_exec_order", {}).get("rate")
                            for s in STUBS}},
    }

    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ 终端报告
    print()
    print("=" * 96)
    print("G0b-1  R5 在 all_resp vs all_no 下 read_keys 是否不同（门槛 >= 50%%)")
    print("=" * 96)
    for label in ("canonical_exec_order", "report_field_set_order"):
        c = summary["g0b1"]["R5"][label]
        print("  %-24s %d/%d = %.1f%%" % (label, c["n_diff"], c["n"],
                                          100 * (c["rate"] or 0)))
    print("  order_report 假阳性题数 = %d（report 判变、真实执行序未变）"
          % summary["g0b1"]["order_report_false_positive_tasks"])
    print("  -> %s" % v1)

    print()
    print("=" * 96)
    print("G0b-2  all_no 的 n_candidates 终值 > all_resp（方向）")
    print("=" * 96)
    for arm in arms:
        d = summary["g0b2"].get(arm)
        if not d:
            continue
        print("  %-4s 方向正确 %d/%d 题，相等 %d 题 -> %s"
              % (arm, d["n_all_no_gt_all_resp"], d["n_tasks"], d["n_equal"],
                 "PASS" if d["direction_ok"] else "FAIL"))
        for x in d["rows"][:8]:
            print("     %-30s all_no=%4d  all_resp=%4d  Δ=%+d"
                  % (x["iid"][:30], x["n_cand_all_no"], x["n_cand_all_resp"],
                     x["delta_no_minus_resp"]))

    print()
    print("=" * 96)
    print("G0b-3  R5 - R5s 的 read_keys 差异率（门槛 >= 30%%）")
    print("=" * 96)
    for stub in STUBS:
        c = summary["g0b3"].get(stub, {}).get("canonical_exec_order", {})
        print("  %-10s %d/%d = %.1f%%" % (stub, c.get("n_diff", 0), c.get("n", 0),
                                          100 * (c.get("rate") or 0)))

    print()
    print("=" * 96)
    print("输出 %s" % out)
    print("=" * 96)


if __name__ == "__main__":
    main()
