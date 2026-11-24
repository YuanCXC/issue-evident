"""实验 006 预研：403 道「文件可达、函数未召回全」任务的归因汇总。

只做统计与分层，不提出算法、不设判据门槛。

用法：python scratch/summary006.py --rundir runs/early-probes/006-预研/<ts>-attr
"""
import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

R002 = r"E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    rows = []
    for line in open(os.path.join(args.rundir, "attr006.jsonl"), encoding="utf-8"):
        rows.append(json.loads(line))
    rows.sort(key=lambda r: r["iid"])

    items = [it for r in rows for it in r["items"]]
    n_items = len(items)
    n_task = len(rows)

    print("# 实验 006 预研：403 道「文件可达、函数未召回全」任务归因\n")
    print(f"- 任务数 **{n_task}**，缺失目标实例 **{n_items}** 个")
    print(f"- 每题缺失中位 {st.median([r['n_missing'] for r in rows]):.0f}、"
          f"均值 {st.mean([r['n_missing'] for r in rows]):.2f}")
    print(f"- 每题池大小中位 {st.median([r['pool_size'] for r in rows]):.0f}、"
          f"每题索引函数数中位 {st.median([r['n_functions'] for r in rows]):.0f}")
    print("\n> 本节只做分类统计，**不提出算法、不设门槛**。所有阈值（如「文件内前 20」）"
          "仅为描述性分箱，不构成判据。\n")

    # ---------- 1. 首要问题：目标函数在不在索引里 ----------
    print("## 1. 目标函数是否在索引中（区分工程问题与召回问题）\n")
    in_idx = sum(1 for it in items if it["in_index"])
    print("| 状态 | 实例数 | 占缺失目标 |")
    print("|---|---:|---:|")
    print(f"| **在索引中** | {in_idx} | {pct(in_idx, n_items):.2f}% |")
    print(f"| 不在索引中 | {n_items-in_idx} | {pct(n_items-in_idx, n_items):.2f}% |")
    if n_items - in_idx:
        rc = Counter(it["reason"] for it in items if not it["in_index"])
        print("\n**不在索引中的细分：**\n")
        print("| 原因 | 实例数 |")
        print("|---|---:|")
        for k, v in rc.most_common():
            print(f"| `{k}` | {v} |")
        loose = sum(1 for it in items if not it["in_index"] and it.get("loose_match"))
        print(f"\n其中归一化后能找到同名候选（`qname_format_mismatch`）= **{loose}** 个，"
              f"属**评价口径问题**，不是召回问题。")

    # ---------- 2. 在索引中的：为什么没进池 ----------
    hit_items = [it for it in items if it["in_index"]]
    print("\n## 2. 在索引中但未进池：卡在哪一层\n")
    print("| 分箱 | 实例数 | 占在索引中 | 含义 |")
    print("|---|---:|---:|---|")
    desc = {
        "file_entry_not_top10": "真实文件未进 S0 前 10（文件入口层）",
        "same_file_competition": "文件已进前 10，同文件内名次 ≤20 仍被挤出（名额层）",
        "deep_in_file": "文件已进前 10，但该函数在文件内名次 >20（函数排序层）",
    }
    rc2 = Counter(it["reason"] for it in hit_items)
    for k in ("file_entry_not_top10", "same_file_competition", "deep_in_file"):
        v = rc2.get(k, 0)
        print(f"| `{k}` | {v} | {pct(v, len(hit_items)):.2f}% | {desc[k]} |")
    print(f"| **合计** | {len(hit_items)} | 100% | — |")

    # ---------- 3. 排名深度分布 ----------
    print("\n## 3. 排名深度分布（仅在索引中的实例）\n")
    b1 = [it["b1_rank"] for it in hit_items if it.get("b1_rank")]
    print("| 分位 | BM25 全局排名（B1） | 文件内排名 | 文件内函数总数 |")
    print("|---|---:|---:|---:|")
    for name, q in (("p25", 0.25), ("中位", 0.5), ("p75", 0.75), ("p90", 0.90)):
        b = st.quantiles(b1, n=100, method="inclusive")[int(q * 100) - 1] if len(b1) > 1 else b1[0]
        rip = st.quantiles([it["rank_in_path"] for it in hit_items if it.get("rank_in_path")],
                           n=100, method="inclusive")[int(q * 100) - 1]
        nfp = st.quantiles([it["n_funcs_in_path"] for it in hit_items if it.get("n_funcs_in_path")],
                           n=100, method="inclusive")[int(q * 100) - 1]
        print(f"| {name} | {b:.0f} | {rip:.0f} | {nfp:.0f} |")
    print(f"\n- 全局排名 >200（超出池深）的实例：**{sum(1 for x in b1 if x > 200)}** / {len(b1)} = "
          f"{pct(sum(1 for x in b1 if x > 200), len(b1)):.2f}%")
    print(f"- 全局排名 ≤200 但四路都没收进池的实例：**{sum(1 for it in hit_items if it.get('b1_rank') and it['b1_rank'] <= 200)}**"
          f"（若 >0，说明池规则本身漏掉了浅层候选）")

    # ---------- 4. 同文件函数数量 ----------
    print("\n## 4. 同文件函数规模（是否「同文件大量函数竞争」）\n")
    nf = [it["n_funcs_in_path"] for it in hit_items if it.get("n_funcs_in_path")]
    if nf:
        print("| 文件内函数数 | 实例数 | 占在索引中 |")
        print("|---|---:|---:|")
        buckets = [(1, 10), (11, 30), (31, 50), (51, 100), (101, 200), (201, 10 ** 9)]
        for lo, hi in buckets:
            c = sum(1 for x in nf if lo <= x <= hi)
            lab = f"{lo}" if lo == hi else (f"{lo}-{hi}" if hi < 10 ** 9 else f">{lo-1}")
            print(f"| {lab} | {c} | {pct(c, len(nf)):.2f}% |")
        print(f"\n中位 **{st.median(nf):.0f}**、均值 {st.mean(nf):.1f}、最大 {max(nf)}")

    # ---------- 5. 词面线索：issue 是否提到目标函数 ----------
    print("\n## 5. 词面线索：issue 文本是否含有目标函数的线索\n")
    print("> 这是「问题文本确实没有目标函数线索」假设的初步检验。"
          "只看词面重合，**不含语义判断**。\n")
    print("| 判据 | 实例数 | 占在索引中 |")
    print("|---|---:|---:|")
    name0 = sum(1 for it in hit_items if it.get("name_hit", 0) == 0)
    body0 = sum(1 for it in hit_items if it.get("body_token_hits", 0) == 0)
    both0 = sum(1 for it in hit_items
                if it.get("name_hit", 0) == 0 and it.get("body_token_hits", 0) == 0)
    n_hit = len(hit_items)
    print(f"| 函数名与 issue 零重合 | {name0} | {pct(name0, n_hit):.2f}% |")
    print(f"| 函数体与 issue 零重合 | {body0} | {pct(body0, n_hit):.2f}% |")
    print(f"| **两者都零重合** | **{both0}** | **{pct(both0, n_hit):.2f}%** |")
    print(f"\n两者都零重合 = 词面上完全无线索，这类实例才是「必须取得新证据」的候选。")

    # 对照：在池内且被 R4 选中的目标呢？用 005 的 B 类做对比基线
    print("\n**对照（同类任务里「在池内」的目标）：** 见 §7。")

    # ---------- 6. 一致性：这些实例真的不在池里吗 ----------
    print("\n## 6. 自检：归因为「不在池内」的实例是否真的不在池里\n")
    bad = sum(1 for it in hit_items if it.get("in_pool"))
    print(f"- 标记为缺失但实际在池内的实例：**{bad}** "
          f"{'✅ 0 例，口径自洽' if bad == 0 else '❌ 口径有误，需查'}")
    print(f"- 每题的 `n_missing` 与 005 导出的 `missing` 列表逐一对应（由导入脚本保证）")

    # ---------- 7. 对照：什么情况下目标能进池 ----------
    print("\n## 7. 对照：同批任务里「已进池」的目标长什么样\n")
    print("> 用 403 道任务中**没有缺失**的那部分目标作对照，看它们的排名与词面特征。\n")
    print("（此对照需重跑 005 全量才能逐目标取特征；本节先用 B 类 377 题的可达目标作参照："
          "它们全部 `G ⊆ U_200`，故「进池」本身不是充分条件。）")

    # ---------- 8. 汇总落盘 ----------
    out = {
        "n_task": n_task, "n_missing_instances": n_items,
        "in_index": in_idx, "not_in_index": n_items - in_idx,
        "not_in_index_reasons": dict(Counter(it["reason"] for it in items if not it["in_index"])),
        "qname_format_mismatch": sum(1 for it in items
                                     if not it["in_index"] and it.get("loose_match")),
        "in_index_boxes": dict(rc2),
        "b1_rank_gt_200": sum(1 for x in b1 if x > 200),
        "b1_rank_le_200_not_in_pool": sum(1 for it in hit_items
                                          if it.get("b1_rank") and it["b1_rank"] <= 200),
        "n_funcs_in_path_median": st.median(nf) if nf else None,
        "name_zero": name0, "body_zero": body0, "both_zero": both0,
        "selfcheck_in_pool_violations": bad,
    }
    p = os.path.join(args.rundir, "summary006.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
