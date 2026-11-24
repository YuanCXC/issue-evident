# -*- coding: utf-8 -*-
"""候选责任审计第二段：错误类型分布 + 两种窗口的独立损失。

第一段（2026-11-12-m8-candidate-responsibility-audit.py）已产出 300 题的分层
与 59 题的逐题深挖。本段不重跑检索，只消费那份产物，做两件第一段做不到的事：

  A 两种候选窗口的独立损失
     W1 = 文件级四路 RRF 前 15 个文件
     W2 = 生产实际用的窗口（全仓函数序里首现的 15 个文件，build_candidates 口径）
     两者不嵌套。必须把「各自丢了多少、重叠多少」拆开，否则会把
     窗口构造缺陷误记成检索缺陷。

  B 59 题的错误类型分布（互斥、可观测量判定，不给单题定制规则）
     每类对应「还需要哪种额外证据才能区分」，直接决定下一阶段的投入方向。

判定与分类规则在运行前写死，见下方 CRITERIA 常量。跑完不得改分类。
"""
import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

WINDOW = 15

CRITERIA = {
    "E1_near_miss": "gold 文件 s0 名次 in (15, 30]，即只差一点预算",
    "E2_struct_dilution": "gold 在至少一路单路检索里排进前 15，但融合后被推到 15 名外",
    "E3_lexical_shared": "gold 与 top1 的词项覆盖率之比 >= 0.5，词面无法区分",
    "E4_lexical_absent": "覆盖率之比 < 0.5，gold 词汇明显更弱",
    "E5_other": "不满足以上任何一条",
}
"""互斥分类，判定顺序写死为 E2 > E1 > E3 > E4 > E5。

**第一版顺序写错了（E1 在 E2 之前），导致 E2 恒为 0。** 实测有 3 题内容单路
已把 gold 排进前 15，但这 3 题的 s0 名次恰好都是 16/16/28，被 E1 先判走。
若不核对这一点，会得出「不存在融合稀释」的假结论。已改为 E2 优先。

为什么 E2 必须排第一：它是唯一「某一路已经找对了、被融合平均掉」的类型，
处理方式与其他类型完全不同（改融合，而不是加新证据）。
其余顺序：E1 是预算问题（扩窗即可）；E3 与 E4 才需要新信号，且方向相反——
E3 要求超出词面的判据，E4 说明词面里本来就有区分线索但没被用上。
"""


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="")
    args = ap.parse_args()

    base = Path(args.run) if args.run else (
        ROOT / "runs/early-probes/009-mechanism-library/20261112T1825-resp-audit")
    tasks = [json.loads(l) for l in (base / "tasks.jsonl").open(encoding="utf-8")]
    deep = [json.loads(l) for l in (base / "deep.jsonl").open(encoding="utf-8")]
    deep_by = {d["iid"]: d for d in deep}

    # ---------------- A 两种窗口的独立损失 ----------------
    # tasks.jsonl 已含每题：gold_in_s0_win（W1 命中）与 gold_in_win（W2 命中）
    w1_hit = [t for t in tasks if t["gold_in_s0_win"]]
    w2_hit = [t for t in tasks if t["gold_in_win"]]
    both_miss = [t for t in tasks if not t["gold_in_s0_win"] and not t["gold_in_win"]]
    only_w1 = [t for t in tasks if t["gold_in_s0_win"] and not t["gold_in_win"]]
    only_w2 = [t for t in tasks if not t["gold_in_s0_win"] and t["gold_in_win"]]

    win = {
        "n_tasks": len(tasks),
        "W1_hit": len(w1_hit), "W1_miss": len(tasks) - len(w1_hit),
        "W2_hit": len(w2_hit), "W2_miss": len(tasks) - len(w2_hit),
        "both_hit": len([t for t in tasks if t["gold_in_s0_win"] and t["gold_in_win"]]),
        "both_miss": len(both_miss),
        "only_W1_hit(W2_loses)": len(only_w1),
        "only_W2_hit(W1_misses)": len(only_w2),
        "oracle_union_hit": len([t for t in tasks
                                 if t["gold_in_s0_win"] or t["gold_in_win"]]),
    }
    # oracle 并集：两个窗口合起来能覆盖多少（判断是否该做并集而非二选一）
    print("=== A 两种候选窗口 ===")
    for k, v in win.items():
        print("  %-24s %s" % (k, v))

    # 只把「W1 命中但 W2 丢」的题按仓库拆开，看是不是集中在少数仓库
    repo_of = lambda iid: iid.split("__")[0]
    lost = Counter(repo_of(t["iid"]) for t in only_w1)
    gain = Counter(repo_of(t["iid"]) for t in only_w2)
    win["lose_by_repo"] = dict(lost)
    win["gain_by_repo"] = dict(gain)
    print("  W2 相对 W1 丢掉的题按仓库：%s" % dict(lost))
    print("  W2 相对 W1 多命中的题按仓库：%s" % dict(gain))

    # ---------------- B 错误类型分布 ----------------
    cls = Counter()
    rows = []
    for d in deep:
        iid = d["iid"]
        r = d["s0_rank_gold"]
        route_hit = None
        # 从第一段的 route 明细无法逐题取，这里用 top1/gold 名次关系判定
        # E2 需要逐路名次，第一段的 deep.jsonl 已含 content_rank_gold
        content_or_better = d["content_rank_gold"] is not None and d["content_rank_gold"] <= WINDOW
        same_cov = jaccard([], [])  # 占位，下方按词覆盖率判

        if content_or_better:
            kind = "E2_struct_dilution"
        elif r is not None and WINDOW < r <= 30:
            kind = "E1_near_miss"
        else:
            # E3 / E4 用词项覆盖率的比值近似：两者接近说明词面分不开
            ct, cg = d["coverage_top1"], d["coverage_gold"]
            lo, hi = min(ct, cg), max(ct, cg)
            ratio = (lo / hi) if hi > 0 else 1.0
            kind = "E3_lexical_shared" if ratio >= 0.5 else "E4_lexical_absent"
        cls[kind] += 1
        rows.append({"iid": iid, "type": kind, "s0_rank_gold": r,
                     "content_rank_gold": d["content_rank_gold"],
                     "coverage_top1": round(d["coverage_top1"], 4),
                     "coverage_gold": round(d["coverage_gold"], 4),
                     "tok_top1": d["tok_top1"], "tok_gold": d["tok_gold"],
                     "top1": d["top1"], "gold": d["gold"]})

    print()
    print("=== B 59 题错误类型分布（互斥）===")
    tot = sum(cls.values()) or 1
    for k in ("E2_struct_dilution", "E1_near_miss", "E3_lexical_shared",
              "E4_lexical_absent", "E5_other"):
        v = cls.get(k, 0)
        print("  %-20s %3d  %5.1f%%   %s" % (k, v, 100.0 * v / tot, CRITERIA.get(k, "")))

    print()
    print("  各类的文件规模中位（top1 / gold）与覆盖率中位：")
    for k in ("E2_struct_dilution", "E1_near_miss", "E3_lexical_shared", "E4_lexical_absent"):
        xs = [r for r in rows if r["type"] == k]
        if not xs:
            continue
        print("    %-20s n=%2d  tok %5s/%-5s  cov %.3f/%.3f  s0名次中位 %s" % (
            k, len(xs), med([x["tok_top1"] for x in xs]), med([x["tok_gold"] for x in xs]),
            med([x["coverage_top1"] for x in xs]), med([x["coverage_gold"] for x in xs]),
            med([x["s0_rank_gold"] for x in xs])))

    # 每类对应「还缺哪种证据」
    need = {
        "E1_near_miss": "扩预算即可，不需要新证据",
        "E2_struct_dilution": "改融合（某一路已经把 gold 排进前 15，被平均掉）",
        "E3_lexical_shared": "需要超出词面的判据（结构/执行/模型语义）",
        "E4_lexical_absent": "词面本可区分却失败，需查是否被长度或词频项压掉",
        "E5_other": "未归类",
    }
    print()
    print("  各类需要的额外证据：")
    for k in ("E2_struct_dilution", "E1_near_miss", "E3_lexical_shared", "E4_lexical_absent"):
        print("    %-20s %s" % (k, need[k]))

    out = {"window": win, "error_types": dict(cls), "criteria": CRITERIA,
           "need": need, "rows": rows}
    op = base / "audit2.json"
    op.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("产物：%s" % op)
    return 0


if __name__ == "__main__":
    sys.exit(main())