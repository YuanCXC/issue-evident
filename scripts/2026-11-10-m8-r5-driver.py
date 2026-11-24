"""R5 / R5s 真模型驱动（task-16）。

与 s2e 驱动的三个关键差别
--------------------------
1. **落盘 evidence**。s2e 在 run_one_once 里构造 jrows 时漏了 evidence 字段，
   导致 H1-b'（rel_rate）、H1-c（判别力差）、H1-e（打乱配对 gap）、
   H1-f（not_responsible_relevant_rate）四项判据至今为空。
   本驱动逐条落盘原始 evidence 字符串，可直接被 h1_metrics 与人工复核使用。
2. **落盘 round_records**（每轮 read_keys / unresolved / 动作 / 池增长）。
3. **读序一律取 round_records 拼接的执行序**，禁用 report["read_keys"]。
   原因（协议 §4.12.7，Lead 复核 2026-11-10）：report["read_keys"] 由 set 派生，
   Python 的 str hash 每进程随机，同一份代码跨进程该字段的**呈现顺序**会变，
   但真实执行序、动作计数、候选池规模三者稳定。用错字段做逐位比对会得到假阳性。

用法
----
    python scripts/2026-11-10-m8-r5-driver.py --arms R5,R5s --max-tasks 2 --tag smoke
    python scripts/2026-11-10-m8-r5-driver.py --arms R5,R5s --max-tasks 12 --tag pilot
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import m8_constraint_adaptive as M8
import p1_access as P1
import pool as P0


def _pid_alive(pid):
    """跨平台判断 pid 存活。**不能用 os.kill(pid,0)**：Windows 上对非子进程
    会抛 WinError 87 被误判为已死，锁会完全失效（本项目 2026-11-10 实测过）。"""
    if pid <= 0:
        return False
    try:
        import subprocess as sp
        out = sp.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                     capture_output=True, text=True, timeout=15).stdout or ""
        return (" " + out.replace("\n", " ") + " ").find(" %d " % pid) >= 0
    except Exception:
        return False


def acquire_lock(outdir):
    """单写者锁。返回 (ok, lock_path)。"""
    lock = Path(outdir) / ".r5.lock"
    if lock.exists():
        old = lock.read_text().strip()
        pid = int(old) if old.isdigit() else -1
        if pid > 0 and _pid_alive(pid):
            print("[致命] 目录已被进程 %d 占用：%s" % (pid, outdir))
            print("       同时跑两个进程会把同一题写两遍，数据不可用。")
            return False, lock
        print("[提示] 陈旧锁（PID %d 已不在），接管" % pid)
    lock.write_text(str(os.getpid()))
    return True, lock


def exec_order(rep):
    """真实执行序：**只用 round_records 拼接**，不用 report["read_keys"]。

    report["read_keys"] 是从 set 派生的，跨进程呈现顺序会变（hashseed），
    用它比较两次运行会得到假阳性。协议 §4.12.7。
    """
    seq = []
    for r in (rep.get("round_records") or []):
        for k in (r.get("read_keys") or []):
            seq.append(tuple(k) if isinstance(k, (list, tuple)) else k)
    return seq


def build_h1(st):
    """直接调 h1_metrics 拿五个数。**必须在本进程内调用**（要 st.claims 的内存态）。"""
    try:
        h = st.h1_metrics(seed=0)
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    return h


def _kept_flag(st, j):
    """该判断是否过闸门。**H1-f 分母就靠这个字段**。"""
    try:
        from m8_state import gate
        fstat = st.funcs.get((j["func"]["path"], j["func"]["qname"]))
        body = getattr(fstat, "body_raw", "") or ""
        kept, _reason = gate(j["verdict"], j.get("evidence") or "", body)
        return kept == j["verdict"]
    except Exception:
        return None


def _gate_reason(st, j):
    try:
        from m8_state import gate
        fstat = st.funcs.get((j["func"]["path"], j["func"]["qname"]))
        body = getattr(fstat, "body_raw", "") or ""
        _kept, reason = gate(j["verdict"], j.get("evidence") or "", body)
        return reason
    except Exception:
        return None


def _ledger_dict(led):
    """Ledger 是 dataclass，没有 as_dict；用 dataclasses.asdict 并补 read_tokens。"""
    try:
        import dataclasses
        d = dataclasses.asdict(led)
        d["read_tokens"] = led.read_tokens
        return d
    except Exception:
        return {}


def run_one(arm, iid, terms, text):
    """跑一题一个臂，返回可落盘的完整记录。"""
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm(arm)()
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
        st = m.last_state
        judgments = m.last_judgments or []
        rr = rep.get("round_records") or []

        # **计划失败必须显式标记**（照抄 s2e 的口径）。
        # 为什么：第 1 次调用没产出可用约束时，st 为 None、没有任何判断发生。
        # 若仍记 status="ok"，该题会以「0 判断」混进 H1 的分母逻辑里，
        # 把「测量失败」伪装成「模型判了 0 条」——本项目已踩过三次同类坑
        # （S2e FAILED / substring / 位置实验 C 组）。
        if st is None or not (rep.get("plan_ok", True)):
            return {
                "arm": arm,
                "iid": iid,
                "status": "fail:plan",
                "effective": False,
                "gen_calls": rep.get("gen_calls"),
                "plan_ok": False,
                "judge_ok": rep.get("judge_ok"),
                "n_constraints": rep.get("n_constraints"),
                "n_judgments": 0,
                "exec_order": [],
                "n_read": 0,
                "jrows": [],
                "h1": {},
                "round_records": [],
                "action_counts": {},
                "n_actions": None,
                "start_record": rep.get("start_record"),
                "ledger": _ledger_dict(w.ledger),
            }

        h1 = build_h1(st)

        # **落盘 constraints**（Lead 2026-11-10 要求）。
        # 缺它就无法逐条复核 h1_metrics 里 relevance_of(evidence, constraint) 的判定，
        # 只能看到汇总比率而不能验算——本项目已因「只存聚合量」踩过多次坑。
        cons_dump = []
        for c in (m.last_constraints or []):
            cons_dump.append({
                "cid": getattr(c, "cid", None),
                "trigger": getattr(c, "trigger", None),
                "actual": getattr(c, "actual", None),
                "expected": getattr(c, "expected", None),
                "anchors": list(getattr(c, "anchors", []) or []),
                "source_span": getattr(c, "source_span", None),
                "text": getattr(c, "text", None),
            })

        return {
            "arm": arm,
            "iid": iid,
            "status": "ok",
            "effective": True,
            "constraints": cons_dump,
            "gen_calls": rep.get("gen_calls"),
            "gen_call_cap": rep.get("gen_call_cap"),
            "n_constraints": rep.get("n_constraints"),
            "n_judgments": rep.get("n_judgments"),
            "judge_ok": rep.get("judge_ok"),
            "plan_ok": rep.get("plan_ok"),
            # ---- 读序：唯一口径 ----
            "exec_order": [list(k) for k in exec_order(rep)],
            "n_read": len(exec_order(rep)),
            # ---- 逐条判断：**含 evidence**（s2e 缺的就是这个）----
            # 逐条判断。**kept 必须落盘**（2026-11-10 Lead 要求）：
            # H1-f 的分母是「过闸门的 counter 数」，而只存 evidence 无法离线判定
            # 是否过闸（gate 还要求 evidence 是函数体逐字子串）。缺 kept 时
            # H1-f 只能给区间 [40.85%, 53.37%]，不能精确定值，也就无法判定。
            # body_len 用于事后核查 evidence 长度是否可能来自该函数体。
            "jrows": [
                {
                    "path": j["func"]["path"],
                    "qname": j["func"]["qname"],
                    "cid": j["cid"],
                    "verdict": j["verdict"],
                    "evidence": j["evidence"],
                    "evidence_len": len(j.get("evidence") or ""),
                    "kept": _kept_flag(st, j),
                    "gate_reason": _gate_reason(st, j),
                    "body_len": len((st.funcs.get(
                        (j["func"]["path"], j["func"]["qname"])) or
                        type("X", (), {"body_raw": ""})()).body_raw or ""),
                } for j in judgments
            ],
            # ---- H1 五个数 ----
            "h1": h1,
            # ---- 轮级 ----
            "round_records": [
                {
                    "round": r.get("round"),
                    "read_keys": [list(k) for k in (r.get("read_keys") or [])],
                    "n_body_read": r.get("n_body_read"),
                    "n_judgments": r.get("n_judgments"),
                    "unresolved_before": r.get("unresolved_before"),
                    "unresolved_after": r.get("unresolved_after"),
                    "n_actions": r.get("n_actions"),
                    "actions": r.get("actions"),
                    "round_stalled": r.get("round_stalled"),
                    "n_candidates_before": r.get("n_candidates_before"),
                    "n_candidates_after": r.get("n_candidates_after"),
                    "expand_added_this_round": r.get("expand_added_this_round"),
                    "requery_added_this_round": r.get("requery_added_this_round"),
                } for r in rr
            ],
            "action_counts": rep.get("action_counts"),
            "n_actions": rep.get("n_actions"),
            "start_record": rep.get("start_record"),
            "state_stats": rep.get("state_stats"),
            "ledger": _ledger_dict(w.ledger),
        }
    finally:
        w.close()


def aggregate(records, arm):
    """把一个臂的记录汇总成必报读数。"""
    # **只统计 effective=True 的记录**。计划失败的题没有产生任何判断，
    # 留在分母里会把「测量失败」算成「模型判得少」，与 s2e 的口径一致。
    all_arm = [r for r in records if r.get("arm") == arm]
    rs = [r for r in all_arm if r.get("status") == "ok" and r.get("effective")]
    n_fail_plan = sum(1 for r in all_arm if r.get("status") == "fail:plan")
    if not rs:
        return {"n": 0, "n_fail_plan": n_fail_plan}
    # ---- H1 各数（跨题合并：分子分母分别累加，不是平均）----
    n_dec = sum((r["h1"].get("n_responsible_not_responsible") or 0) for r in rs
                if isinstance(r.get("h1"), dict))
    n_verb = sum((r["h1"].get("n_verbatim") or 0) for r in rs
                 if isinstance(r.get("h1"), dict))
    n_rel = sum((r["h1"].get("n_verbatim_and_relevant") or 0) for r in rs
                if isinstance(r.get("h1"), dict))
    n_cnt = sum((r["h1"].get("n_not_responsible") or 0) for r in rs
                if isinstance(r.get("h1"), dict))
    # counter 子集的 relevant 数：由 rate * n 反推不精确，改用逐题取率后加权
    cnt_rel = 0
    for r in rs:
        h = r.get("h1")
        if not isinstance(h, dict):
            continue
        c = h.get("n_not_responsible") or 0
        rate = h.get("not_responsible_relevant_rate")
        if c and rate is not None:
            cnt_rel += int(round(rate * c))
    # 打乱 gap：逐题 gap 的均值（逐题同 seed=0，可复核）
    gaps = [r["h1"].get("h1_shuffle_gap") for r in rs
            if isinstance(r.get("h1"), dict)
            and r["h1"].get("h1_shuffle_gap") is not None]
    # evidence 唯一率：**评估 H1-e 打乱检验有没有检出力**。
    # 同一函数的多条约束常共用同一段 evidence，打乱 cid 后 evidence 池几乎不变，
    # 此时 gap≈0 是「仪器测不出」，不是「闸门无判别力」。两者性质完全不同。
    uniq_rates = []
    for r in rs:
        evs = [j.get("evidence") or "" for j in (r.get("jrows") or [])]
        if evs:
            uniq_rates.append(len(set(evs)) / len(evs))
    # ---- H2-a 动作计数 ----
    ac = {}
    for r in rs:
        for k, v in (r.get("action_counts") or {}).items():
            ac[k] = ac.get(k, 0) + v
    # ---- 停滞 ----
    tot_rounds = sum(len(r.get("round_records") or []) for r in rs)
    n_stall = sum(1 for r in rs for x in (r.get("round_records") or [])
                  if x.get("round_stalled"))
    # ---- 成本 ----
    led = [r.get("ledger") or {} for r in rs]
    return {
        "n_tasks": len(rs),
        "n_fail_plan": n_fail_plan,
        "H1a_prime_pass_rate": (round(n_verb / n_dec, 4) if n_dec else None),
        # **协议 §4.1 第 526 行写死：rel_rate 的分母是「通过闸门的判断数」n_verb，
        # 不是全部判断数 n_dec。** 用 n_dec 会让 rel_rate 退化成 pass_rate 的再次加权，
        # 且在下一次效应较弱时，分母选择会直接决定判定结果（Lead 2026-11-10 复核指出）。
        "H1b_prime_rel_rate": (round(n_rel / n_verb, 4) if n_verb else None),
        "H1b_prime_rel_rate_wrong_den": (round(n_rel / n_dec, 4) if n_dec else None),
        "H1f_not_resp_rel_rate": (round(cnt_rel / n_cnt, 4) if n_cnt else None),
        "H1e_shuffle_gap_mean": (round(sum(gaps) / len(gaps), 4) if gaps else None),
        "evidence_unique_rate_mean": (round(sum(uniq_rates) / len(uniq_rates), 4)
                                     if uniq_rates else None),
        # 全部题的唯一率都 >=0.5 才算 H1-e 有检出力；否则 gap 不可解读
        "H1e_has_power": (all(u >= 0.5 for u in uniq_rates) if uniq_rates else None),
        "n_decided": n_dec, "n_verbatim": n_verb,
        "n_verbatim_and_relevant": n_rel, "n_not_responsible": n_cnt,
        "action_counts": ac,
        "stall_rate": (round(n_stall / tot_rounds, 4) if tot_rounds else None),
        "gen_calls_total": sum((r.get("gen_calls") or 0) for r in rs),
        "gen_prompt_tokens": sum((x.get("gen_prompt_tokens") or 0) for x in led),
        "gen_output_tokens": sum((x.get("gen_output_tokens") or 0) for x in led),
        "funcs_read": sum((x.get("funcs_read") or 0) for x in led),
        "chars_read": sum((x.get("chars_read") or 0) for x in led),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="R5,R5s")
    ap.add_argument("--max-tasks", type=int, default=2)
    ap.add_argument("--tag", default="pilot")
    ap.add_argument("--sleep-between", type=float, default=20.0)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--no-resume", dest="resume", action="store_true",
                    default=False)
    args = ap.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    for a in arms:
        if a not in M8.ARMS:
            print("未知臂 %r" % a)
            return 2

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" / ("%s-r5-%s" % (ts, args.tag)))
    outdir.mkdir(parents=True, exist_ok=True)

    ok, lock = acquire_lock(outdir)
    if not ok:
        return 3

    t0 = time.time()
    tasks_path = outdir / "tasks.jsonl"
    done = {}
    if args.resume and tasks_path.exists():
        for line in tasks_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("iid") and r.get("arm"):
                done[(r["iid"], r["arm"])] = r

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: args.max_tasks]
    print("=" * 88)
    print("R5 驱动 | 臂=%s | 题数=%d | out=%s" % (",".join(arms), len(iids), outdir))
    print("PYTHONHASHSEED = %s" % os.environ.get("PYTHONHASHSEED", "(unset)"))
    print("已存在(%d) 条记录，将跳过" % len(done))
    print("=" * 88)

    all_recs = list(done.values())
    n_run = 0
    for iid in iids:
        for arm in arms:
            if (iid, arm) in done:
                print("[skip] %-34s %s" % (iid, arm))
                continue
            try:
                terms, text = P0.issue_terms(iid)
            except Exception as e:
                print("[err ] %-34s issue 读取失败 %s" % (iid, e))
                continue
            t1 = time.time()
            print("[run ] %-34s %-4s ..." % (iid, arm), end="", flush=True)
            try:
                rec = run_one(arm, iid, terms, text)
            except Exception as e:
                import traceback
                traceback.print_exc()
                rec = {"arm": arm, "iid": iid, "status": "fail:exc",
                       "effective": False, "error": "%s: %s" % (type(e).__name__, e)}
            rec["wall_s"] = round(time.time() - t1, 2)
            with tasks_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            all_recs.append(rec)
            n_run += 1
            hh = rec.get("h1") or {}
            print(" ok  reads=%s actions=%s rel=%s"
                  % (rec.get("n_read"), rec.get("n_actions"),
                     hh.get("verbatim_and_relevant_rate")))
            if args.sleep_between > 0 and n_run < len(iids) * len(arms):
                time.sleep(args.sleep_between)

    # ---------- 汇总 ----------
    summ = {
        "meta": {
            "arms": arms,
            "iids": iids,
            "pythonhashseed": os.environ.get("PYTHONHASHSEED"),
            "wall_s": round(time.time() - t0, 1),
            "read_order_convention": ("round_records 拼接的执行序；"
                                      "禁用 report[read_keys]（协议 §4.12.7）"),
        },
    }
    for arm in arms:
        summ[arm] = aggregate(all_recs, arm)

    # H2-b：两臂执行序差异率
    if len(arms) == 2:
        a1, a2 = arms
        diffs = []
        for iid in iids:
            r1 = next((r for r in all_recs
                       if r.get("iid") == iid and r.get("arm") == a1), None)
            r2 = next((r for r in all_recs
                       if r.get("iid") == iid and r.get("arm") == a2), None)
            if not r1 or not r2:
                continue
            diffs.append({"iid": iid,
                          "same": r1.get("exec_order") == r2.get("exec_order")})
        n_diff = sum(1 for d in diffs if not d["same"])
        summ["H2b_exec_order_diff"] = {
            "n_pairs": len(diffs),
            "n_diff": n_diff,
            "rate": round(n_diff / len(diffs), 4) if diffs else None,
            "per_task": diffs,
        }

    (outdir / "summary.json").write_text(
        json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")

    print()
    print("=" * 88)
    for arm in arms:
        s = summ[arm]
        print("%-4s  n=%s  H1-a'=%s  H1-b'=%s  H1-f=%s  H1-e gap=%s  停滞=%s"
              % (arm, s.get("n_tasks"), s.get("H1a_prime_pass_rate"),
                 s.get("H1b_prime_rel_rate"), s.get("H1f_not_resp_rel_rate"),
                 s.get("H1e_shuffle_gap_mean"), s.get("stall_rate")))
        print("      动作: %s" % s.get("action_counts"))
    if "H2b_exec_order_diff" in summ:
        d = summ["H2b_exec_order_diff"]
        print("H2-b 执行序差异: %d/%d = %s  (门槛 >=0.30)"
              % (d["n_diff"], d["n_pairs"], d["rate"]))
    print("墙钟: %.1fs" % summ["meta"]["wall_s"])
    print("=" * 88)

    try:
        lock.unlink()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())