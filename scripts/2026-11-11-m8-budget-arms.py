# -*- coding: utf-8 -*-
"""预算对照实验：K=6 / 8 / 15，验证「系统补齐策略」在真实闭环中是否成立。

## 为什么要做

§4.21 零调用测量：A2 的读序 = [模型选的 start] + [系统补齐 5 个]；
「模型 start vs 无模型 start」McNemar p=1.0000 —— 模型那次选择贡献为零。

但零调用口径有个未验证的假设：读到的函数体不会改变后续选择。真实闭环里
函数体会被喂给模型，模型可能改变行为。本实验检验该假设。

## 关键设计（2026-11-11 修正）

**不重建读序，直接用 A2 的真实代码路径跑。**
早期版本按「同文件优先」或「窗口序」手工重建，与真实 A2 只在 2/8、22/25 上
一致——那会让实验测到我自己构造的序。现改为：桩住第 1 次调用（返回首轮记录里
已存在的 start），其余完全走 M8A2 的真实代码。实测 12/12 精确复现 read_keys。

## 四臂

  A6   budget=6，模型桩（复用真实 start）
  A8   budget=8，模型桩
  A15  budget=15，模型桩
  B15  budget=15，**强迫 start 为系统最优**（不给模型任何输入）

每臂只用 1 次真实模型调用（A 臂）；B15 用 0 次。
所有臂记录 n_model_pick / n_system_fill，缺失即作废（P-4）。

## 判据（运行前写死）

  P-1  gold 召回单调不减（A6 ≤ A8 ≤ A15），否则判测量故障
  P-2  A15 − B15 ≤ 3pp（模型 start 无独立贡献），否则改判「模型有贡献」
  P-3  A15 − A6 ≥ +8pp（与零调用预测 +11.45pp 同向），否则判「闭环破坏系统优势」
  P-4  每题必须记录 model_pick / system_fill 计数

用法：
  python scripts/2026-11-11-m8-budget-arms.py --out <dir> --max-tasks 20
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E          # noqa: E402
import pool as P0             # noqa: E402
import p1_access as P1        # noqa: E402
import m8_constraint_adaptive as M8   # noqa: E402


def _stub_caller(start, real_call=None, issue_text=""):
    """第 1 次调用返回指定 start；第 2 次返回空 dict。

    real_call 为 None 时纯桩（0 次 API）；否则桩里也真调一次模型，
    但**把 start_symbol 覆盖成 start**，这样读序仍可复现，
    同时能拿到真实约束（供后续判断用）。
    """
    def caller(prompt, max_tokens=700):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            obj = None
            usage = {}
            if real_call is not None:
                obj, usage = real_call(prompt, max_tokens=max_tokens)
            # **格式必须按实际 prompt 走**：候选行形如
            #   [S1] path=astropy/modeling/separable.py | symbol=separability_matrix | lines=66-102 | ...
            # 早期版本用 ("symbol=%s" % start[1]) 匹配，但实际字段是
            # "symbol=xxx | lines=..."，symbol= 后紧跟 " |" 而不是 ")"——
            # 匹配恒失败，start_symbol 永远落到 S1，read_keys 恒为空。
            sid = None
            for ln in prompt.split("\n"):
                ln = ln.strip()
                if not ln.startswith("["):
                    continue
                try:
                    cand = ln[1:ln.index("]")]
                except ValueError:
                    continue
                if ("| symbol=%s |" % start[1]) in ln and ("path=%s " % start[0]) in ln:
                    sid = cand
                    break
            base = obj if isinstance(obj, dict) else {}
            out = dict(base)
            out["start_symbol"] = sid or "S1"
            # **constraints 不能为空**：parse_constraints 要求 2-5 条且 anchor
            # 必须逐字出现在 issue 里。空列表会让 plan_ok=False，
            # 整题 read_keys 变成 None —— 那不是「预算无效」，是桩造出的假故障。
            if not out.get("constraints"):
                # 从 issue 原文里取一个真实出现的标识符当 anchor
                import re as _re
                toks = [t for t in _re.findall(r"[A-Za-z_][A-Za-z0-9_.]{2,}", issue_text)][:6]
                anchor = toks[0] if toks else "x"
                out["constraints"] = [
                    {"cid": "C1", "trigger": "trigger1", "actual": "actual1",
                     "expected": "expected1", "anchors": [anchor],
                     "source_span": anchor},
                    {"cid": "C2", "trigger": "trigger2", "actual": "actual2",
                     "expected": "expected2", "anchors": [anchor],
                     "source_span": anchor},
                ]
            return (out, usage)
        return ({}, {})
    return caller


def run_one(iid, budget, use_real_llm, forced_start=None):
    """跑一题，返回记录。"""
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.M8A2()
        start = forced_start
        if start is None:
            # 纯桩：用窗口序第 1 个（不用模型）。仅 B15 走这条。
            allf = w.all_functions()
            start = (allf[0]["path"], allf[0]["qname"])
        real_call = None
        if use_real_llm:
            from llm import call_json
            real_call = lambda p, max_tokens=700: call_json(p, max_tokens=max_tokens)
        m.caller = _stub_caller(start, real_call=real_call, issue_text=text)
        m.run_world(w, terms, text, budget=budget)
        rep = m.last_arm_report or {}
        rk = [tuple(k) for k in (rep.get("read_keys") or [])][:budget]
        cons = []
        for c in (m.last_constraints or []):
            cons.append({"cid": getattr(c, "cid", None),
                         "trigger": getattr(c, "trigger", None),
                         "actual": getattr(c, "actual", None),
                         "expected": getattr(c, "expected", None),
                         "anchors": list(getattr(c, "anchors") or [])})
        return {
            "iid": iid, "budget": budget, "status": "ok",
            "gen_calls_real": int(getattr(m, "gen_calls", 0)) if use_real_llm else 0,
            "start": list(start),
            "n_model_pick": 1 if use_real_llm else 0,
            "n_system_fill": max(0, len(rk) - (1 if use_real_llm else 0)),
            "read_keys": [list(x) for x in rk],
            "n_read": len(rk),
            "n_constraints": len(cons),
            "constraints": cons,
        }
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--firstread",
                    default="runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-tasks", type=int, default=20)
    ap.add_argument("--budgets", default="6,8,15")
    ap.add_argument("--llm", action="store_true", help="是否真调模型（拿真实约束）")
    ap.add_argument("--sleep", type=float, default=6.0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jl = out / "tasks.jsonl"

    gold = E.load_gold(P0.lite_ids())
    fr_path = Path(a.firstread) / "tasks.jsonl"
    fr = [json.loads(l) for l in fr_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    items = [r for r in fr
             if r.get("n_read") and (gold.get(r["iid"]) or {}).get("targets")]
    items = items[: a.max_tasks]
    budgets = [int(x) for x in a.budgets.split(",") if x.strip()]
    print("题数 %d；预算 %s；真调模型 %s" % (len(items), budgets, a.llm), flush=True)

    fh = jl.open("w", encoding="utf-8")
    try:
        for i, rec in enumerate(items, 1):
            iid = rec["iid"]
            real_start = tuple(rec["read_keys"][0])
            tg = {tuple(t) for t in (gold.get(iid) or {}).get("targets", [])}
            for b in budgets:
                r = run_one(iid, b, use_real_llm=a.llm, forced_start=real_start)
                rk = {tuple(x) for x in r["read_keys"]}
                r["n_gold"] = len(tg)
                r["n_hit"] = len(rk & tg)
                r["hit"] = [list(x) for x in (rk & tg)]
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                fh.flush()
                print("  %-42s K=%-3d hit=%d/%d sys=%d model=%d"
                      % (iid, b, r["n_hit"], r["n_gold"],
                         r["n_system_fill"], r["n_model_pick"]), flush=True)
            if a.llm and a.sleep:
                time.sleep(a.sleep)
            print("-- %d/%d --" % (i, len(items)), flush=True)
    finally:
        fh.close()
    print("\n完成：%s" % jl)


if __name__ == "__main__":
    main()
