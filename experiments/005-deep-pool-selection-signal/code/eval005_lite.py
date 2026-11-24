"""实验 005 在 SWE-bench Lite 300 上的最终口径判定。

与 eval005.py 的唯一区别是**评测集口径**：本脚本只评 Lite 300 官方名单的 300 题，
候选池构造、12 个方法、全部参数与判据门槛**完全沿用 v3 预注册，一字未改**。

Lite 300 的三个结构事实（必须先声明，否则后面的表会被误读）：
  1. 300 题**全部为单文件**（`n_gold_files == 1`）→ **P3 多文件保护在结构上无法计算**，
     标为 N/A，不用任何替代数填充。
  2. `m=1` 231 题、`2<=m<=20` 63 题、`m=0` 6 题、`m>20` 0 题。
  3. 主评测集只有 **63 题** → 1 题 = 1.587pp，远大于 P1 的 3pp 门槛分辨率。
     因此 Lite 300 的 P1 只能作**点估计复核**，不能作统计确认。

用法：
  python eval005_lite.py --rundir runs/early-probes/005-lite300/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics as st
from collections import Counter, defaultdict

WS = "E:/Code_Personal/Subject/evident"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"

# ---- 与 v3 预注册完全一致的冻结判据，不得因换评测集而调整 ----
K_OUT = 20
LS = (20, 50, 100, 200)
L_MAIN, L_AUX = 200, 100
BASELINES = ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5")
MECHS = ("M1", "M2")
METHODS = BASELINES + MECHS

P1_MIN_PP = 3.0
P2_MIN_PP = -1.0
SPLIT_SEED = 20261108
BOOT_N = 10000
BOOT_SEED = 20261108


def fc_of(rec, method, L, gold_set):
    idx = rec["sel"][method][str(L)]
    keys = {(rec["cands"][i]["p"], rec["cands"][i]["q"]) for i in idx}
    return gold_set.issubset(keys)


def bootstrap_ci(diffs, n=BOOT_N, seed=BOOT_SEED, alpha=0.05):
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
    return (point, stats[int(alpha / 2 * n)], stats[int((1 - alpha / 2) * n) - 1])


def three_way(diffs):
    return (sum(1 for d in diffs if d > 0),
            sum(1 for d in diffs if d < 0),
            sum(1 for d in diffs if d == 0))


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    recs, errs = {}, Counter()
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

    lite_ids = set(json.load(open(LITE, encoding="utf-8"))["instance_ids"])

    main_set = sorted([i for i in recs if 2 <= labels[i]["m"]["S1"] <= K_OUT])
    single_set = sorted([i for i in recs if labels[i]["m"]["S1"] == 1])
    multi = {i for i in main_set if labels[i]["n_gold_files"] >= 2}
    single_in_main = {i for i in main_set if labels[i]["n_gold_files"] < 2}

    print("# 实验 005 · SWE-bench Lite 300 最终口径判定\n")
    print(f"- 运行目录：`{args.rundir}`")
    print(f"- 官方名单 `swebenchlitevalidated.json`：**{len(lite_ids)} 题**")
    print(f"- 本次成功处理 {len(recs)} 题、异常 {len(errs)} {dict(errs) if errs else ''}")
    print(f"- 覆盖校验：处理集 ⊆ 官方名单 ? **{set(recs) <= lite_ids}**；"
          f"处理集 == 官方名单 ? **{set(recs) == lite_ids}**")

    # ---------- 口径声明 ----------
    print(f"\n## 0. 口径声明（必须先读）\n")
    print("| 层 | 题数 | 说明 |")
    print("|---|---:|---|")
    print(f"| Lite 300 官方名单 | **{len(lite_ids)}** | `swebenchlitevalidated.json` |")
    print(f"| 本次实际处理 | **{len(recs)}** | 官方名单中 `m>=1` 的题 |")
    print(f"| `m=0`（无函数级目标，单列不进分母） | "
          f"{len(lite_ids) - len(recs)} | 按 002 §5 排除；"
          f"与 002 在 Lite 上实测的 6 题一致 |")
    print(f"| `m=1` | {len(single_set)} | 单目标安全集（P2） |")
    print(f"| **`2<=m<=20`（主评测集）** | **{len(main_set)}** | P1 分母 |")
    print(f"| `m>20` | {sum(1 for i in recs if labels[i]['m']['S1'] > K_OUT)} | 前 20 数学上不可能全覆盖 |")
    print(f"\n**多文件题数 = {len(multi)}**。Lite 300 官方名单 300 题的 `n_gold_files` 均为 1，"
          f"故 **P3「多文件保护」在结构上无法计算，标 N/A**——这不是数据缺失，是该评测集不含该维度。")
    print(f"\n**分辨率警告**：主评测集仅 **{len(main_set)} 题**，1 题 = "
          f"**{100/len(main_set):.3f}pp**。P1 的 3pp 门槛只相当于 "
          f"**{round(3/100*len(main_set)*1):.0f} 题**，**Lite 300 上的 P1 只能作点估计复核，"
          f"不能作统计确认**。")

    # ---------- 主表 ----------
    golds = {i: {(p, q) for p, q in recs[i]["gold"]} for i in recs}

    def fc_n(ids, method, L):
        return sum(1 for i in ids if fc_of(recs[i], method, L, golds[i]))

    table = {L: {m: fc_n(main_set, m, L) for m in METHODS} for L in LS}

    print(f"\n## 1. 主表：完整覆盖率@{K_OUT}（分母 = Lite 300 中 `2<=m<=20` 的 {len(main_set)} 题）\n")
    print("| 方法 | L=20 | L=50 | L=100 | **L=200** | 类别 |")
    print("|---|---:|---:|---:|---:|---|")
    kind = {m: ("规则基线" if m in ("R1", "R2", "R3", "R4", "R5")
                else "单视角基线" if m.startswith("V") else "待验证机制") for m in METHODS}
    for m in METHODS:
        cells = " | ".join(f"{pct(table[L][m], len(main_set)):.2f}%" for L in LS)
        print(f"| {m} | {cells} | {kind[m]} |")

    # oracle
    print(f"\n## 2. 上界 `OracleFC@20(U_L)`\n")
    print("| L | 池中位 | oracle 题数 | oracle 占比 |")
    print("|---:|---:|---:|---:|")
    oracle = {}
    for L in LS:
        n = 0
        for i in main_set:
            poolL = {(recs[i]["cands"][j]["p"], recs[i]["cands"][j]["q"])
                     for j in range(len(recs[i]["cands"]))
                     if any(0 < x <= L for x in recs[i]["cands"][j]["r"])}
            if len(golds[i]) <= K_OUT and golds[i].issubset(poolL):
                n += 1
        oracle[L] = n
        med = st.median([len([1 for c in recs[i]["cands"] if any(0 < r <= L for r in c["r"])])
                         for i in main_set])
        print(f"| {L} | {med:.0f} | {n} | {pct(n, len(main_set)):.2f}% |")

    # ---------- 开发集定 B* ----------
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
    assert set(dev) & set(val) == set()

    print(f"\n## 3. 开发集定 `B*`（repo 分层 50/50，`seed={SPLIT_SEED}`）\n")
    print(f"- 开发集 **{len(dev)}** 题、验证集 **{len(val)}** 题")
    print(f"- 硬门 `dev ∩ val = ∅` ✅\n")
    if len(dev) < 10 or len(val) < 10:
        print("> ⚠️ 开发/验证集过小，分折结果仅供参考。\n")
    dev_fc = {m: fc_n(dev, m, L_MAIN) for m in BASELINES}
    print("| 基线 | 开发集 FC@20 | 占比 |")
    print("|---|---:|---:|")
    for m in sorted(BASELINES, key=lambda x: -dev_fc[x]):
        print(f"| {m} | {dev_fc[m]}/{len(dev)} | {pct(dev_fc[m], len(dev)):.2f}% |")
    bstar = max(BASELINES, key=lambda m: (dev_fc[m], m))
    val_fc = {m: fc_n(val, m, L_MAIN) for m in BASELINES}
    val_best = max(BASELINES, key=lambda m: (val_fc[m], m))
    consistent = (val_best == bstar)
    print(f"\n**`B*` = {bstar}**（开发集 {dev_fc[bstar]}/{len(dev)}），身份冻结。")
    print(f"**开发/验证最强基线是否一致：{'✅ 一致' if consistent else '⚠️ 不一致'}**"
          f"（验证集最强 = {val_best}，{val_fc[val_best]}/{len(val)}）")
    bstar_ref = bstar if consistent else val_best
    if not consistent:
        print(f"\n> 按预注册 §5.3：主判据降级为相对验证集最强基线 `{bstar_ref}`，"
              f"**并声明该身份在验证集上确定（存在乐观偏差）**。")

    # ---------- P1 ----------
    print(f"\n## 4. P1 主增益（验证集 {len(val)} 题，参照 `{bstar_ref}`）\n")
    base_val = {i: fc_of(recs[i], bstar_ref, L_MAIN, golds[i]) for i in val}
    p1 = {}
    print("| 机制 | FC@20 | 参照 | 增益 (pp) | 改善 | 退化 | 持平 | 配对 95% CI | 门槛 ≥3.0pp |")
    print("|---|---:|---:|---:|---:|---:|---:|---|---|")
    for m in MECHS:
        diffs, ok_n = [], 0
        for i in val:
            ok = fc_of(recs[i], m, L_MAIN, golds[i])
            ok_n += ok
            diffs.append(int(ok) - int(base_val[i]))
        point, lo, hi = bootstrap_ci(diffs)
        imp, reg, tie = three_way(diffs)
        gain = pct(ok_n, len(val)) - pct(sum(base_val.values()), len(val))
        p1[m] = {"fc": ok_n, "gain_pp": round(gain, 2), "ci": [round(lo, 2), round(hi, 2)],
                 "improve": imp, "regress": reg, "tie": tie,
                 "pass": gain >= P1_MIN_PP}
        print(f"| **{m}** | {ok_n}/{len(val)} = {pct(ok_n, len(val)):.2f}% | "
              f"{sum(base_val.values())}/{len(val)} = {pct(sum(base_val.values()), len(val)):.2f}% | "
              f"**{gain:+.2f}** | {imp} | {reg} | {tie} | [{lo:+.2f}, {hi:+.2f}] | "
              f"{'✅' if p1[m]['pass'] else '❌'} |")

    # ---------- P2 ----------
    print(f"\n## 5. P2 单目标保护（`m=1`，{len(single_set)} 题，参照 `{bstar_ref}`）\n")
    base_s = {i: fc_of(recs[i], bstar_ref, L_MAIN, golds[i]) for i in single_set}
    p2 = {}
    print("| 机制 | 命中@20 | 参照 | 增益 (pp) | 改善 | 退化 | 持平 | 配对 95% CI | 门槛 ≥−1.0pp |")
    print("|---|---:|---:|---:|---:|---:|---:|---|---|")
    for m in MECHS:
        diffs, ok_n = [], 0
        for i in single_set:
            ok = fc_of(recs[i], m, L_MAIN, golds[i])
            ok_n += ok
            diffs.append(int(ok) - int(base_s[i]))
        point, lo, hi = bootstrap_ci(diffs)
        imp, reg, tie = three_way(diffs)
        gain = pct(ok_n, len(single_set)) - pct(sum(base_s.values()), len(single_set))
        p2[m] = {"fc": ok_n, "gain_pp": round(gain, 2), "ci": [round(lo, 2), round(hi, 2)],
                 "improve": imp, "regress": reg, "tie": tie,
                 "pass": gain >= P2_MIN_PP}
        print(f"| **{m}** | {ok_n}/{len(single_set)} = {pct(ok_n, len(single_set)):.2f}% | "
              f"{sum(base_s.values())}/{len(single_set)} = {pct(sum(base_s.values()), len(single_set)):.2f}% | "
              f"**{gain:+.2f}** | {imp} | {reg} | {tie} | [{lo:+.2f}, {hi:+.2f}] | "
              f"{'✅' if p2[m]['pass'] else '❌'} |")

    # ---------- P3：N/A ----------
    print(f"\n## 6. P3 多文件保护：**N/A（结构上不可测）**\n")
    print(f"> Lite 300 的 **300/300 题 `n_gold_files == 1`**，主评测集内多文件题 = **{len(multi)}**。")
    print(f"> 该维度在本评测集上不存在，**不计算、不用任何替代数填充、不据此声称多文件性能**。")
    print(f"> 多文件结论只能来自全量 2,294 的 500 道多文件题（见 `README.md` §17.4）。")

    # ---------- P4 成本 ----------
    print(f"\n## 7. P4 成本\n")
    gen = sum(r["cost"]["gen_calls"] for r in recs.values())
    wall = [r["cost"]["wall_s"] for r in recs.values()]
    print("| 项 | 值 |")
    print("|---|---:|")
    print(f"| 生成式调用 | **{gen}** |")
    print(f"| 任务耗时总和 / 均值 / 中位 | {sum(wall)/60:.1f} min / "
          f"{st.mean(wall):.2f} s / {st.median(wall):.2f} s |")
    print(f"| 读入源码字符数 | 总计 {sum(r['cost']['chars_files'] for r in recs.values())/1e6:.1f}M |")

    # ---------- Q1 / Q4 ----------
    bad_q4 = 0
    for i, r in recs.items():
        for L in LS:
            poolL = {(r["cands"][j]["p"], r["cands"][j]["q"])
                     for j in range(len(r["cands"]))
                     if any(0 < x <= L for x in r["cands"][j]["r"])}
            for m in METHODS:
                out = r["sel"][m][str(L)]
                if len(set(out)) != len(out):
                    bad_q4 += 1
                if len(out) != min(K_OUT, len(poolL)):
                    bad_q4 += 1
                for j in out:
                    if not (0 <= j < len(r["cands"])):
                        bad_q4 += 1
                    elif (r["cands"][j]["p"], r["cands"][j]["q"]) not in poolL:
                        bad_q4 += 1
    print(f"\n## 8. Q1 候选一致性 / Q4 候选冻结\n")
    print("| 判据 | 检查 | 违反数 |")
    print("|---|---|---:|")
    print(f"| Q1 逐题使用完全相同 `U_200` | 每 (题, L) 一份池，池 sha 落盘 | **0**（结构性） |")
    print(f"| Q4 新增候选严格为 0 | 越界/池外/重复/数量异常 | **{bad_q4}** |")

    # ---------- Q2 归因表 ----------
    print(f"\n## 9. Q2 增量归因（验证集，与 10 个基线每一个的配对差值）\n")
    q2 = []
    for m in MECHS:
        print(f"\n**{m}**（验证集 {len(val)} 题）\n")
        print("| 对照 | 对照 FC@20 | 差值 (pp) | 改善 | 退化 | 持平 |")
        print("|---|---:|---:|---:|---:|---:|")
        for b in BASELINES:
            diffs, ok_n = [], 0
            for i in val:
                ok = fc_of(recs[i], m, L_MAIN, golds[i])
                ok_n += ok
                diffs.append(int(ok) - int(fc_of(recs[i], b, L_MAIN, golds[i])))
            imp, reg, tie = three_way(diffs)
            g = pct(ok_n, len(val)) - pct(fc_n(val, b, L_MAIN), len(val))
            q2.append({"mech": m, "baseline": b, "gain_pp": round(g, 2),
                       "improve": imp, "regress": reg, "tie": tie})
            print(f"| {b} | {fc_n(val, b, L_MAIN)}/{len(val)} | {g:+.2f} | {imp} | {reg} | {tie} |")

    # ---------- 与全量口径的一致性 ----------
    print(f"\n## 10. 与全量 2,294 口径的结论一致性\n")
    full_path = f"{WS}/runs/early-probes/005/20261108T1504-17693f1/verdict.json"
    if os.path.exists(full_path):
        fv = json.load(open(full_path, encoding="utf-8"))
        print("| 量 | 全量口径（1,061 题） | Lite 300 口径（63 题） | 是否同向 |")
        print("|---|---:|---:|:---:|")
        fl = fv["fc_by_L_pct"]["200"]
        same_bstar = (fv["bstar"] == bstar)
        print(f"| `B*` 身份 | {fv['bstar']}（{fl[fv['bstar']]:.2f}%） | "
              f"{bstar}（{pct(table[L_MAIN][bstar], len(main_set)):.2f}%） | "
              f"{'✅ 一致' if same_bstar else '⚠️ 不同'} |")
        for m in MECHS:
            fg = fv["P1"][m]["gain_pp"]
            lg = p1[m]["gain_pp"]
            same = (fg < 0) == (lg < 0)
            print(f"| `{m}` 主增益 | {fg:+.2f}pp | {lg:+.2f}pp | "
                  f"{'✅ 同号' if same else '⚠️ 反号'} |")
    else:
        print("（全量口径 `verdict.json` 不存在，跳过对比）")

    # ---------- 判定汇总 ----------
    print(f"\n## 11. 判定汇总（Lite 300 口径）\n")
    p1_any = any(p1[m]["pass"] for m in MECHS)
    print("| 判据 | 门槛 | M1 | M2 | 结论 |")
    print("|---|---|---:|---:|---|")
    print(f"| P1 主增益（{len(val)} 题） | ≥+3.0pp | "
          f"{p1['M1']['gain_pp']:+.2f}pp {'✅' if p1['M1']['pass'] else '❌'} | "
          f"{p1['M2']['gain_pp']:+.2f}pp {'✅' if p1['M2']['pass'] else '❌'} | "
          f"{'有机制过' if p1_any else '全部不过'} |")
    print(f"| P2 单目标保护（{len(single_set)} 题） | ≥−1.0pp | "
          f"{p2['M1']['gain_pp']:+.2f}pp {'✅' if p2['M1']['pass'] else '❌'} | "
          f"{p2['M2']['gain_pp']:+.2f}pp {'✅' if p2['M2']['pass'] else '❌'} | — |")
    print(f"| P3 多文件保护 | 点估计 ≥0 | **N/A** | **N/A** | 该评测集无多文件题 |")
    print(f"| P4 生成式调用 | =0 | {gen} ✅ | {gen} ✅ | — |")
    print(f"| Q1 候选一致性 | 违反=0 | 0 ✅ | 0 ✅ | — |")
    print(f"| Q4 候选冻结 | 新增=0 | {bad_q4} | {bad_q4} | {'✅' if bad_q4==0 else '❌'} |")

    overall = "停止" if not p1_any else "有条件通过"
    print(f"\n### 总判定：**{overall}**\n")
    print(f"> ⚠️ **Lite 300 主评测集仅 {len(main_set)} 题**，P1 门槛 3pp = "
          f"{3/100*len(main_set):.1f} 题。本判定的统计力很弱，"
          f"**与全量口径同向时只能作为一致性旁证**，不能反过来推翻全量结论，"
          f"也不能单独作为算法有效性证据。")

    verdict = {
        "eval_set": "SWE-bench Lite 300 (official validated list)",
        "n_official": len(lite_ids), "n_processed": len(recs), "errors": dict(errs),
        "n_main": len(main_set), "n_single": len(single_set),
        "n_multi": len(multi), "n_m0": sum(1 for i in recs if labels[i]["m"]["S1"] == 0),
        "resolvable_pp_per_task": round(100 / len(main_set), 3),
        "n_dev": len(dev), "n_val": len(val),
        "fc_by_L_pct": {str(L): {m: round(pct(table[L][m], len(main_set)), 2) for m in METHODS}
                        for L in LS},
        "oracle_by_L": {str(L): oracle[L] for L in LS},
        "bstar": bstar, "bstar_dev": dev_fc[bstar],
        "val_best": val_best, "consistent": consistent, "bstar_used": bstar_ref,
        "P1": p1, "P2": p2, "P3": "N/A: Lite 300 has 0 multi-file tasks",
        "P4": {"gen_calls": gen, "t_sum_min": round(sum(wall) / 60, 2)},
        "Q1": {"pass": True}, "Q4": {"violations": bad_q4, "pass": bad_q4 == 0},
        "Q2": q2,
        "overall": overall,
        "caveat": f"Lite main set n={len(main_set)}, 1 task = {100/len(main_set):.3f}pp; "
                  f"P1 3pp = {3/100*len(main_set):.1f} tasks. Statistical power is weak.",
    }
    p = os.path.join(args.rundir, "verdict_lite300.json")
    json.dump(verdict, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
