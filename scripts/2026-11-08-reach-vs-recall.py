#!/usr/bin/env python
"""离线重算：reach（可达量）与 recall（真实召回）必须分开。

背景
----
曾把「gold 是否落进读取集合」（reach）当成「输出 top-10 是否命中」（recall）
汇报，得出「免费策略吃掉基线缺口 66.3%」的错误结论。本脚本给出正确口径。

方法定义（与 experiments/007-lite300-bottleneck-audit/code/xcheck_l3.py 一致）
--------------------------------------------------------------------------
G        全仓函数分排序取前 10
F{N}     取 S0 前 N 个文件，文件内函数仍按全仓分数排序取前 10     ← 文件优先
FF{N}    R4 型：按文件最高分排文件后逐文件输出（005 的 B*）
FR{N}    R5 型：S0 文件序轮转分配名额
FG{N}    oracle：已知 gold 文件，文件内按分数取前 N

reach    mean_over_tasks( min(10, 命中数) / m )   ← 完美选择器上界
recall   mean_over_tasks( 实际命中数 / m )         ← 真实选择结果

数据源
------
runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl（294 题，逐题逐方法结果）
data/处理数据/公开基准/swebenchlitevalidated.json（Lite 300 id）
零 API 调用。

注意
----
runs/early-probes/007-预研/20261108T1651-bottleneck/bottleneck_lite300.jsonl 的
file_ranks 与 per_file_index 字段已损坏（294 行全部只剩单条垃圾键
"a\\u0000s"），任何基于该文件的文件规模计算一律作废。

用法
----
    python scripts/2026-11-08-reach-vs-recall.py
"""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XCHECK = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
LITE = ROOT / "data/处理数据/公开基准/swebenchlitevalidated.json"

NB = (1, 3, 5, 10, 20)
FAM = ["G"] + [f"{p}{n}" for n in NB for p in ("F", "FF", "FR")]


def load():
    lite = set(json.loads(LITE.read_text(encoding="utf-8"))["instance_ids"])
    rows = []
    with XCHECK.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["iid"] not in lite:
                continue
            d["_m"] = len([g for g in (d.get("per_gf") or [])
                           if g.get("global_rank") is not None])
            if d["_m"]:
                rows.append(d)
    return rows


def reach(sub, pred):
    """完美选择器上界：平均 min(10, 命中数)/m。"""
    return statistics.mean(
        min(10, sum(1 for g in d["per_gf"] if pred(g))) / d["_m"] for d in sub)


def recall(sub, key):
    """真实选择结果：平均 实际命中数/m。"""
    return statistics.mean(
        (d.get("hit10") or {}).get(key, 0) / d["_m"] for d in sub)


def ndcg(sub, key):
    return statistics.mean((d.get("ndcg10") or {}).get(key, 0) for d in sub)


def fc(sub, key):
    return sum(1 for d in sub if (d.get("fc10") or {}).get(key)) / len(sub)


def main() -> int:
    rows = load()
    multi = [d for d in rows if d["_m"] >= 2]
    single = [d for d in rows if d["_m"] == 1]
    print(f"题数 {len(rows)}  多目标 {len(multi)}  单目标 {len(single)}\n")

    groups = [("全部 294 题", rows), ("多目标 63 题", multi), ("单目标 231 题", single)]

    # 一、真实在线方法与 reach 上界
    for tag, sub in groups:
        print("=" * 74)
        print(f"{tag}：{len(sub)} 题 / {sum(d['_m'] for d in sub)} gold")
        print("=" * 74)
        print(f"{'方法':<8s} {'召回@10':>9s} {'NDCG@10':>9s} {'完整覆盖@10':>11s}")
        for m in FAM + ["FG10"]:
            print(f"{m:<8s} {recall(sub, m):8.2%} {ndcg(sub, m):8.4f} {fc(sub, m):10.2%}")
        print("\n  reach 上界（完美选择器）:")
        for name, pred in (
            ("全仓 top-10", lambda g: g["global_rank"] <= 10),
            ("全仓 top-50", lambda g: g["global_rank"] <= 50),
            ("全仓 top-200", lambda g: g["global_rank"] <= 200),
            ("top-10 文件全读", lambda g: g.get("file_rank") is not None and g["file_rank"] <= 10),
            ("top-20 文件全读", lambda g: g.get("file_rank") is not None and g["file_rank"] <= 20),
        ):
            print(f"    {name:<16s} {reach(sub, pred):8.2%}")
        print()

    # 二、核心判定
    print("=" * 74)
    print("核心判定（多目标 63 题）")
    print("=" * 74)
    g = recall(multi, "G")
    best = max(FAM, key=lambda m: recall(multi, m))
    rb = recall(multi, best)
    print(f"  基线 G                       {g:7.2%}")
    print(f"  最强免费在线 {best:<6s}         {rb:7.2%}  ({(rb-g)*100:+.1f}pp)")
    print(f"  → 吃掉基线缺口                {(rb-g)/(1-g):7.2%}")
    print(f"  oracle 文件定位 FG10         {recall(multi,'FG10'):7.2%}")
    print(f"  前10文件内完美分配（上界）    "
          f"{reach(multi, lambda x: x.get('file_rank') is not None and x['file_rank']<=10):7.2%}")
    print(f"  → 纯分配决策可争取            "
          f"{(reach(multi, lambda x: x.get('file_rank') is not None and x['file_rank']<=10)-rb)*100:+.1f}pp")

    # 三、FF10 失败归因
    print("\n" + "=" * 74)
    print("最强免费基线 FF10 失败归因（多目标 63 题）")
    print("=" * 74)
    lay = collections.Counter()
    for d in multi:
        if (d.get("hit10") or {}).get("FF10", 0) == d["_m"]:
            lay["完全成功"] += 1
            continue
        flags = [g2.get("file_rank") is not None and g2["file_rank"] <= 10
                 for g2 in d["per_gf"]]
        lay["A 文件已全在前10，仅名额分配损失" if all(flags)
            else "B 部分文件在前10" if any(flags)
            else "C 文件未进前10（定位失败）"] += 1
    for k in sorted(lay):
        print(f"  {k:<34s} {lay[k]:3d} 题 = {lay[k]/len(multi):6.1%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
