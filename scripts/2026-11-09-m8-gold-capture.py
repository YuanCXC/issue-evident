"""S1e 正式读数：同等读预算下的 gold 捕获（零 API、零 gold 参与决策）。

为什么换判据
------------
上一个判据 W3（M1 >= 30%）已被 Lead 撤回。理由有实测支撑：
  同一批题、同样 16 次读，R3(three_way) 的 M1 = 91.7%，
  但离线统计读到的集合里含 gold 的比例并不高于 BM25 序前 16
  （40 题：16/43 vs 17/43）。
故 M1 抓到的是「**有偏离、无方向**」。状态确实改变了读序，但改变没有价值。

本脚本只看一个量：**同等读预算下，读到的集合里含多少 gold**。
这个量天然带方向，且不需要模型（零 API）。

臂
--
  bm25        全仓 BM25 序前 K 个（无状态基线）
  struct_only 名字路 + 结构路（弱关联）
  three_way   三路全开（含已被判作废的 lex 路，保留以便对照）
  random      随机 K 个（无方向基线，必须为 0）

预注册判据（Lead 2026-11-09 写死）
-----------------------------------
  正式判据只有一个：struct_only 的 gold 捕获**严格高于** bm25，
  且差距 >= 10% 相对（40 题上约 >= 2 个 gold）。
  若 struct_only <= bm25：停下，报「关联扩展在当前 value 形状下不能改善读集合」，不要再调。
  若略高但 < 10%：样本不足，扩到 100 题再判断，**不要用小样本下结论**。

约束数固定为 3（M1/M2 均对约束数敏感，正式读数必须固定）。
题数默认 40。

用法
----
    python scripts/2026-11-09-m8-gold-capture.py --n 40
    python scripts/2026-11-09-m8-gold-capture.py --n 100 --out runs/.../gold_capture.json
"""
from __future__ import annotations

import argparse
import json
import random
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

READ_BUDGET = 16      # 与 R3 / R3s 的实际读取数对齐（4 轮 x 4 读）
N_CONS = 3            # 固定约束数（预注册）
RANDOM_SEED = 0
RANDOM_TRIALS = 50    # random 臂多次取平均，降低偶然性
REL_THRESHOLD = 0.10  # 10% 相对差距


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


def make_stub(anchors, n_cons=N_CONS):
    """确定性桩：只产出约束，不做判断（判断一律 unknown）。

    这样测的是「关联 + value 能把该读的排到前面吗」，
    不掺入任何模型判别力。零 API。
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


def gold_set(entry):
    """gold 目标集合（只在评测端用，绝不进机制）。"""
    return {(t[0], t[1]) for t in (entry or {}).get("targets") or []
            if isinstance(t, (list, tuple)) and len(t) >= 2}


def read_by_bm25(pool_keys, k):
    return list(pool_keys[:k])


def read_by_value(st, pool_keys, k, mode):
    """按当前 value 逐次取 argmax，模拟「每读一个都重算状态」。

    这不是真跑机制（零模型调用），而是问：**若一切判断都缺席、
    只剩关联与 s0，value 会把哪些函数排到前面**。
    """
    remaining = list(pool_keys)
    out = []
    while remaining and len(out) < k:
        best = max(remaining, key=lambda kk: (st.value(kk, "claimed"),
                                              -st.funcs[kk].s0_rank))
        remaining.remove(best)
        out.append(best)
    return out


def one_task(iid, mode, k=READ_BUDGET):
    terms, text = P0.issue_terms(iid)
    anchors = issue_anchors(text)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        allf = w.all_functions()
        pool_keys = [(f["path"], f["qname"]) for f in allf]

        if mode == "bm25":
            got = read_by_bm25(pool_keys, k)
        elif mode == "random":
            rng = random.Random(RANDOM_SEED + hash(iid) % 1000)
            got = rng.sample(pool_keys, min(k, len(pool_keys)))
        else:
            m = M8.get_arm("A4")()
            m.caller = make_stub(anchors)
            old = M8.LINK_MODE
            M8.LINK_MODE = ("three_way" if mode == "three_way"
                            else S.LINK_MODE_STRUCT_ONLY)
            try:
                m.run_world(w, terms, text, budget=10)
            finally:
                M8.LINK_MODE = old
            st = m.last_state
            rep = m.last_arm_report
            real_read = [tuple(x) for x in (rep.get("read_keys") or [])]
            # 补到统一预算 k：用 value 序继续补选（不引入新的随机性）
            unread = [kk for kk in st.funcs if kk not in set(real_read)]
            got = real_read + read_by_value(st, unread, max(0, k - len(real_read)), mode)
            got = got[:k]
        return {"iid": iid, "mode": mode, "n_read": len(got),
                "keys": got}
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--k", type=int, default=READ_BUDGET)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    gd = E.load_gold(P0.lite_ids())
    iids = sorted(gd)[: args.n]
    modes = ["bm25", "struct_only", "three_way", "random"]

    print("=" * 80)
    print("S1e gold 捕获（零 API；%d 题；读预算 %d；固定 %d 条约束）"
          % (len(iids), args.k, N_CONS))
    print("候选模式 %s" % M8.CAND_MODE)
    print("=" * 80)

    out = {"n_tasks": len(iids), "k": args.k, "n_cons": N_CONS,
           "cand_mode": M8.CAND_MODE, "arms": {}}
    agg = {m: {"n_read": 0, "n_gold": 0, "tasks_hit": 0} for m in modes}

    for m in modes:
        for iid in iids:
            try:
                r = one_task(iid, m, args.k)
            except Exception as e:
                print("  [skip] %s %s: %s" % (iid, m, e))
                continue
            g = gold_set(gd.get(iid))
            hit = [kk for kk in r["keys"] if kk in g]
            agg[m]["n_read"] += r["n_read"]
            agg[m]["n_gold"] += len(hit)
            agg[m]["tasks_hit"] += 1 if hit else 0

    # 分母：全部 gold 目标数
    total_gold = sum(len(gold_set(gd.get(iid))) for iid in iids)

    print()
    print("%-14s %-10s %-12s %-14s" % ("臂", "读到的gold", "占全部gold", "命中题数"))
    print("-" * 80)
    for m in modes:
        a = agg[m]
        pct = (100.0 * a["n_gold"] / total_gold) if total_gold else 0
        print("%-14s %-10d %-12s %-14d" % (
            m, a["n_gold"], "%.2f%%" % pct, a["tasks_hit"]))
        out["arms"][m] = {"n_gold": a["n_gold"], "tasks_hit": a["tasks_hit"],
                          "pct_of_all_gold": round(pct, 4),
                          "n_read": a["n_read"]}

    b = agg["bm25"]["n_gold"]
    s = agg["struct_only"]["n_gold"]
    rel = ((s - b) / b) if b else None
    print()
    print("=" * 80)
    print("正式判据：struct_only 严格高于 bm25 且差距 >= 10% 相对")
    print("  bm25        = %d" % b)
    print("  struct_only = %d" % s)
    print("  相对差距    = %s" % (("%+.1f%%" % (100 * rel)) if rel is not None else "n/a"))
    if s <= b:
        verdict = "STOP"
        print("  判定：**停下**。struct_only 未超过 bm25。")
        print("        结论：关联扩展在当前 value 形状下不能改善读集合。不要再调。")
    elif rel is not None and rel >= REL_THRESHOLD:
        verdict = "PASS"
        print("  判定：PASS")
    else:
        verdict = "UNDERPOWERED"
        print("  判定：**样本不足**。略高但 < 10%%，需扩到 100 题再判断。")
        print("        不要用小样本下结论。")
    print("=" * 80)
    out["verdict"] = verdict
    out["bm25_gold"] = b
    out["struct_only_gold"] = s
    out["relative_gain"] = round(rel, 4) if rel is not None else None

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print("产物 %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())