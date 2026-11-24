# -*- coding: utf-8 -*-
"""双顺序一致性门控分析：只用已有辨别实验记录，零新增模型调用。

回答用户指定的问题
------------------
1. 只保留**顺序稳定**的候选对时，正确率是多少？
2. 保留了多少候选对（覆盖率）？
3. 在稳定判断中，错误选择是否仍然频繁出现？
4. 232 次计划调用与 228 条有效记录差在哪？（先说清分母）

为什么先做这一步
----------------
用户的判断：现有结果已足以先做一致性分析，**没必要在还不知道稳定判断能否
提供有效增益时继续试提示词**。故本脚本不调模型。

一致性怎么算（关键，不能直接比 "1"/"2"）
--------------------------------------
正向：选「候选 1」= 真 A(干扰)；选「候选 2」= 真 B(目标)
反向：选「候选 1」= 真 B(目标)；选「候选 2」= 真 A(干扰)

必须先把方向内的位置选择**映射回真实实体**，再看两个方向是否指向同一个实体。
直接比 "1" 和 "1" 会把位置偏置误算成低一致性。

门控语义（用户指定）
--------------------
  一致  -> 保留判断，继续检查证据是否真正支持结论
  不一致 -> 不执行剪枝，回退到静态检索顺序

故「不一致」不是错误，是**弃权**。评价指标必须分开：
  覆盖率   = 一致对数 / 有两个方向有效结果的对数   （能保留多少决策）
  条件准确率 = 一致对里判对的比例                  （保留下来的是否可信）

**覆盖率低时条件准确率再高也不能用**——用户已明确这一点。
"""
import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

RUN = ROOT / "runs/early-probes/009-mechanism-library/20261112T192754-resp-discriminate"

# 用户指定的门控门槛：覆盖率与条件准确率都要达到才有资格进主流程。
MIN_COVERAGE = 0.60
"""超过这个比例的对必须能形成稳定判断，否则门控等于大面积弃权。"""

MIN_COND_ACC = 0.70
"""稳定判断里的条件准确率至少要达到这个水平，否则「稳定」只是稳定地错。"""


def binom_two_sided(k, n, p=0.5):
    """精确二项检验（双侧）。不引入新依赖。"""
    if n == 0:
        return 1.0
    def lc(nn, kk):
        return math.lgamma(nn + 1) - math.lgamma(kk + 1) - math.lgamma(nn - kk + 1)
    pk = math.exp(lc(n, k) + k * math.log(p) + (n - k) * math.log(1 - p))
    tot = 0.0
    for i in range(n + 1):
        pi = math.exp(lc(n, i) + i * math.log(p) + (n - i) * math.log(1 - p))
        if pi <= pk * (1 + 1e-9):
            tot += pi
    return min(1.0, tot)


def side_of(direction, choice):
    """把方向内的位置选择映射回真实实体 a / b。"""
    if direction == "fwd":
        return "a" if choice == "1" else "b"
    return "b" if choice == "1" else "a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=str(RUN))
    args = ap.parse_args()
    d = Path(args.run)

    recs = [json.loads(l) for l in (d / "pairs.jsonl").open(encoding="utf-8")]
    n_planned = len(recs)
    invalid = [r for r in recs if not r["valid"]]
    valid = [r for r in recs if r["valid"]]

    print("=== 0. 分母先说清（用户要求）===")
    print("  计划调用        %d" % n_planned)
    print("  有效记录        %d" % len(valid))
    print("  无效记录        %d" % len(invalid))
    for r in invalid:
        print("    - %-28s %s rep%d  reason=%s" % (
            r["pid"], r["direction"], r["rep"], r.get("invalid_reason")))
    # 无效记录的影响：它们是否让某个对缺了一个方向
    dirs = defaultdict(set)
    for r in valid:
        dirs[r["pid"]].add(r["direction"])
    one_sided = sorted(k for k, v in dirs.items() if len(v) < 2)
    print("  只有单向有效结果的对  %d 对：%s" % (len(one_sided), one_sided))
    print("  **这些对不参与一致性计算（需要两个方向都在），"
          "但计入「弃权」，故不会虚高覆盖率。**")

    # ---------------- 1. 按重复取多数，映射回实体 ----------------
    by = defaultdict(lambda: defaultdict(list))
    for r in valid:
        by[r["pid"]][r["direction"]].append(side_of(r["direction"], r["choice"]))

    maj = {}
    for pid, dv in by.items():
        m = {}
        for dirn, lst in dv.items():
            m[dirn] = Counter(lst).most_common(1)[0][0]
        maj[pid] = m

    both = {k: v for k, v in maj.items() if len(v) == 2}
    consistent = [k for k, v in both.items() if v["fwd"] == v["rev"]]
    inconsistent = [k for k, v in both.items() if v["fwd"] != v["rev"]]

    # truth 恒为 b（构造上真实目标固定在 b 位）
    cond_correct = [k for k in consistent if both[k]["fwd"] == "b"]

    n_both = len(both)
    cov = len(consistent) / n_both if n_both else 0.0
    cond_acc = len(cond_correct) / len(consistent) if consistent else 0.0

    print()
    print("=== 1. 双顺序一致性门控（按重复取多数）===")
    print("  有双向有效结果的对   %d" % n_both)
    print("  顺序一致（保留判断）  %d" % len(consistent))
    print("  顺序不一致（弃权）    %d" % len(inconsistent))
    print("  **覆盖率**            %.4f  (%d/%d)" % (cov, len(consistent), n_both))
    print("  **条件准确率**        %.4f  (%d/%d)" % (
        cond_acc, len(cond_correct), len(consistent)))
    print("  条件准确率二项 p      %.4f" % binom_two_sided(len(cond_correct), len(consistent)))

    # 不一致组里判对的比例（说明弃权掉的不是随机的一半）
    inc_correct = [k for k in inconsistent if both[k]["fwd"] == "b"]
    print("  参考：不一致组判对比例 %.4f (%d/%d)" % (
        len(inc_correct) / len(inconsistent) if inconsistent else 0.0,
        len(inc_correct), len(inconsistent)))

    # **关键对照：一致组与不一致组的条件准确率是否真的有差别。**
    # 如果不一致组的准确率与一致组相当，那么门控筛掉的不是「不可信判断」，
    # 只是随机的另一半——那样门控除了降低覆盖率之外毫无作用。
    inc_correct_n = len(inc_correct)
    inc_acc = inc_correct_n / len(inconsistent) if inconsistent else 0.0
    print()
    print("=== 1b. 门控是否真的筛出了「不可信」判断 ===")
    print("  一致组   准确率 %.4f (%d/%d)" % (cond_acc, len(cond_correct), len(consistent)))
    print("  不一致组 准确率 %.4f (%d/%d)" % (inc_acc, inc_correct_n, len(inconsistent)))
    delta = cond_acc - inc_acc
    print("  差值     %+.4f" % delta)
    print("  **判读**：差值接近 0 说明门控筛掉的不是错误判断，而是随机的一半；")
    print("  差值显著为正才说明一致性本身携带信息。")

    # ---------------- 2. 逐次（不取多数）口径，作为敏感性 ----------------
    per = defaultdict(lambda: defaultdict(list))
    for r in valid:
        per[r["pid"]][r["direction"]].append((side_of(r["direction"], r["choice"]),
                                              r["correct"]))
    # 严格口径：同一对的两方向、每一组重复都必须一致
    strict_ok, strict_n = [], 0
    for pid, dv in per.items():
        if len(dv) < 2:
            continue
        strict_n += 1
        sides = {d2: set(s for s, _ in lst) for d2, lst in dv.items()}
        if all(len(v) == 1 for v in sides.values()) and \
           list(sides["fwd"])[0] == list(sides["rev"])[0]:
            strict_ok.append(pid)
    print()
    print("=== 2. 严格口径（每次重复都要一致）===")
    print("  可判定对 %d，严格一致 %d，覆盖率 %.4f" % (
        strict_n, len(strict_ok), len(strict_ok) / strict_n if strict_n else 0.0))
    # per[pid][dir] 里每个元素已经是 (side, correct) 元组，取 side 即可。
    s_ok = [p for p in strict_ok
            if all(side == "b" for side, _c in per[p]["fwd"])]
    print("  条件准确率 %.4f (%d/%d)" % (
        len(s_ok) / len(strict_ok) if strict_ok else 0.0, len(s_ok), len(strict_ok)))

    # ---------------- 3. 分层 ----------------
    strata = defaultdict(lambda: {"n": 0, "cons": 0, "ok": 0})
    for p in both:
        st = next(r["stratum"] for r in recs if r["pid"] == p)
        strata[st]["n"] += 1
        if p in consistent:
            strata[st]["cons"] += 1
            strata[st]["ok"] += p in cond_correct
    print()
    print("=== 3. 按错误类型分层 ===")
    for st, v in sorted(strata.items()):
        print("  %-22s 可判定 %2d  一致 %2d (cov %.3f)  条件准确 %s" % (
            st, v["n"], v["cons"], v["cons"] / v["n"] if v["n"] else 0.0,
            ("%.4f (%d/%d)" % (v["ok"] / v["cons"], v["ok"], v["cons"])) if v["cons"] else "n/a"))

    # ---------------- 4. 按视图分层 ----------------
    views = defaultdict(lambda: {"n": 0, "cons": 0, "ok": 0})
    for p in both:
        vw = next(r["view"] for r in recs if r["pid"] == p)
        views[vw]["n"] += 1
        if p in consistent:
            views[vw]["cons"] += 1
            views[vw]["ok"] += p in cond_correct
    print()
    print("=== 4. 按视图分层 ===")
    for vw, v in sorted(views.items()):
        print("  %-6s 可判定 %2d  一致 %2d (cov %.3f)  条件准确 %s" % (
            vw, v["n"], v["cons"], v["cons"] / v["n"] if v["n"] else 0.0,
            ("%.4f (%d/%d)" % (v["ok"] / v["cons"], v["ok"], v["cons"])) if v["cons"] else "n/a"))

    # ---------------- 5. 判定 ----------------
    print()
    print("=== 5. 判定（门槛运行前写死）===")
    c1 = cov >= MIN_COVERAGE
    c2 = cond_acc >= MIN_COND_ACC and binom_two_sided(len(cond_correct), len(consistent)) < 0.05
    print("  G-1 覆盖率 >= %.2f          %s（实测 %.4f）" % (
        MIN_COVERAGE, "PASS" if c1 else "FAIL", cov))
    print("  G-2 条件准确率显著 > 0.5    %s（实测 %.4f, p=%.4f）" % (
        "PASS" if c2 else "FAIL", cond_acc,
        binom_two_sided(len(cond_correct), len(consistent))))
    print()
    if c1 and c2:
        print("  判定：一致性门控**可用**。可作为「值得改变检查顺序」的依据。")
    elif c2 and not c1:
        print("  判定：**不可作为常规动作**。条件准确率够，但覆盖率 %.1f%% 太低——"
              "门控会大面积弃权，撑不起实际定位。" % (100 * cov))
    elif c1 and not c2:
        print("  判定：**不可用**。覆盖率够但稳定判断里错得太多，「稳定」只是稳定地错。")
    else:
        print("  判定：**不可用**。覆盖率与条件准确率都不达标。")

    out = {
        "n_planned": n_planned,
        "n_valid": len(valid),
        "n_invalid": len(invalid),
        "invalid_detail": [{"pid": r["pid"], "direction": r["direction"],
                            "rep": r["rep"], "reason": r.get("invalid_reason")}
                           for r in invalid],
        "one_sided_pairs": one_sided,
        "gate_vs_inconsistent": {
            "consistent_accuracy": round(cond_acc, 4),
            "inconsistent_accuracy": round(inc_acc, 4),
            "delta": round(delta, 4),
        },
        "gate": {
            "n_both": n_both, "n_consistent": len(consistent),
            "n_inconsistent": len(inconsistent),
            "coverage": round(cov, 4),
            "cond_correct": len(cond_correct),
            "cond_accuracy": round(cond_acc, 4),
            "cond_p": round(binom_two_sided(len(cond_correct), len(consistent)), 6),
            "inconsistent_correct_rate": round(
                len(inc_correct) / len(inconsistent) if inconsistent else 0.0, 4),
        },
        "strict": {"n": strict_n, "n_consistent": len(strict_ok),
                   "coverage": round(len(strict_ok) / strict_n if strict_n else 0.0, 4),
                   "cond_accuracy": round(len(s_ok) / len(strict_ok) if strict_ok else 0.0, 4)},
        "by_stratum": {k: dict(v) for k, v in strata.items()},
        "by_view": {k: dict(v) for k, v in views.items()},
        "thresholds": {"MIN_COVERAGE": MIN_COVERAGE, "MIN_COND_ACC": MIN_COND_ACC},
        "verdict": ("usable" if (c1 and c2) else
                    ("coverage_fail" if c2 else ("accuracy_fail" if c1 else "both_fail"))),
    }
    op = d / "consistency_gate.json"
    op.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("产物：%s" % op)
    return 0


if __name__ == "__main__":
    sys.exit(main())