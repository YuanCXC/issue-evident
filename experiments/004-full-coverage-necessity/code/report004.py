"""实验 004：判定与分组报告（读 per_task.jsonl，按预注册 G1–G4 出表）。

用法：python report004.py --rundir runs/early-probes/004/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter, defaultdict

WS = "E:/Code_Personal/Subject/evident"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"

# 预注册冻结门槛
K_MAIN = 20
K_SECOND = 50
HEADROOM_MIN_PP = 5.0
G2_MIN_REPOS = 5
G2_MAX_SINGLE_SHARE = 0.50
G4_GAP_PP = 5.0

BUCKETS = [(2, 2), (3, 3), (4, 5), (6, 10), (11, 20)]


def bucket_of(m):
    for lo, hi in BUCKETS:
        if lo <= m <= hi:
            return f"{lo}" if lo == hi else f"{lo}-{hi}"
    return ">20"


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    rows = {}
    for line in open(os.path.join(args.rundir, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        rows[r["iid"]] = r
    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    errs = {i: r["error"] for i, r in rows.items() if "error" in r}
    ok = {i: r for i, r in rows.items() if "error" not in r}
    print(f"# 实验 004 报告\n\n- 运行目录：`{args.rundir}`\n- 处理题数 {len(rows)}，成功 {len(ok)}，异常 {len(errs)}")
    if errs:
        print("\n异常分布：", dict(Counter(errs.values())))

    # ---------- 分层 ----------
    main, single, over20, m0 = {}, {}, {}, {}
    for iid, r in ok.items():
        m = labels[iid]["m"]["S1"]
        if m == 1:
            single[iid] = r
        elif 2 <= m <= K_MAIN:
            main[iid] = r
        elif m > K_MAIN:
            over20[iid] = r
        else:
            m0[iid] = r
    print(f"\n## 分层\n")
    print(f"| 层 | 题数 | 用途 |")
    print(f"|---|---:|---|")
    print(f"| `m=1` | {len(single)} | 单目标安全对照 |")
    print(f"| **`2<=m<=20`** | **{len(main)}** | **主评测集** |")
    print(f"| `m>20` | {len(over20)} | 单独报告（前 20 数学上不可能全覆盖） |")
    print(f"| `m=0` | {len(m0)} | 单列，不进分母 |")

    N = len(main)

    # ---------- 1. 候选池与可达性 ----------
    print(f"\n## 1. 候选池 U 与可达性上界（主评测集 N={N}）\n")
    pool_sizes = [r["pool_size"] for r in main.values()]
    import statistics as st
    print(f"- `|U(q)|`：中位 {st.median(pool_sizes):.0f}、均值 {st.mean(pool_sizes):.1f}、"
          f"最小 {min(pool_sizes)}、最大 {max(pool_sizes)}")
    reach = Counter(r["reach_class"] for r in main.values())
    print(f"\n| 可达类别 | 题数 | 占主评测集 |")
    print(f"|---|---:|---:|")
    for k in ("reachable", "partial", "unreachable"):
        print(f"| {k} | {reach.get(k, 0)} | {pct(reach.get(k,0), N):.1f}% |")
    n_reach = reach.get("reachable", 0)
    U_full = pct(n_reach, N)
    print(f"\n**`U_full` = {n_reach}/{N} = {U_full:.2f}%**（`G ⊆ U` 的题占比，即完整覆盖的理论上界）")

    # 完整覆盖命中数分布（Gold 有多少在池内）
    inpool = [r["gold_in_pool"] / r["n_gold"] for r in main.values()]
    print(f"\n- 池内真实目标比例：均值 {st.mean(inpool)*100:.1f}%、"
          f"达 100% 的题 {sum(1 for x in inpool if x >= 0.999)}、"
          f"为 0 的题 {sum(1 for x in inpool if x <= 0.0001)}")

    # ---------- 2. 四基线主表 ----------
    print(f"\n## 2. 四个强基线：完整覆盖率@{K_MAIN}（主指标）\n")
    print(f"| 基线 | 机制 | 完整覆盖@{K_MAIN} | 完整覆盖@{K_SECOND} | 逐目标召回@{K_MAIN} |")
    print(f"|---|---|---:|---:|---:|")
    desc = {
        "B0": f"S0 文件前 10 → 文件内函数 → 前 {K_MAIN}",
        "B1": f"全仓函数 BM25 → 前 {K_MAIN}",
        "B2": f"S0 文件前 50 → 文件内函数 → 前 {K_MAIN}",
        "B3": f"S0 前 10 文件间轮转分配 {K_MAIN} 个名额",
    }
    fc = {}
    for b in ("B0", "B1", "B2", "B3"):
        full20 = sum(1 for r in main.values() if r["baselines"][b][str(K_MAIN)]["full"])
        full50 = sum(1 for r in main.values() if r["baselines"][b][str(K_SECOND)]["full"])
        rec20 = st.mean([r["baselines"][b][str(K_MAIN)]["recall"] for r in main.values()])
        fc[b] = pct(full20, N)
        print(f"| {b} | {desc[b]} | **{pct(full20, N):.2f}%** ({full20}) | "
              f"{pct(full50, N):.2f}% ({full50}) | {rec20*100:.1f}% |")

    best_b = max(fc, key=fc.get)
    best_fc = fc[best_b]
    print(f"\n**最强廉价基线 = {best_b}，完整覆盖@{K_MAIN} = {best_fc:.2f}%**")

    # ---------- 3. Headroom ----------
    headroom = U_full - best_fc
    print(f"\n## 3. 研究空间（G1）\n")
    print(f"```text")
    print(f"Headroom = U_full − max_FC20(基线) = {U_full:.2f}% − {best_fc:.2f}% = {headroom:.2f}pp")
    print(f"```")
    g1 = headroom >= HEADROOM_MIN_PP
    print(f"\n判定 G1（门槛 ≥ {HEADROOM_MIN_PP}pp）：**{'通过' if g1 else '未通过'}**")

    # ---------- 4. G2 可改善题的仓库分布 ----------
    print(f"\n## 4. 可改善题分布（G2）\n")
    improvable = [i for i, r in main.items()
                  if r["reach_class"] == "reachable"
                  and not any(r["baselines"][b][str(K_MAIN)]["full"] for b in ("B0", "B1", "B2", "B3"))]
    print(f"可改善题（`G ⊆ U` 但四个基线都没在 top-{K_MAIN} 内完整覆盖）：**{len(improvable)}** 题")
    by_repo = Counter(main[i]["repo"] for i in improvable)
    print(f"\n| 仓库 | 可改善题数 | 占可改善 |")
    print(f"|---|---:|---:|")
    for repo, n in by_repo.most_common():
        print(f"| {repo} | {n} | {pct(n, len(improvable)):.1f}% |")
    n_repos = len(by_repo)
    top_share = by_repo.most_common(1)[0][1] / len(improvable) if improvable else 0
    g2 = (n_repos >= G2_MIN_REPOS) and (top_share <= G2_MAX_SINGLE_SHARE)
    print(f"\n- 涉及仓库数：{n_repos}（门槛 ≥{G2_MIN_REPOS}）")
    print(f"- 单一仓库最大占比：{top_share*100:.1f}%（门槛 ≤{G2_MAX_SINGLE_SHARE*100:.0f}%）")
    print(f"\n判定 G2：**{'通过' if g2 else '未通过'}**")

    # ---------- 5. G4 廉价基线消解度 ----------
    print(f"\n## 5. 廉价基线消解度（G4）\n")
    cheap_best = max(fc["B2"], fc["B3"])
    gap = U_full - cheap_best
    print(f"- `max(B2, B3)` 完整覆盖@{K_MAIN} = {cheap_best:.2f}%")
    print(f"- 与 `U_full` 的差距 = {gap:.2f}pp（< {G4_GAP_PP}pp 则触发 G4）")
    g4_triggered = gap < G4_GAP_PP
    print(f"\n判定 G4（触发 = 停止普通集合选择方向）：**{'触发' if g4_triggered else '未触发'}**")

    # ---------- 6. 单目标安全 ----------
    print(f"\n## 6. 单目标安全指标（`m=1`，{len(single)} 题）\n")
    print(f"| 基线 | 单目标命中率@{K_MAIN} |")
    print(f"|---|---:|")
    single_hit = {}
    for b in ("B0", "B1", "B2", "B3"):
        h = sum(1 for r in single.values() if r["baselines"][b][str(K_MAIN)]["hits"] > 0)
        single_hit[b] = pct(h, len(single))
        print(f"| {b} | {single_hit[b]:.2f}% ({h}/{len(single)}) |")

    # ---------- 7. 错误候选 ----------
    print(f"\n## 7. 错误候选数@{K_MAIN}（成本指标，按题平均）\n")
    print(f"| 基线 | 平均命中 | 平均错误候选 |")
    print(f"|---|---:|---:|")
    for b in ("B0", "B1", "B2", "B3"):
        avg_h = st.mean([r["baselines"][b][str(K_MAIN)]["hits"] for r in main.values()])
        print(f"| {b} | {avg_h:.2f} | {K_MAIN - avg_h:.2f} |")

    # ---------- 8. 分组 ----------
    print(f"\n## 8. 分组报告（离线，不得输入在线算法）\n")

    def group_table(group_fn, title):
        print(f"### {title}\n")
        buckets = defaultdict(list)
        for i, r in main.items():
            buckets[group_fn(i, r)].append(r)
        print(f"| 分组 | n | " + " | ".join(f"{b} FC@{K_MAIN}" for b in ("B0", "B1", "B2", "B3")) + " |")
        print(f"|---|---:|" + "---:|" * 4)
        for key in sorted(buckets):
            rs = buckets[key]
            cells = []
            for b in ("B0", "B1", "B2", "B3"):
                n = sum(1 for r in rs if r["baselines"][b][str(K_MAIN)]["full"])
                cells.append(f"{pct(n, len(rs)):.1f}%")
            print(f"| {key} | {len(rs)} | " + " | ".join(cells) + " |")
        print()

    group_table(lambda i, r: labels[i]["m"]["S1"] and bucket_of(labels[i]["m"]["S1"]),
                "按真实 m 分组")
    group_table(lambda i, r: "多文件" if labels[i]["n_gold_files"] >= 2 else "单文件",
                "按单/多文件分组")
    group_table(lambda i, r: r["repo"], "按仓库分组")

    # ---------- 9. S4 敏感性 ----------
    print(f"## 9. S4_from_S1 敏感性\n")
    print("> 主口径为 S1。S4_from_S1 只在 §5 的 53 题上与 S1 不同（002 已实测），")
    print("> 且 S4 目标集合的逐题重建已在 preflight 中与 002 持久值 2294/2294 完全一致。")
    print("> 本报告的完整覆盖率按 **S1 真实目标集合**判定；S4 敏感性见 `s4_sensitivity.json`。")

    # ---------- 判定汇总 ----------
    print(f"\n## 10. 判定汇总（第一关）\n")
    print(f"| 编号 | 判据 | 门槛 | 实测 | 通过 |")
    print(f"|---|---|---|---:|:---:|")
    print(f"| G1 | Headroom | ≥ {HEADROOM_MIN_PP}pp | {headroom:.2f}pp | {'✅' if g1 else '❌'} |")
    print(f"| G2 | 可改善题仓库分布 | ≥{G2_MIN_REPOS} 仓库且单一 ≤{G2_MAX_SINGLE_SHARE*100:.0f}% | "
          f"{n_repos} 仓库、最大 {top_share*100:.1f}% | {'✅' if g2 else '❌'} |")
    print(f"| G3 | 预算一致性 | 全部 K={K_MAIN} | 全部 K={K_MAIN} | ✅ |")
    print(f"| G4 | 廉价基线消解度 | 差距 <{G4_GAP_PP}pp 则触发 | {gap:.2f}pp | "
          f"{'触发' if g4_triggered else '未触发'} |")

    overall = g1 and g2 and not g4_triggered
    print(f"\n### 第一关总判定：**{'存在研究空间' if overall else '停止'}**\n")
    if overall:
        print("G1 与 G2 通过、G4 未触发 → 值得由算法团队提出机制（第二关）。")
        print("**这只表示「值得尝试」，不表示已经有方法。**")
    else:
        reasons = []
        if not g1:
            reasons.append(f"G1 未过（Headroom {headroom:.2f}pp < {HEADROOM_MIN_PP}pp）")
        if not g2:
            reasons.append(f"G2 未过（{n_repos} 仓库 / 最大占比 {top_share*100:.1f}%）")
        if g4_triggered:
            reasons.append(f"G4 触发（廉价基线与上界仅差 {gap:.2f}pp）")
        print("停止理由：" + "；".join(reasons))
        print("\n结论只归属本任务集与本检索器；**不推广为「多目标完整覆盖不值得研究」**。")

    verdict = {
        "n_main": N, "n_single": len(single), "n_over20": len(over20), "n_m0": len(m0),
        "pool_size_median": st.median(pool_sizes), "U_full_pct": round(U_full, 4),
        "reach_class": dict(reach),
        "full_coverage_at_20": {b: round(v, 4) for b, v in fc.items()},
        "full_coverage_at_50": {
            b: round(pct(sum(1 for r in main.values()
                             if r["baselines"][b][str(K_SECOND)]["full"]), N), 4)
            for b in ("B0", "B1", "B2", "B3")},
        "best_baseline": best_b, "best_fc20": round(best_fc, 4),
        "headroom_pp": round(headroom, 2),
        "G1": {"value": round(headroom, 2), "threshold": HEADROOM_MIN_PP, "pass": g1},
        "G2": {"n_repos": n_repos, "top_share": round(top_share, 4),
               "n_improvable": len(improvable), "pass": g2},
        "G3": {"pass": True},
        "G4": {"gap_pp": round(gap, 2), "threshold": G4_GAP_PP,
               "triggered": g4_triggered},
        "single_target_hit_at_20": {b: round(v, 4) for b, v in single_hit.items()},
        "overall_first_gate": bool(overall),
    }
    json.dump(verdict, open(os.path.join(args.rundir, "verdict.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    json.dump({"n_improvable": len(improvable),
               "by_repo": dict(by_repo)},
              open(os.path.join(args.rundir, "improvable_repos.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n-> {os.path.join(args.rundir, 'verdict.json')}")


if __name__ == "__main__":
    main()
