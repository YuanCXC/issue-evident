"""M8 停滞率探针：真实运行前的**准入门槛**检验（零 API 调用、零 gold、不写 runs）。

为什么需要它
------------
R3 多轮臂在旧语义下从第 2 轮起停滞（round_stalled=True），读序退回 BM25 兜底，
与 R3s 重合。Lead 复核后判定根因是**状态键语义错误**而不是候选稀疏：
旧 support = 「约束在此处适用」被当成「约束已解决」，于是找到第一个适用位置就停止搜索。

v2 已把 verdict 改为 responsible / not_responsible。本探针就是检验这次修订是否生效。

四条门槛（Lead 2026-11-09 裁定，**四条全过才允许进真实运行**）
------------------------------------------------------------
  G1  stall_rate（停滞轮次 / 总轮次）                    <= 20%
  G2  至少 n_rounds-1 轮有动作的题占比                   >= 50%
  G3  R3 与 R3s 分叉 >= 2 轮的题占比                     >= 30%
  G4  unresolved 非空的轮次占比                          >= 60%  专测「约束不过早退休」

两种桩（协议 §7 第 6 项）
------------------------
  sparse  responsible 稀少（模拟模型判不准：几乎都判 not_responsible/unknown）
  dense   responsible 合理（模拟模型判得准：每题 1-2 个函数被判 responsible）
只测 dense 会掩盖「模型判别力不足导致停滞」这条风险，故两种都跑、分别报数。

用法
----
    python scripts/2026-11-09-m8-stall-probe.py [--n 12]
"""
from __future__ import annotations

import argparse
import json
import re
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


def issue_anchors(text, k=4):
    """从 issue 抽锚点。只用 issue 原文，不碰 gold、不碰 patch。"""
    toks = [w.strip(".,;:`'\"()[]") for w in text.split()]
    cands = [w for w in toks if len(w) > 6 and (("_" in w) or w[:1].islower())]
    seen, out = set(), []
    for c in cands:
        if c in seen:
            continue
        seen.add(c)
        out.append(c)
        if len(out) >= k:
            break
    return out or ["main"]


def make_stub(anchors, mode, seed=0):
    """确定性桩：把「」当模型。零 API、可复现、两种判别力档位。

    mode="sparse"  responsible 极少（每题最多 1 个，且偏向首个被读函数）
    mode="dense"   responsible 合理（每题约 1/3 的被读函数）

    evidence 一律返回**函数体里真实存在的一行**，保证能过闸门——
    这样停滞就不是「证据核验失败」造成的，能把变量隔离干净。
    """
    state = {"n_judged": 0}

    def stub(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            # **必须产出 2-5 条约束，与真实提示要求一致。**
            # 我第一版只产 1 条，结果 G4 恒为 0：一条约束一旦被判 responsible，
            # unresolved 立刻永久为空，后面所有轮都退化成 BM25——那测的是
            # 「单约束题目」这个场景性质，不是「约束是否过早退休」。
            # 用多条约束才能让 v2 语义（not_responsible 不退休）真正可观测。
            cons = []
            for i, a in enumerate(anchors[:3]):
                cons.append({"cid": "C%d" % (i + 1), "trigger": "t%d" % i,
                             "actual": "a%d" % i,
                             "expected": "behaves like %s" % a,
                             "anchors": [a], "source_span": "s%d" % i})
            return ({"constraints": cons,
                     "start_symbol": "S1", "relation": "contain",
                     "edit_hypothesis": "h"}, {})
        fmap = dict(re.findall(r"\[(F\d+)\] path=\S+ symbol=(\S+)", prompt))
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        js = []
        fl = sorted(fmap.items())
        cl = sorted(cmap.items())
        for i, (fk, _qn) in enumerate(fl):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for j, (ck, _cid) in enumerate(cl):
                # sparse：几乎全判 not_responsible（模型判不准），
                #         只有**首个函数的首条约束**给 responsible
                # dense ：每 3 个函数里有 1 个对其**对应**约束负责，
                #         模拟模型判得准、且负责处分散在多处
                if not ev:
                    v = "unknown"
                elif mode == "sparse":
                    v = ("responsible" if (i == 0 and j == 0)
                         else "not_responsible")
                else:
                    v = ("responsible" if (i % 3 == 0 and j == 0)
                         else "not_responsible")
                js.append({"f": fk, "c": ck, "verdict": v, "evidence": ev})
            state["n_judged"] += 1
        return ({"judgments": js}, {})

    return stub


def run_arm(arm, iid, terms, text, stub):
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm(arm)()
        m.caller = stub
        m.run_world(w, terms, text, budget=10)
        return m.last_arm_report
    finally:
        w.close()


def probe(iids, mode):
    per = []
    for iid in iids:
        try:
            terms, text = P0.issue_terms(iid)
        except Exception as e:
            per.append({"iid": iid, "error": str(e)})
            continue
        anchors = issue_anchors(text)
        rec = {"iid": iid}
        try:
            r3 = run_arm("R3", iid, terms, text, make_stub(anchors, mode))
            r3s = run_arm("R3s", iid, terms, text, make_stub(anchors, mode))
        except Exception as e:
            per.append({"iid": iid, "error": "%s: %s" % (type(e).__name__, e)})
            continue
        rounds = r3["round_records"]
        n_rounds = len(rounds)
        n_stalled = sum(1 for r in rounds if r["round_stalled"])
        n_active = sum(1 for r in rounds if r["n_actions"] > 0)
        o3 = [tuple(k) for r in rounds for k in r["read_keys"]]
        o3s = [tuple(k) for r in r3s["round_records"] for k in r["read_keys"]]
        div_rounds = 0
        for a, b in zip(rounds, r3s["round_records"]):
            if [tuple(k) for k in a["read_keys"]] != [tuple(k) for k in b["read_keys"]]:
                div_rounds += 1
        n_unres_nonempty = sum(1 for r in rounds if r["unresolved_after"])
        rec.update({
            "n_rounds": n_rounds,
            "n_stalled": n_stalled,
            "n_active_rounds": n_active,
            "diverge_rounds": div_rounds,
            "n_unresolved_nonempty": n_unres_nonempty,
            "cand_mode": r3.get("cand_mode"),
            "n_candidates": r3.get("n_candidates"),
            "h1": r3.get("h1"),
            "stalled_round_ids": [r["round"] for r in rounds if r["round_stalled"]],
        })
        per.append(rec)
    return per


def summarize(per):
    ok = [r for r in per if "error" not in r]
    n = len(ok)
    if not n:
        return {"n": 0}
    tot_rounds = sum(r["n_rounds"] for r in ok)
    tot_stalled = sum(r["n_stalled"] for r in ok)
    tot_unres = sum(r["n_unresolved_nonempty"] for r in ok)
    need = max(1, M8.R_ROUNDS - 1)
    return {
        "n": n,
        "stall_rate": tot_stalled / tot_rounds if tot_rounds else None,
        "task_ge_rounds_minus_1_active":
            sum(1 for r in ok if r["n_active_rounds"] >= need) / n,
        "task_diverge_ge_2": sum(1 for r in ok if r["diverge_rounds"] >= 2) / n,
        "unres_nonempty_rate": tot_unres / tot_rounds if tot_rounds else None,
        "mean_candidates": sum((r["n_candidates"] or 0) for r in ok) / n,
    }


GATES = [
    ("G1 stall_rate <= 20%", "stall_rate", "le", 0.20),
    ("G2 至少 n_rounds-1 轮有动作的题 >= 50%",
     "task_ge_rounds_minus_1_active", "ge", 0.50),
    ("G3 R3/R3s 分叉 >= 2 轮的题 >= 30%", "task_diverge_ge_2", "ge", 0.30),
    ("G4 unresolved 非空的轮次 >= 60%", "unres_nonempty_rate", "ge", 0.60),
]


def check_gates(sm):
    out = []
    for label, key, op, thr in GATES:
        v = sm.get(key)
        if v is None:
            out.append({"gate": label, "value": None, "pass": False})
            continue
        ok = (v <= thr) if op == "le" else (v >= thr)
        out.append({"gate": label, "value": round(v, 4), "threshold": thr,
                    "pass": bool(ok)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: args.n]
    print("=" * 78)
    print("M8 停滞率探针（零 API 调用；候选 %s；%d 轮 x %d 读）"
          % (M8.CAND_MODE, M8.R_ROUNDS, M8.R_PER_ROUND))
    print("=" * 78)

    out = {"n_tasks": len(iids), "cand_mode": M8.CAND_MODE,
           "rounds": M8.R_ROUNDS, "per_round": M8.R_PER_ROUND, "modes": {}}
    all_pass = True
    for mode in ("sparse", "dense"):
        per = probe(iids, mode)
        sm = summarize(per)
        gates = check_gates(sm)
        out["modes"][mode] = {"summary": sm, "gates": gates, "per_task": per}
        print("\n===== 桩模式 %s =====" % mode)
        print("  题 %d  停滞率 %.1f%%  平均候选 %.0f" % (
            sm.get("n", 0), 100 * (sm.get("stall_rate") or 0),
            sm.get("mean_candidates") or 0))
        for g in gates:
            print("  [%s] %-42s 实测 %s" % (
                "PASS" if g["pass"] else "FAIL", g["gate"],
                g["value"] if g["value"] is not None else "n/a"))
            all_pass = all_pass and g["pass"]
        stall_tasks = [r["iid"] for r in per
                       if "error" not in r and r["n_stalled"] > 0]
        print("  有停滞轮次的题: %d/%d" % (len(stall_tasks), sm.get("n", 0)))

    print("\n" + "=" * 78)
    print("总判定：%s（四条门槛必须**两种桩都过**）" % (
        "允许进真实运行" if all_pass else "**不允许**进真实运行"))
    print("=" * 78)
    out["all_pass"] = all_pass

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print("产物 %s" % p)
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())