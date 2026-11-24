"""冻结池 U_200 的可达性上限：A0 读数必须做的拆分。

回答三个问题，全部只读 `runs/`：

1. gold 函数有多少落在 U_200 内？（Lite 300 主口径 S1）
2. 有多少题的 gold **一个都不在**池内？——这些题在任何 A0 机制下必失，
   与机制好坏无关，属信息权限而非能力。
3. 池内函数的表达力：跨度分布、字段清单（决定哪些论文机制物理上无法实现）。

用途：任何 A0 机制报告分数时，必须同时给出「池内可达 / 池内不可达」两档，
否则 28.2% 的结构性零分会被误读为机制能力。

用法
----
    python scripts/2026-11-09-pool-reachability.py

前置：`runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz` 已生成
（`python experiments/009-mechanism-library/code/pool_cache.py`）。

已核对：输出与 2026-11-09 权限审计逐位一致
（65.9% / 28.2% / 66.0% / 跨度中位 21 / `≤120` 占 94.9%）。
"""
import gzip
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

import evaluate as E
import pool as P

CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
lite = P.lite_ids()
gold = E.load_gold(lite)

pools = {}
with gzip.open(CACHE, "rt", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            pools[r["iid"]] = r["pool"]

print(f"缓存题 {len(pools)}")


def gs_of(iid):
    g, _ = E._best_target(gold[iid])
    return g


# 1) gold 池内可达性
tot = inn = 0
tasks_tot = tasks_in = tasks_all_in = 0
recall_pool = []
for iid, pool in pools.items():
    if iid not in gold:
        continue
    gs = gs_of(iid)
    if not gs:
        continue
    tasks_tot += 1
    pset = {(c["path"], c["qname"]) for c in pool}
    inn_n = len(gs & pset)
    tot += len(gs)
    inn += inn_n
    if inn_n:
        tasks_in += 1
    if inn_n == len(gs):
        tasks_all_in += 1
    recall_pool.append(inn_n / len(gs))

print(f"\n[1] gold 池内可达性")
print(f"  gold 函数 {tot}  池内 {inn} ({inn/tot:.1%})   审计称 65.9%")
print(f"  逐题池内召回 中位 {statistics.median(recall_pool):.3f} "
      f"均值 {statistics.mean(recall_pool):.3f}   审计称中位 1.000 均值 0.688")
print(f"  至少一个 gold 在池内 {tasks_in}/{tasks_tot} ({tasks_in/tasks_tot:.1%})")
print(f"  gold 全在池内 {tasks_all_in}/{tasks_tot} ({tasks_all_in/tasks_tot:.1%})")
print(f"  池内一个 gold 都没有 {tasks_tot-tasks_in}/{tasks_tot} "
      f"({(tasks_tot-tasks_in)/tasks_tot:.1%})   审计称 28.2%")

# 2) gold 全在池内且全在同一文件
same_file = 0
for iid, pool in pools.items():
    if iid not in gold:
        continue
    gs = gs_of(iid)
    if not gs:
        continue
    pset = {(c["path"], c["qname"]) for c in pool}
    if gs <= pset and len({p for p, _ in gs}) == 1:
        same_file += 1
print(f"\n[2] gold 全在池内且单文件 {same_file}/{tasks_tot} "
      f"({same_file/tasks_tot:.1%})   审计称 66.0%")

# 3) 跨度分布（所有池内函数，去重）
spans = []
for pool in pools.values():
    for c in pool:
        spans.append(c["end"] - c["start"] + 1)
spans.sort()
print(f"\n[3] 池内函数跨度 n={len(spans)}")
print(f"  中位 {statistics.median(spans):.0f} 均值 {statistics.mean(spans):.1f} "
      f"p90 {spans[int(0.9*(len(spans)-1))]} max {max(spans)}")
for cap in (40, 80, 120, 240):
    r = sum(1 for s in spans if s <= cap) / len(spans)
    print(f"  span<={cap}: {r:.1%}")

# 4) 文件数
nf = [len({c["path"] for c in pool}) for pool in pools.values()]
print(f"\n[4] 池内不同文件数 中位 {statistics.median(nf):.0f} "
      f"min {min(nf)} max {max(nf)}")
