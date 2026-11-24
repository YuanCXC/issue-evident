"""gold 口径回归校验：确认 evaluate 用预注册主口径 S1，且与 001 逐题一致。

背景
----
`evaluate.py` 曾在 2026-11-09 之前按 `("S4","S3","S2","S1")` 顺序取目标集，
于是 294 题全部取到 S4（顶层，敏感性**下界**），而预注册主口径是 **S1**
（每 hunk 取最小命中符号，并列全收）。两者在 74/294 题上目标集不同
（多收 84 个、漏 17 个），完整覆盖判定翻转 13 题。

本脚本是那次修正的回归测试：

1. `evaluate.load_gold` 的 gold 函数总数必须是 **372**（S1）；
2. 与 `runs/early-probes/001/.../results.jsonl` 的 `gold_fn_count` 必须 **300/300 一致**；
3. 重算 M0，召回必须是 **34.16%**（若变回 35.37% 说明口径又偏了）。

用法
----
    python scripts/2026-11-09-gold-caliber-check.py

任一项不符即说明评测口径被改动，**不得继续用该批产物做机制比较**。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

import evaluate as E
import pool as P
import pool_cache as PC

lite = P.lite_ids()
gold = E.load_gold(lite)
print(f"load_gold: {len(gold)} 题")
print(f"  函数级 {sum(1 for g in gold.values() if g['function_level'])}")
print(f"  gold 函数总数 {sum(g['m'] for g in gold.values())}")

# 与 001 落盘的 gold_fn_count 逐题比对
R001 = ROOT / "runs/early-probes/001/20261108T005219-abfa3464/results.jsonl"
c001 = {}
with R001.open(encoding="utf-8") as f:
    for line in f:
        d = json.loads(line)
        c001[d["iid"]] = d.get("gold_fn_count")
same = diff = 0
bad = []
for iid, g in gold.items():
    if iid not in c001:
        continue
    if c001[iid] == g["m"]:
        same += 1
    else:
        diff += 1
        bad.append((iid, c001[iid], g["m"]))
print(f"\n与 001 gold_fn_count 对齐: 一致 {same} 不一致 {diff}")
for b in bad[:8]:
    print("  ", b)

# 重算 M0
print("\n重算 M0（池内 top-10）…")
per_task = {}
for n, iid in enumerate(sorted(gold), 1):
    cp = PC.CachedPool(iid)
    pred = [(c["path"], c["qname"]) for c in cp.pool(200)[:10]]
    per_task[iid] = E.evaluate_one(gold[iid], pred)
    if n % 150 == 0:
        print(f"  {n}/{len(gold)}")

agg = E.aggregate(per_task)
print("\n== M0 修正后 ==")
print(f"  文件级 n={agg['n_file_level']} MRR {agg['file_mrr']:.4f} 命中@10 {agg['file_hit@10']:.2%}")
print(f"  函数级 n={agg['n_function_level']} 召回@10 {agg['recall@10']:.2%} "
      f"NDCG@10 {agg['ndcg@10']:.4f} 覆盖@10 {agg['full@10']:.2%}")
print(f"  命中 {agg['total_hits']}/{agg['total_gold']}")
print("\n== 分层 ==")
for k, v in E.stratified(per_task).items():
    if "recall@10" in v:
        print(f"  {k:<10s} n={v['n']:<3d} 召回 {v['recall@10']:.2%} 覆盖 {v['full@10']:.2%}")
    else:
        print(f"  {k:<10s} n={v['n']:<3d} 文件MRR {v['file_mrr']:.4f}")
