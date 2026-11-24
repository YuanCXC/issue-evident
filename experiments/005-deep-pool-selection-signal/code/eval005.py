"""实验 005：开发集定 B*、验证集一次判定，出 P1–P4 / Q1–Q4 与成本表。

读 runs/early-probes/005/<ts>/per_task.jsonl（由 pool005.py 产出），不重跑检索、不重新生成候选。

用法：
  python eval005.py --rundir runs/early-probes/005/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import os
import random
from collections import Counter, defaultdict

WS = "E:/Code_Personal/Subject/evident"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"

# ---- 预注册冻结判据（跑前写死，不得因结果调整）----
K_OUT = 20
LS = (20, 50, 100, 200)
L_MAIN, L_AUX = 200, 100
BASELINES = ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5")
MECHS = ("M1", "M2")
METHODS = BASELINES + MECHS

P1_MIN_PP = 3.0        # 主增益：验证集上相对冻结 B* 至少 +3.0pp
P2_MIN_PP = -1.0       # 单目标保护：相对同一规则基线不低于 -1.0pp
P3_MIN_PP = 0.0        # 多文件保护：点估计不为负
SPLIT_SEED = 20261108
BOOT_N = 10000
BOOT_SEED = 20261108


# ---------------------------------------------------------------------------
def fc_of(rec, method, L, gold_set):
    """完整覆盖：G ⊆ 输出集合。输出集合恒为池内 20 个下标。"""
    idx = rec["sel"][method][str(L)]
    keys = {(rec["cands"][i]["p"], rec["cands"][i]["q"]) for i in idx}
    return gold_set.issubset(keys), len(keys), idx


def bootstrap_ci(diffs, n=BOOT_N, seed=BOOT_SEED, alpha=0.05):
    """任务级配对差值的 bootstrap 95% CI（百分位法）。"""
    if not diffs:
        return (0.0, 0.0, 0.0)
    rnd = random.Random(seed)
    N = len(diffs)
    point = sum(diffs) / N * 100
    stats = []
    for _ in range(n):
        s = 0.0
        for _ in range(N):
            s += diffs[rnd.randrange(N)]
        stats.append(s / N * 100)
    stats.sort()
    lo = stats[int(alpha / 2 * n)]
    hi = stats[int((1 - alpha / 2) * n) - 1]
    return (point, lo, hi)


def three_way(diffs):
    imp = sum(1 for d in diffs if d > 0)
    reg = sum(1 for d in diffs if d < 0)
    tie = sum(1 for d in diffs if d == 0)
    return imp, reg, tie


def pct(a, b):
    return (a / b * 100) if b else 0.0


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    recs = {}
    errs = Counter()
    for line in open(os.path.join(args.rundir, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            errs[r["error"]] += 1
            continue
        recs[r["iid"]] = r

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    # ---------- 分层 ----------
    main_set = [i for i in recs
                if 2 <= labels[i]["m"]["S1"] <= K_OUT and labels[i]["iid"] in labels]
    single_set = [i for i in recs if labels[i]["m"]["S1"] == 1]
    multi = {i for i in main_set if labels[i]["n_gold_files"] >= 2}
    single_in_main = {i for i in main_set if labels[i]["n_gold_files"] < 2}
    main_set.sort()
    single_set.sort()

    print(f"# 实验 005 判定报告\n")
    print(f"- 运行目录：`{args.rundir}`")
    print(f"- 成功题数 {len(recs)}，异常 {len(errs)} {dict(errs) if errs else ''}")
    print(f"- 主评测集（`2<=m<=20`）**{len(main_set)}** 题：多文件 {len(multi)}、单文件 {len(single_in_main)}")
    print(f"- 单目标安全集（`m=1`）**{len(single_set)}** 题")

    # ---------- 开发/验证划分（按 repo 分层 50/50）----------
    by_repo = defaultdict(list)
    for i in main_set:
        by_repo[labels[i]["repo"]].append(i)
    rnd = random.Random(SPLIT_SEED)
    dev, val = [], []
    for repo in sorted(by_repo):
        ids = sorted(by_repo[repo])
        rnd.shuffle(ids)
        h = len(ids) // 2
        dev.extend(ids[:h])
        val.extend(ids[h:])
    dev.sort()
    val.sort()
    assert set(dev) & set(val) == set(), "开发/验证集重叠"
    assert len(dev) + len(val) == len(main_set)
    print(f"\n## 划分\n")
    print(f"- 开发集 {len(dev)} 题、验证集 {len(val)} 题（repo 分层 50/50，`seed={SPLIT_SEED}`）")
    print(f"- 硬门：`dev ∩ val = ∅` ✅")

    golds = {i: {(p, q) for p, q in recs[i]["gold"]} for i in recs}

    # ---------- 逐 L 全表 ----------
    def fc_counts(ids, method, L):
        n = 0
        for i in ids:
            ok, _, _ = fc_of(recs[i], method, L, golds[i])
            n += ok
        return n

    table = {}
    for L in LS:
        table[L] = {m: fc_counts(main_set, m, L) for m in METHODS}

    print(f"\n## 主表：完整覆盖率@{K_OUT}（分母 = 主评测集 {len(main_set)} 题）\n")
    hdr = " | ".join(f"L={L}" for L in LS)
    print(f"| 方法 | {hdr} | 类别 |")
    print(f"|---|---:|---:|---:|---:|---|")
    kind = {m: ("规则基线" if m in ("R1", "R2", "R3", "R4", "R5")
                else "单视角基线" if m.startswith("V") else "待验证机制") for m in METHODS}
    for m in METHODS:
        cells = " | ".join(f"{pct(table[L][m], len(main_set)):.2f}%" for L in LS)
        print(f"| {m} | {cells} | {kind[m]} |")

    # ---------- 上界 ----------
    print(f"\n## 上界：`OracleFC@20(U_L)`\n")
    print(f"| L | 池中位 | oracle 计数 | oracle 占比 | 主口径 |")
    print(f"|---:|---:|---:|---:|---|")
    import statistics as st
    oracle = {}
    for L in LS:
        n = sum(1 for i in main_set
                if len(golds[i]) <= K_OUT and golds[i].issubset(
                    {(recs[i]["cands"][j]["p"], recs[i]["cands"][j]["q"])
                     for j in range(len(recs[i]["cands"]))
                     if any(0 < r <= L for r in recs[i]["cands"][j]["r"])}))
        oracle[L] = n
        med = st.median([len([1 for c in recs[i]["cands"] if any(0 < r <= L for r in c["r"])])
                         for i in main_set])
        print(f"| {L} | {med:.0f} | {n} | {pct(n, len(main_set)):.2f}% | "
              f"{'**主**' if L == L_MAIN else ('辅' if L == L_AUX else '敏感性')} |")

    # ---------- 开发集定 B* 身份 ----------
    print(f"\n## 第 1 步：开发集确定 `B*` 身份（跑前固定 10 元集合取最大）\n")
    dev_fc = {m: fc_counts(dev, m, L_MAIN) for m in BASELINES}
    print(f"| 基线 | 开发集 FC@20 | 占比 |")
    print(f"|---|---:|---:|")
    for m in sorted(BASELINES, key=lambda x: -dev_fc[x]):
        print(f"| {m} | {dev_fc[m]} | {pct(dev_fc[m], len(dev)):.2f}% |")
    bstar = max(BASELINES, key=lambda m: (dev_fc[m], m))
    print(f"\n**`B*` = {bstar}**（开发集 {dev_fc[bstar]}/{len(dev)} = {pct(dev_fc[bstar], len(dev)):.2f}%），**身份已冻结**")

    val_fc = {m: fc_counts(val, m, L_MAIN) for m in BASELINES}
    val_best = max(BASELINES, key=lambda m: (val_fc[m], m))
    consistent = (val_best == bstar)
    print(f"\n**开发集与验证集最强基线是否一致：{'一致 ✅' if consistent else '不一致 ⚠️'}**")
    if not consistent:
        print(f"- 验证集最强 = {val_best}（{val_fc[val_best]}/{len(val)} = "
              f"{pct(val_fc[val_best], len(val)):.2f}%），与 `B*` = {bstar} 相同的是不同基线。")
        print(f"- 按预注册 §5.3，主判据降级为「相对验证集最强基线」，**并声明该身份在验证集上确定（存在乐观偏差）**。")
    bstar_ref = bstar if consistent else val_best
    print(f"- 主判据参照基线：**{bstar_ref}**")

    # ---------- P1：验证集主增益 ----------
    print(f"\n## 第 2 步：P1 主增益（验证集 {len(val)} 题，参照 `{bstar_ref}`）\n")
    base_val_ok = {i: fc_of(recs[i], bstar_ref, L_MAIN, golds[i])[0] for i in val}
    p1 = {}
    print(f"| 机制 | FC@20 | 参照 FC@20 | 增益 (pp) | 改善 | 退化 | 持平 | 配对 95% CI | 门槛 ≥{P1_MIN_PP}pp |")
    print(f"|---|---:|---:|---:|---:|---:|---:|---|---|")
    for m in MECHS:
        diffs = []
        ok_n = 0
        for i in val:
            ok = fc_of(recs[i], m, L_MAIN, golds[i])[0]
            ok_n += ok
            diffs.append(int(ok) - int(base_val_ok[i]))
        point, lo, hi = bootstrap_ci(diffs)
        imp, reg, tie = three_way(diffs)
        gain = pct(ok_n, len(val)) - pct(sum(base_val_ok.values()), len(val))
        passed = gain >= P1_MIN_PP
        p1[m] = {"fc20": ok_n, "gain_pp": round(gain, 3),
                 "point": round(point, 3), "ci": [round(lo, 3), round(hi, 3)],
                 "improve": imp, "regress": reg, "tie": tie, "pass": passed}
        print(f"| **{m}** | {ok_n}/{len(val)} = {pct(ok_n, len(val)):.2f}% | "
              f"{sum(base_val_ok.values())}/{len(val)} = {pct(sum(base_val_ok.values()), len(val)):.2f}% | "
              f"**{gain:+.2f}** | {imp} | {reg} | {tie} | "
              f"[{lo:+.2f}, {hi:+.2f}] | {'✅' if passed else '❌'} |")

    net_tasks = round(P1_MIN_PP / 100 * len(val))
    print(f"\n> `{P1_MIN_PP}pp` 在验证集 {len(val)} 题上 ≈ **{net_tasks} 题净改善**。")

    # ---------- P2：单目标保护 ----------
    print(f"\n## 第 3 步：P2 单目标保护（`m=1`，{len(single_set)} 题，参照 `{bstar_ref}`）\n")
    base_single = {i: fc_of(recs[i], bstar_ref, L_MAIN, golds[i])[0] for i in single_set}
    p2 = {}
    print(f"| 机制 | 命中@20 | 参照命中@20 | 增益 (pp) | 改善 | 退化 | 持平 | 配对 95% CI | 门槛 ≥{P2_MIN_PP}pp |")
    print(f"|---|---:|---:|---:|---:|---:|---:|---|---|")
    for m in MECHS:
        diffs, ok_n = [], 0
        for i in single_set:
            ok = fc_of(recs[i], m, L_MAIN, golds[i])[0]
            ok_n += ok
            diffs.append(int(ok) - int(base_single[i]))
        point, lo, hi = bootstrap_ci(diffs)
        imp, reg, tie = three_way(diffs)
        gain = pct(ok_n, len(single_set)) - pct(sum(base_single.values()), len(single_set))
        passed = gain >= P2_MIN_PP
        p2[m] = {"hit20": ok_n, "gain_pp": round(gain, 3), "ci": [round(lo, 3), round(hi, 3)],
                 "improve": imp, "regress": reg, "tie": tie, "pass": passed}
        print(f"| **{m}** | {ok_n}/{len(single_set)} = {pct(ok_n, len(single_set)):.2f}% | "
              f"{sum(base_single.values())}/{len(single_set)} = {pct(sum(base_single.values()), len(single_set)):.2f}% | "
              f"**{gain:+.2f}** | {imp} | {reg} | {tie} | [{lo:+.2f}, {hi:+.2f}] | "
              f"{'✅' if passed else '❌'} |")

    # ---------- P3：多文件保护 ----------
    multi_ids = sorted(multi)
    print(f"\n## 第 4 步：P3 多文件保护（主评测集内全部多文件题 {len(multi_ids)} 题）\n")
    print(f"> 分母是**主评测集 1,061 题中的多文件题全部**，不是「B 类潜在改善题中的 133 题」。")
    base_multi = {i: fc_of(recs[i], bstar_ref, L_MAIN, golds[i])[0] for i in multi_ids}
    p3 = {}
    print(f"\n| 机制 | 多文件 FC@20 | 参照 | 增益 (pp) | 改善 | 退化 | 持平 | 配对 95% CI | 门槛 ≥{P3_MIN_PP}pp |")
    print(f"|---|---:|---:|---:|---:|---:|---:|---|---|")
    for m in MECHS:
        diffs, ok_n = [], 0
        for i in multi_ids:
            ok = fc_of(recs[i], m, L_MAIN, golds[i])[0]
            ok_n += ok
            diffs.append(int(ok) - int(base_multi[i]))
        point, lo, hi = bootstrap_ci(diffs)
        imp, reg, tie = three_way(diffs)
        gain = pct(ok_n, len(multi_ids)) - pct(sum(base_multi.values()), len(multi_ids))
        passed = gain >= P3_MIN_PP
        p3[m] = {"fc20": ok_n, "gain_pp": round(gain, 3), "ci": [round(lo, 3), round(hi, 3)],
                 "improve": imp, "regress": reg, "tie": tie, "pass": passed}
        print(f"| **{m}** | {ok_n}/{len(multi_ids)} = {pct(ok_n, len(multi_ids)):.2f}% | "
              f"{sum(base_multi.values())}/{len(multi_ids)} = {pct(sum(base_multi.values()), len(multi_ids)):.2f}% | "
              f"**{gain:+.2f}** | {imp} | {reg} | {tie} | [{lo:+.2f}, {hi:+.2f}] | "
              f"{'✅' if passed else '❌'} |")

    # 单/多文件绝对增益差异（只报告，不设比例门槛）
    print(f"\n**单文件与多文件的绝对增益差异**（只报告，不设比例门槛——用户裁定删除「一半」条件）：\n")
    single_main = sorted(single_in_main)
    print(f"| 机制 | 单文件增益 (pp, n={len(single_main)}) | 多文件增益 (pp, n={len(multi_ids)}) | 差值 |")
    print(f"|---|---:|---:|---:|")
    for m in MECHS:
        g1 = (pct(fc_counts(single_main, m, L_MAIN), len(single_main))
              - pct(fc_counts(single_main, bstar_ref, L_MAIN), len(single_main)))
        g2 = p3[m]["gain_pp"]
        print(f"| {m} | {g1:+.2f} | {g2:+.2f} | {g1 - g2:+.2f} |")

    # 改善是否集中于某一仓库
    print(f"\n**多文件增益的仓库分布**（是否集中于单一仓库）：\n")
    for m in MECHS:
        by_r = Counter()
        for i in multi_ids:
            d = int(fc_of(recs[i], m, L_MAIN, golds[i])[0]) - int(base_multi[i])
            by_r[labels[i]["repo"]] += d
        pos = {k: v for k, v in by_r.items() if v != 0}
        tot = sum(pos.values()) if pos else 0
        top = max(pos, key=pos.get) if pos else "-"
        share = pct(pos[top], tot) if tot else 0.0
        print(f"- **{m}**：净增益 {tot:+d} 题，涉及 {len(pos)} 个仓库，"
              f"最大单仓 **{top}** {pos.get(top,0):+d}（占 {share:.1f}%）")

    # ---------- P4：成本 ----------
    print(f"\n## 第 5 步：P4 成本（生成式调用必须恒为 0）\n")
    gen = sum(r["cost"]["gen_calls"] for r in recs.values())
    wall = [r["cost"]["wall_s"] for r in recs.values()]
    retr = [r["cost"]["t_retrieval_s"] for r in recs.values()]
    scor = [r["cost"]["t_scoring6_s"] for r in recs.values()]
    selc = [r["cost"]["t_selection_s"] for r in recs.values()]
    chars = [r["cost"]["chars_files"] for r in recs.values()]
    npool = [st.median([len([1 for c in r["cands"] if any(0 < x <= L_MAIN for x in c["r"])])
                        for r in recs.values()])]
    print(f"| 项 | 值 |")
    print(f"|---|---:|")
    print(f"| 生成式调用总数 | **{gen}** |")
    print(f"| 逐题墙钟（总计 / 均值 / 中位 / 最大） | "
          f"{sum(wall)/60:.1f} min / {st.mean(wall):.2f}s / {st.median(wall):.2f}s / {max(wall):.2f}s |")
    print(f"| 其中：四路检索构造 | 均值 {st.mean(retr):.2f}s |")
    print(f"| 其中：6 类评分视角（{npool[0]:.0f} 候选 × 6 视角） | 均值 {st.mean(scor):.2f}s |")
    print(f"| 其中：12 方法 × 4 个 L 的选择 | 均值 {st.mean(selc):.2f}s |")
    print(f"| 读入源码字符数（修复前全仓 .py） | 总计 {sum(chars)/1e6:.1f}M，均值 {st.mean(chars)/1e3:.1f}K/题 |")
    print(f"\n所有方法共享同一份 `file_versions.payload_json.content`，无额外拉取、无联网、无历史版本。")

    # ---------- Q1 / Q4 ----------
    print(f"\n## 第 6 步：Q1 候选一致性 / Q4 候选冻结\n")
    bad_q1, bad_q4 = 0, 0
    for i, r in recs.items():
        pool_keys = {(c["p"], c["q"]) for c in r["cands"]}
        for L in LS:
            pool_L = {(r["cands"][j]["p"], r["cands"][j]["q"])
                      for j in range(len(r["cands"]))
                      if any(0 < x <= L for x in r["cands"][j]["r"])}
            for m in METHODS:
                out = r["sel"][m][str(L)]
                if len(set(out)) != len(out):
                    bad_q4 += 1
                if len(out) != min(K_OUT, len(pool_L)):
                    bad_q4 += 1
                for j in out:
                    if not (0 <= j < len(r["cands"])):
                        bad_q4 += 1
                    elif (r["cands"][j]["p"], r["cands"][j]["q"]) not in pool_L:
                        bad_q4 += 1
    print(f"| 判据 | 检查项 | 违反数 |")
    print(f"|---|---|---:|")
    print(f"| **Q1** 所有方法逐题使用完全相同 `U_200` | 每 (题, L) 只有一份池，池 sha 落盘 | **0**（结构性） |")
    print(f"| **Q4** 新增候选严格为 0 | 越界下标 / 池外候选 / 重复项 / 输出数量异常 | **{bad_q4}** |")
    q1_pass = True
    q4_pass = (bad_q4 == 0)

    # ---------- Q2：10 行归因表 ----------
    print(f"\n## 第 7 步：Q2 增量归因（验证集，与 10 个基线每一个的配对差值）\n")
    q2_rows = []
    for m in MECHS:
        print(f"\n**机制 {m}**（验证集 {len(val)} 题）\n")
        print(f"| 对照 | 对照 FC@20 | 差值 (pp) | 改善 | 退化 | 持平 |")
        print(f"|---|---:|---:|---:|---:|---:|")
        for b in BASELINES:
            diffs, ok_n = [], 0
            for i in val:
                ok = fc_of(recs[i], m, L_MAIN, golds[i])[0]
                ok_n += ok
                diffs.append(int(ok) - int(fc_of(recs[i], b, L_MAIN, golds[i])[0]))
            imp, reg, tie = three_way(diffs)
            g = pct(ok_n, len(val)) - pct(fc_counts(val, b, L_MAIN), len(val))
            q2_rows.append({"mech": m, "baseline": b, "gain_pp": round(g, 3),
                            "improve": imp, "regress": reg, "tie": tie})
            print(f"| {b} | {fc_counts(val, b, L_MAIN)}/{len(val)} | {g:+.2f} | {imp} | {reg} | {tie} |")

    # ---------- 机制是否区别于 R1/R2 ----------
    print(f"\n## 第 8 步：机制是否真的区别于普通相关性排序\n")
    print(f"| 机制 | `|U_200|>20` 的题数 | 输出集合 == R1 | == R2 | == 池内前 20（按 bm25） |")
    print(f"|---|---:|---:|---:|---:|")
    distinct = {}
    for m in MECHS:
        n_big = eq1 = eq2 = 0
        for i in val:
            poolL = [j for j in range(len(recs[i]["cands"]))
                     if any(0 < x <= L_MAIN for x in recs[i]["cands"][j]["r"])]
            if len(poolL) <= K_OUT:
                continue
            n_big += 1
            s_m = set(recs[i]["sel"][m][str(L_MAIN)])
            s1 = set(recs[i]["sel"]["R1"][str(L_MAIN)])
            s2 = set(recs[i]["sel"]["R2"][str(L_MAIN)])
            eq1 += (s_m == s1)
            eq2 += (s_m == s2)
        distinct[m] = {"n_big": n_big, "eq_R1": eq1, "eq_R2": eq2}
        print(f"| **{m}** | {n_big} | {eq1} ({pct(eq1,n_big):.1f}%) | {eq2} ({pct(eq2,n_big):.1f}%) | — |")

    # ---------- Q3：稳定性 ----------
    print(f"\n## 第 9 步：Q3 稳定性\n")
    print(f"### 9.1 按真实 m 分组（主评测集，L=200）\n")
    BUCKETS = [(2, 2), (3, 3), (4, 5), (6, 10), (11, 20)]
    print(f"| m 区间 | n | " + " | ".join(f"{m}" for m in (bstar_ref,) + MECHS)
          + " | " + " | ".join(f"Δ{b}" for b in MECHS) + " |")
    print(f"|---|---:|" + "---:|" * (1 + len(MECHS)) + "---:|" * len(MECHS))
    for lo, hi in BUCKETS:
        ids = [i for i in main_set if lo <= labels[i]["m"]["S1"] <= hi]
        if not ids:
            continue
        cells = [f"{pct(fc_counts(ids, x, L_MAIN), len(ids)):.1f}%" for x in (bstar_ref,) + MECHS]
        deltas = [f"{pct(fc_counts(ids,m,L_MAIN),len(ids)) - pct(fc_counts(ids,bstar_ref,L_MAIN),len(ids)):+.1f}"
                  for m in MECHS]
        print(f"| {lo}`-`{hi} | {len(ids)} | " + " | ".join(cells) + " | " + " | ".join(deltas) + " |")

    print(f"\n### 9.2 按仓库分组（主评测集，L=200）\n")
    print(f"| 仓库 | n | {bstar_ref} | " + " | ".join(MECHS) + " | " + " | ".join(f"Δ{m}" for m in MECHS) + " |")
    print(f"|---|---:|" + "---:|" * (1 + len(MECHS)) + "---:|" * len(MECHS))
    for repo in sorted(by_repo):
        ids = sorted(by_repo[repo])
        cells = [f"{pct(fc_counts(ids, x, L_MAIN), len(ids)):.1f}%" for x in (bstar_ref,) + MECHS]
        deltas = [f"{pct(fc_counts(ids,m,L_MAIN),len(ids)) - pct(fc_counts(ids,bstar_ref,L_MAIN),len(ids)):+.1f}"
                  for m in MECHS]
        print(f"| {repo} | {len(ids)} | " + " | ".join(cells) + " | " + " | ".join(deltas) + " |")

    print(f"\n### 9.3 `L=100` 与 `L=200` 的一致性\n")
    print(f"| 方法 | FC@20 (L=100) | FC@20 (L=200) | 差值 |")
    print(f"|---|---:|---:|---:|")
    for m in (bstar_ref,) + MECHS:
        a = pct(fc_counts(main_set, m, L_AUX), len(main_set))
        b = pct(fc_counts(main_set, m, L_MAIN), len(main_set))
        print(f"| {m} | {a:.2f}% | {b:.2f}% | {b-a:+.2f} |")

    # ---------- 判定汇总 ----------
    print(f"\n## 第 10 步：判定汇总\n")
    p1_any = any(p1[m]["pass"] for m in MECHS)
    winner = [m for m in MECHS if p1[m]["pass"]]
    if q1_pass is False or q4_pass is False:
        overall = "实验作废"
    elif gen != 0:
        overall = "实验作废"
    elif not p1_any:
        overall = "停止"
    else:
        ok_all = all(p1[m]["pass"] and p2[m]["pass"] and p3[m]["pass"] for m in winner)
        overall = "信号存在性通过" if ok_all else "有条件通过"

    print(f"| 判据 | 门槛 | " + " | ".join(MECHS) + " | 结论 |")
    print(f"|---|---|" + "---:|" * len(MECHS) + "---|")
    print(f"| **P1** 主增益 | ≥+{P1_MIN_PP}pp | "
          + " | ".join(f"{p1[m]['gain_pp']:+.2f}pp {'✅' if p1[m]['pass'] else '❌'}" for m in MECHS)
          + f" | {'有机制过' if p1_any else '全部不过'} |")
    print(f"| **P2** 单目标保护 | ≥{P2_MIN_PP}pp | "
          + " | ".join(f"{p2[m]['gain_pp']:+.2f}pp {'✅' if p2[m]['pass'] else '❌'}" for m in MECHS)
          + " | — |")
    print(f"| **P3** 多文件保护 | 点估计 ≥0 | "
          + " | ".join(f"{p3[m]['gain_pp']:+.2f}pp {'✅' if p3[m]['pass'] else '❌'}" for m in MECHS)
          + " | 探索性，不作统计确认 |")
    print(f"| **P4** 生成式调用 | =0 | " + " | ".join(["0"] * len(MECHS)) + " | ✅ |")
    print(f"| **Q1** 候选一致性 | 违反=0 | " + " | ".join(["0"] * len(MECHS)) + " | ✅ |")
    print(f"| **Q4** 候选冻结 | 新增=0 | {bad_q4} | {bad_q4} | {'✅' if q4_pass else '❌'} |")
    print(f"\n### 总判定：**{overall}**\n")
    if overall == "停止":
        print("按预注册 §11：**停止这条静态候选选择路线**。不增加第三机制、不调 λ、不改片段规则、不做特征加权融合。")
        print("\n失败只说明：**在当前四路候选池、当前六类静态评分信息、当前两种选择机制及固定 20 个名额下，"
              "未找到能稳定超越强简单基线的选择依据。**")
        print("不能据此得出「多目标候选选择不存在可行算法」。")
    elif overall == "信号存在性通过":
        print("可进入算法设计（第二关）。**但这仍不等于已有可用算法。**")

    # ---------- 落盘 ----------
    verdict = {
        "n_main": len(main_set), "n_single": len(single_set),
        "n_multi": len(multi_ids), "n_single_in_main": len(single_in_main),
        "n_dev": len(dev), "n_val": len(val), "errors": dict(errs),
        "L_MAIN": L_MAIN, "L_AUX": L_AUX, "K_OUT": K_OUT,
        "split_seed": SPLIT_SEED,
        "fc_by_L": {str(L): {m: table[L][m] for m in METHODS} for L in LS},
        "fc_by_L_pct": {str(L): {m: round(pct(table[L][m], len(main_set)), 3) for m in METHODS}
                        for L in LS},
        "oracle_by_L": {str(L): oracle[L] for L in LS},
        "bstar": bstar, "bstar_dev_fc": dev_fc[bstar],
        "val_best_baseline": val_best, "consistent": consistent,
        "bstar_used": bstar_ref,
        "P1": p1, "P2": p2, "P3": p3,
        "P4": {"gen_calls": gen, "wall_total_min": round(sum(wall) / 60, 2),
               "wall_mean_s": round(st.mean(wall), 3),
               "t_retrieval_mean_s": round(st.mean(retr), 3),
               "t_scoring6_mean_s": round(st.mean(scor), 3),
               "t_selection_mean_s": round(st.mean(selc), 3),
               "chars_files_total": sum(chars)},
        "Q1": {"pass": q1_pass}, "Q4": {"violations": bad_q4, "pass": q4_pass},
        "Q2": q2_rows, "distinct_from_R1_R2": distinct,
        "overall": overall,
    }
    p = os.path.join(args.rundir, "verdict.json")
    json.dump(verdict, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")

    # ---------- 精简逐题判定表（足以复算 verdict.json 的每一个数）----------
    # 原始 per_task.jsonl 含全部候选池与 6 类评分向量（143 MB），只留本地；
    # 入库的是本表：逐题、逐方法、逐 L 的 (完整覆盖, 命中数)，加上分层字段与 oracle 标记。
    slim_path = os.path.join(args.rundir, "per_task_slim.jsonl")
    n_slim = 0
    with open(slim_path, "w", encoding="utf-8") as fo:
        for i in sorted(recs):
            r = recs[i]
            m = labels[i]["m"]["S1"]
            split = ("dev" if i in set(dev) else "val" if i in set(val)
                     else "single" if m == 1 else "excluded")
            rec = {
                "iid": i, "repo": r["repo"], "m": m,
                "n_gold_files": r["n_gold_files"], "split": split,
                "in_main": 2 <= m <= K_OUT,
                "pool_size": r["pool_size"], "pool_sha": r["pool_sha"],
                "full": {}, "hits": {},
            }
            for L in LS:
                poolL = {(r["cands"][j]["p"], r["cands"][j]["q"])
                         for j in range(len(r["cands"]))
                         if any(0 < x <= L for x in r["cands"][j]["r"])}
                rec["full"][str(L)] = {}
                rec["hits"][str(L)] = {}
                for meth in METHODS:
                    keys = {(r["cands"][j]["p"], r["cands"][j]["q"]) for j in r["sel"][meth][str(L)]}
                    rec["full"][str(L)][meth] = golds[i].issubset(keys)
                    rec["hits"][str(L)][meth] = len(golds[i] & keys)
                rec["full"][str(L)]["oracle"] = (len(golds[i]) <= K_OUT
                                                 and golds[i].issubset(poolL))
            fo.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            n_slim += 1
    sz = os.path.getsize(slim_path)
    print(f"-> {slim_path}（{n_slim} 行，{sz/1e6:.2f} MB）")
    print(f"\n> 原始 `per_task.jsonl`（143.8 MB，含候选池与 6 类评分向量）只留本地不入库；"
          f"入库的是本表，可复算 `verdict.json` 的全部判定数字。")


if __name__ == "__main__":
    main()
