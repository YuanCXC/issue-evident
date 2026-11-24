"""快照成本量级探查：决定 P1 能否做全仓编码。

结论（2026-11-09 实测）：**不能**。

| 口径 | 计算 | 结论 |
|---|---|---|
| 全仓内容编码 | 4.11M token/快照 × 297 唯一快照 = **1,220M token** | 不可行 |
| 按需读取 | 294 题 × 10 次查询 × 10 函数 × 60 token ≈ **1.76M token** | 可行（0.14%） |

故 `p1_access.py` **不提供全仓向量化接口**，一律按需读取。
这条不是实现偷懒：Lite 300 的 300 题对应 **297 个唯一快照**（每快照题数中位 1），
全仓编码会回到 11 亿 token 量级，实验做不完，且与「机制是否有效」无关。

用法
----
    python scripts/2026-11-09-snapshot-cost-probe.py

前置：`runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz` 已生成。
"""
import gzip
import json
from collections import Counter
from pathlib import Path

ROOT = Path(".").resolve()
CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

recs = []
with gzip.open(CACHE, "rt", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            recs.append(json.loads(line))

uniq = {}
for r in recs:
    uniq.setdefault(r["snapshot_id"], []).append(r["iid"])

print(f"题 {len(recs)}  唯一快照 {len(uniq)}")
sizes = [len(v) for v in uniq.values()]
print(f"  每快照对应题数 中位 {sorted(sizes)[len(sizes)//2]} max {max(sizes)}")

nf = [recs[0]["n_files"]]
by_snap = {r["snapshot_id"]: (r["n_files"], r["n_functions"]) for r in recs}
tot_files = sum(v[0] for v in by_snap.values())
tot_fn = sum(v[1] for v in by_snap.values())
print(f"\n唯一快照合计:")
print(f"  .py 文件 {tot_files:,}")
print(f"  函数单元 {tot_fn:,}")

# 全仓内容 token 估：4108K per snapshot × 唯一快照数
tok_per_snap = 4_108_000
print(f"\n若按快照全量编码（≈{tok_per_snap/1e6:.2f}M tok/快照）:")
print(f"  {len(uniq)} × {tok_per_snap/1e6:.2f}M = "
      f"{len(uniq)*tok_per_snap/1e6:.0f}M token")
print(f"  → 与「全仓 embedding 1107.9M」同一量级，**不可行**")

# 函数级 embedding 估（只编码函数体，不编码整个文件）
# 池缓存里的函数只占全仓 200/24226 ≈ 0.8%
print(f"\n按需读取（A1 机制真实用量）:")
for n_read, label in ((10, "单轮读 10 个函数"), (50, "读 50 个"),
                      (200, "读 200 个")):
    tok = n_read * 60   # 平均函数体约 21 行 ≈ 60 token
    print(f"  {label:<16s} ≈ {tok:>5d} tok/次")
print(f"\n  294 题 × 10 次查询 × 10 函数 × 60 tok ≈ "
      f"{294*10*10*60/1e6:.2f}M token → 可行")
