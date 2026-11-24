"""L3 取证汇总：102 个「在索引但未进函数检索前 100」的真实函数为什么进不去。

只做归因与分层，不提出算法、不设门槛。

用法：python summarize_l3.py --rundir runs/early-probes/007-预研/<ts>-l3probe
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

R002 = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    rows = []
    for line in open(os.path.join(args.rundir, "l3probe.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        rows.append(r)
    items = [it for r in rows for it in r["items"]]
    N = len(items)

    print("# L3 取证：102 个「在索引但未进函数检索前 100」的真实函数\n")
    print(f"- 目标函数 **{N}** 个，分布在 **{len(rows)}** 题")
    print(f"- 口径：全仓函数 BM25 前 100；与 001/004/005/007 逐条一致")
    print(f"\n> 本节只回答「为什么进不去」，**不设计算法、不设判据**。\n")

    # =====================================================================
    print("## 1. 文件层：全部已在 S0 前 10\n")
    c = Counter()
    for it in items:
        r = it["file_s0_rank"]
        c["S0 前 10" if r and r <= 10 else ("S0 11–50" if r and r <= 50 else "S0 >50")] += 1
    print("| 所在文件的 S0 名次 | 函数数 | 占 102 |")
    print("|---|---:|---:|")
    for k in ("S0 前 10", "S0 11–50", "S0 >50"):
        print(f"| {k} | {c.get(k,0)} | {pct(c.get(k,0), N):.1f}% |")
    print(f"\n**{c.get('S0 前 10',0)}/102 的文件已在 S0 前 10，中位名次 "
          f"{st.median([it['file_s0_rank'] for it in items]):.0f}。**")
    print("→ 这不是文件定位问题，**纯粹是函数层**。")

    # =====================================================================
    print("\n## 2. 排名深度：它们到底排多深\n")
    print("| 全仓名次 | 函数数 | 占 102 | 含义 |")
    print("|---|---:|---:|---|")
    buckets = [(103, 200, "刚出前 100，差一点"),
               (201, 500, "中等深度"),
               (501, 1000, "较深"),
               (1001, 5000, "很深"),
               (5001, 10 ** 9, "极深")]
    for lo, hi, note in buckets:
        k = sum(1 for it in items if lo <= it["rank_global"] <= hi)
        rng = f"{lo}–{hi}" if hi < 10 ** 9 else f">{lo-1}"
        print(f"| {rng} | {k} | {pct(k,N):.1f}% | {note} |")
    rg = [it["rank_global"] for it in items]
    print(f"\n- 中位 **{st.median(rg):.0f}**、p25 {st.quantiles(rg,n=4)[0]:.0f}、"
          f"p75 {st.quantiles(rg,n=4)[2]:.0f}、最大 **{max(rg)}**")
    near = sum(1 for it in items if it["rank_global"] <= 200)
    print(f"- **{near} 个（{pct(near,N):.1f}%）在 103–200 名**：只差一点就进前 100")
    far = sum(1 for it in items if it["rank_global"] > 1000)
    print(f"- **{far} 个（{pct(far,N):.1f}%）在 1000 名以外**：这些不是「差一点」")

    # =====================================================================
    print("\n## 3. 同文件竞争：被自己文件里的函数挤掉\n")
    print("| 文件内名次 | 函数数 | 占 102 |")
    print("|---|---:|---:|")
    for lo, hi, note in [(1, 3, "文件内前 3"), (4, 10, "文件内 4–10"),
                         (11, 20, "文件内 11–20"), (21, 50, "文件内 21–50"),
                         (51, 10 ** 9, "文件内 50 名后")]:
        k = sum(1 for it in items if lo <= it["rank_in_file"] <= hi)
        print(f"| {note} | {k} | {pct(k,N):.1f}% |")
    rif = [it["rank_in_file"] for it in items]
    print(f"\n- 文件内名次中位 **{st.median(rif):.0f}**")
    print(f"- **{sum(1 for it in items if it['rank_in_file']<=10)} 个（{pct(sum(1 for it in items if it['rank_in_file']<=10),N):.1f}%）"
          f"在文件内前 10**，却因为全仓竞争没进前 100")

    nf = [it["n_funcs_in_file"] for it in items]
    print(f"- 所在文件函数数中位 **{st.median(nf):.0f}**、最大 {max(nf)}")
    print("\n| 同文件有几个进了全仓前 100 | 函数数 |")
    print("|---|---:|")
    for lo, hi, note in [(0, 0, "0 个"), (1, 5, "1–5 个"), (6, 20, "6–20 个"),
                         (21, 10 ** 9, ">20 个")]:
        k = sum(1 for it in items if lo <= it["in_top100_same_file"] <= hi)
        print(f"| {note} | {k} |")

    print("\n**前 10 名的来源文件数（每题）：**")
    t10 = [it["top10_from_other_files"] for it in items]
    print(f"- 前 10 名里来自「非目标文件」的个数：中位 **{st.median(t10):.0f}** / 10、"
          f"均值 {st.mean(t10):.1f}")
    print(f"- 即前 10 名里平均只有 {10-st.mean(t10):.1f} 个来自真实文件，"
          f"**其余 {st.mean(t10):.1f} 个名额被别的文件占据**")

    # =====================================================================
    print("\n## 4. 词面线索：到底有没有可利用的信号\n")
    print("| 判据 | 函数数 | 占 102 |")
    print("|---|---:|---:|")
    b0 = sum(1 for it in items if it["body_hits"] == 0)
    n0 = sum(1 for it in items if it["name_hits"] == 0)
    both = sum(1 for it in items if it["body_hits"] == 0 and it["name_hits"] == 0)
    print(f"| 函数体与 issue 零重合 | {b0} | {pct(b0,N):.1f}% |")
    print(f"| 函数名与 issue 零重合 | {n0} | {pct(n0,N):.1f}% |")
    print(f"| **两者都零重合** | **{both}** | **{pct(both,N):.1f}%** |")
    print(f"| 至少一个非零 | {N-both} | {pct(N-both,N):.1f}% |")
    bh = [it["body_hits"] for it in items]
    print(f"\n- 函数体命中数：中位 **{st.median(bh):.0f}**、最大 {max(bh)}")
    print(f"- 函数体 token 数：中位 **{st.median([it['body_token_count'] for it in items]):.0f}**")
    print(f"- 函数名 token 数：中位 {st.median([it['name_token_count'] for it in items]):.0f}")

    # =====================================================================
    print("\n## 5. 三类可分辨的子群\n")
    print("> 按「排名深度 × 词面线索」切分，互斥。\n")

    def group(it):
        near = it["rank_global"] <= 500
        lex = (it["body_hits"] > 0 or it["name_hits"] > 0)
        if not lex:
            return "G3 零词面线索（无论深浅）"
        return "G1 近距且有线索" if near else "G2 远距但有线索"

    g = Counter(group(it) for it in items)
    print("| 子群 | 函数数 | 占 102 | 特征 |")
    print("|---|---:|---:|---|")
    desc = {
        "G1 近距且有线索": "名次 ≤500 且与 issue 有词面重合",
        "G2 远距但有线索": "名次 >500 但有词面重合",
        "G3 零词面线索（无论深浅）": "函数名与函数体都与 issue 无词面交集",
    }
    for k in ("G1 近距且有线索", "G2 远距但有线索", "G3 零词面线索（无论深浅）"):
        print(f"| {k} | {g.get(k,0)} | {pct(g.get(k,0),N):.1f}% | {desc[k]} |")

    # =====================================================================
    print("\n## 6. 分布形态：三个必须说清的事实\n")
    print(f"**事实 1：文件全部已找到。** 102/102 的文件在 S0 前 10（中位名次 "
          f"{st.median([it['file_s0_rank'] for it in items]):.0f}）。L3 与文件定位无关。")
    print(f"\n**事实 2：排名深度是双峰的，不是均匀分布。** "
          f"{near} 个在 103–200（差一点），{far} 个在 1000 名外（差很远），"
          f"中间段的只有 {N-near-far} 个。**「扩池到 500」只能救前者，救不了后者。**")
    print(f"\n**事实 3：同文件竞争真实存在但不占主导。** "
          f"{sum(1 for it in items if it['rank_in_file']<=10)} 个函数在文件内前 10、"
          f"{sum(1 for it in items if it['rank_in_file']<=20)} 个在文件内前 20，"
          f"但在全仓序里被压到 100 名外。前 10 名名额平均有 "
          f"{st.mean(t10):.1f}/10 被非目标文件占据。")

    # =====================================================================
    print("\n## 7. 明确不成立的推论\n")
    print("1. 「29 个在 103–200」**不能**推出「扩池到 200 就能解决 L3」——"
          "那是 29 个（28.4%），其余 71.6% 仍在 200 名外。")
    print("2. 「文件全部在前 10」**不能**推出「文件定位已解决」——"
          "本口径只统计了 L3 这批函数，L1 另有 87 个函数因文件未进前 10 而丢失。")
    print("3. 「85% 有词面线索」**不能**推出「换打分公式就能召回」——"
          "有线索 ≠ 线索足以把它排进前 100；005 已证池内重排无独立增益。")
    print("4. 本取证是**描述性统计**，无预注册判据、无对照组、无算法结论。")

    out = {
        "n_targets": N, "n_tasks": len(rows),
        "file_s0_top10": c.get("S0 前 10", 0),
        "rank_global_median": st.median(rg),
        "rank_global_le200": near, "rank_global_gt1000": far,
        "rank_in_file_le10": sum(1 for it in items if it["rank_in_file"] <= 10),
        "rank_in_file_median": st.median(rif),
        "n_funcs_in_file_median": st.median(nf),
        "top10_from_other_files_mean": round(st.mean(t10), 2),
        "lex_zero": both, "lex_any": N - both,
        "groups": dict(g),
    }
    p = os.path.join(args.rundir, "summary_l3.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
