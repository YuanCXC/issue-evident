
"""S2a‴ 前置 A：Lite 300 全量的 **A2 首轮读集合**（只调第 1 次生成）。

为什么只需 1 次调用（已零 API 验证，5/5 题）：
  A2 的 ArmSpec.actions = ()，故 _run_ladder 里 pre_judge / post_judge 都被跳过，
  读序 = [start_key] + eng.cands 插入序兜底填充，与第 2 次调用的判断内容无关。
  实测：把 judge 桩换成「全 responsible / 全 unknown / 全 not_responsible」三种
  相反内容，读集合逐位相同。

本脚本产出三臂实验的**唯一固定输入**：
  - 每题的首轮读集合（A2 原样，2000 token 提示，真模型）
  - 约束（cid / trigger / expected / anchors）
  - 短名单 F_10x15（逐题冻结）
  - gold join（仅评测端）

产物：runs/early-probes/009-mechanism-library/<ts>-s2a3-firstread/
  tasks.jsonl   每题一行
  blocks/       每题的短名单单独落盘（三臂必须读同一份）
"""
from __future__ import annotations
import argparse, json, os, random, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import m8_constraint_adaptive as M8
import importlib.util

spec = importlib.util.spec_from_file_location("s2e", ROOT / "scripts/2026-11-10-m8-judge-s2e.py")
s2e = importlib.util.module_from_spec(spec)
sys.modules["s2e"] = s2e
spec.loader.exec_module(s2e)

CAND_F_FILES = 15
PER_FILE = 10
K = 4


def pid_alive(pid):
    if pid <= 0:
        return False
    try:
        import subprocess as sp
        out = sp.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                     capture_output=True, text=True, timeout=15).stdout or ""
        return (" " + out.replace("\n", " ") + " ").find(" %d " % pid) >= 0
    except Exception:
        return False


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return P0.slice_tokens(rows, f["start"], f["end"]) if rows else []


def shortlist(P, terms, read_keys):
    """F_10x15：窗口内未读函数，按 issue-BM25 分组取每个窗口文件前 10。

    返回的是**三臂唯一共享的固定输入**：只含 path / qname / 文件内名次 / BM25 分数，
    **不含函数体**（协议 §4.14.6：B1/B2 不得看未读函数的函数体）。
    """
    window = set(P.s0_paths[:CAND_F_FILES])
    cand = [f for f in P.functions
            if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
    if not cand:
        return []
    from collections import Counter, defaultdict
    cnts, lens = [], []
    for f in cand:
        tk = P0.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
        cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
    bm = P0.BM25(cnts, lens)
    sc = bm.score_query(list(terms))
    order = sorted(range(len(cand)), key=lambda i: (-sc[i], i))
    rank_all = {i: r for r, i in enumerate(order, 1)}
    byf = defaultdict(list)
    for i in order:
        byf[cand[i]["path"]].append((i, cand[i]))
    out = []
    for path in sorted(byf):
        for i, f in byf[path][:PER_FILE]:
            out.append({"path": f["path"], "qname": f["qname"],
                        "s0_rank": f.get("s0_rank"),
                        "in_file_rank": f.get("in_file_rank"),
                        "bm25_rank_in_window": rank_all[i],
                        "bm25_score": round(float(sc[i]), 6)})
    out.sort(key=lambda x: x["bm25_rank_in_window"])
    return out


def run_one(iid):
    """只调第 1 次生成（拆分 + 规划），**不调第 2 次判断**。

    为什么可以省掉第 2 次：A2 的 actions=()，_run_ladder 里 pre_judge / post_judge
    都被跳过，读序 = [start_key] + eng.cands 兜底填充，与判断内容无关。
    零 API 验证 5/5 题：把 judge 桩换成全 responsible / 全 unknown / 全
    not_responsible 三种相反内容，read_keys 逐位相同。

    实现：caller 只放行第 1 次，第 2 次返回空 dict（不是异常，否则 report 不写）。
    """
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = s2e.S2eArm()

        n_real = {"n": 0}

        def c(prompt, max_tokens=400):
            if "start_symbol" in prompt and "## 已读函数体" not in prompt:
                from llm import call_json
                n_real["n"] += 1
                return call_json(prompt, max_tokens=max_tokens)
            return ({}, {})

        m.caller = c
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
        # **read_keys 是 (path, qname) 二元组，按二元组建集合**。
        # 不能只按 qname 匹配：同名函数可出现在多个文件，按名会多算。
        rk = {tuple(k) for k in (rep.get("read_keys") or [])}
        P = P0.Pool(iid).build(terms)
        try:
            sl = shortlist(P, terms, rk)
            n_func = len(P.functions)
            n_files = len(P.paths)
        finally:
            P.close()
        cons = []
        for x in (m.last_constraints or []):
            cons.append({"cid": getattr(x, "cid", None),
                         "trigger": getattr(x, "trigger", None),
                         "actual": getattr(x, "actual", None),
                         "expected": getattr(x, "expected", None),
                         "anchors": list(getattr(x, "anchors", []) or [])})
        led = w.ledger
        return {
            "iid": iid,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "gen_calls": int(getattr(m, "gen_calls", 0)),
            "gen_calls_real": n_real["n"],
            "judge_skipped": True,
            "plan_ok": bool(m.last_plan_ok),
            "n_constraints": len(cons),
            "constraints": cons,
            "read_keys": [list(k) for k in (rep.get("read_keys") or [])],
            "n_read": len(rep.get("read_keys") or []),
            "start_record": rep.get("start_record"),
            "n_anchor_rejected": rep.get("n_anchor_rejected"),
            "anchor_rejected": rep.get("anchor_rejected"),
            "shortlist": sl,
            "n_shortlist": len(sl),
            "n_functions": n_func,
            "n_files": n_files,
            "tokens": {"prompt": getattr(led, "gen_prompt_tokens", 0),
                       "output": getattr(led, "gen_output_tokens", 0)},
        }
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="firstread")
    ap.add_argument("--sleep-between", type=float, default=8.0)
    ap.add_argument("--max-tasks", type=int, default=None)
    ap.add_argument("--max-wall", type=float, default=None)
    ap.add_argument("--outdir", default=None)
    # resume 默认开：300 题要跑 1.5-2 小时，中途断了必须能续。
    ap.add_argument("--no-resume", dest="resume", action="store_false", default=True)
    a = ap.parse_args()

    ts = time.strftime("%Y%m%dT%H%M%S")
    out = Path(a.outdir) if a.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" / ("%s-s2a3-%s" % (ts, a.tag)))
    out.mkdir(parents=True, exist_ok=True)
    (out / "blocks").mkdir(exist_ok=True)

    lock = out / ".s2a3.lock"
    if lock.exists():
        old = lock.read_text().strip()
        p = int(old) if old.isdigit() else -1
        if p > 0 and pid_alive(p):
            print("[致命] 目录被 PID %d 占用：%s" % (p, out))
            return 3
        print("[提示] 接管陈旧锁 PID %d" % p)
    lock.write_text(str(os.getpid()))

    gold = E.load_gold(P0.lite_ids())
    # **题集 = Lite 300 全量**（不问 gold 有无，避免按结果选题）
    iids = sorted(gold)

    tp = out / "tasks.jsonl"
    done = set()
    if a.resume and tp.exists():
        # **只把成功的题算作已完成**。若把 fail:exc 也算进去，一次网络抖动就会
        # 让该题在后续所有续跑里被永久跳过，最终样本静默缺题——这是本项目
        # 反复出现的「测量失败伪装成数据」的同一类问题。
        for line in tp.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            iid = r.get("iid")
            if iid and r.get("n_read"):
                done.add(iid)
            elif iid and r.get("plan_ok") is False:
                # 规划真失败（不是异常）：这是**有效读数**，不重跑
                done.add(iid)
        print("  --resume：已有 %d 题有效记录，跳过" % len(done))

    print("=" * 78)
    print("S2a‴ 前置 A：A2 首轮读集合（1 次调用/题）")
    print("  题集 %s，共 %d 题；输出 %s" % (os.path.basename(str(P0.LITE)), len(iids), out))
    print("=" * 78, flush=True)

    t0 = time.time()
    n_new = 0
    with tp.open("a", encoding="utf-8") as f:
        for i, iid in enumerate(iids, 1):
            if iid in done:
                continue
            if a.max_tasks is not None and n_new >= a.max_tasks:
                print("  [分批] 已达 --max-tasks %d" % a.max_tasks)
                break
            if a.max_wall is not None and (time.time() - t0) >= a.max_wall:
                print("  [分批] 已达 --max-wall %.0fs" % a.max_wall)
                break
            t1 = time.time()
            try:
                r = run_one(iid)
            except Exception as e:
                r = {"iid": iid, "status": "fail:exc", "error": "%s: %s" % (type(e).__name__, e)}
            r["wall_s"] = round(time.time() - t1, 2)
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            if r.get("shortlist"):
                (out / "blocks" / ("%s.json" % iid.replace("/", "_"))).write_text(
                    json.dumps({"iid": iid, "shortlist": r["shortlist"]},
                               ensure_ascii=False, indent=1), encoding="utf-8")
            n_new += 1
            print("[%d/%d] %-34s cons=%s read=%s block=%s %5.1fs"
                  % (i, len(iids), iid, r.get("n_constraints"),
                     r.get("n_read"), r.get("n_shortlist"), r["wall_s"]), flush=True)
            if a.sleep_between > 0:
                time.sleep(a.sleep_between)

    print()
    print("新增 %d 题；累计 %d 行" % (n_new, len(tp.read_text(encoding='utf-8').splitlines())))
    print("-> %s" % out)


main()
