"""对 403 归因做交叉核查：确认分箱是否结构性恒为零。"""
import json
import statistics as st
from collections import Counter, defaultdict

P = r"E:/Code_Personal/Subject/evident/runs/early-probes/006-预研/20261108T1555-attr/attr006.jsonl"
rows = [json.loads(l) for l in open(P, encoding="utf-8")]
items = [it for r in rows for it in r["items"]]

print(f"总实例 {len(items)}")

# 1) B1 名次 >200 是否恒真（结构性？）
b1 = [it["b1_rank"] for it in items if it.get("b1_rank")]
print(f"\n[1] B1 名次<=200 的实例数: {sum(1 for x in b1 if x <= 200)}  (池含 B1@200，故必为 0)")
print(f"    B1 名次中位 {st.median(b1):.0f}")

# 2) best_route_rank_full 分布（真正有信息量的量）
brf = [it["best_route_rank_full"] for it in items if it.get("best_route_rank_full")]
print(f"\n[2] 四路中最有利名次（best_route_rank_full）分布:")
for lo, hi in [(1, 200), (201, 500), (501, 1000), (1001, 2000), (2001, 5000), (5001, 10**9)]:
    c = sum(1 for x in brf if lo <= x <= hi)
    print(f"    {lo}-{hi if hi < 10**9 else 'inf'}: {c} ({c/len(brf)*100:.1f}%)")
print(f"    中位 {st.median(brf):.0f}")

# 3) 文件在 S0 的名次分布（区分 top10 / top50 / 更后）
print("\n[3] 真实文件在 S0 四视图 RRF 中的名次:")
buckets = Counter()
for it in items:
    r = it.get("s0_file_rank")
    if r is None:
        buckets["文件不在快照"] += 1
    elif r <= 10:
        buckets["<=10 (B0/B3 覆盖)"] += 1
    elif r <= 50:
        buckets["11-50 (仅 B2 覆盖)"] += 1
    else:
        buckets[">50 (无文件级入口)"] += 1
for k, v in buckets.most_common():
    print(f"    {k}: {v} ({v/len(items)*100:.1f}%)")

# 4) 文件内名次 <=20 的实例有多少（名额层是否真的不存在）
rip = [it["rank_in_path"] for it in items if it.get("rank_in_path")]
print(f"\n[4] 文件内名次分布: 中位 {st.median(rip):.0f}")
print(f"    文件内名次 <=20 的实例: {sum(1 for x in rip if x <= 20)}")
print(f"    文件内名次 <=50 的实例: {sum(1 for x in rip if x <= 50)}")

# 5) 交叉表：S0 文件名次档 × 文件内名次档
print("\n[5] 交叉表（行=S0 文件名次，列=文件内函数名次）")
def rb(r):
    if r is None: return "文件缺失"
    if r <= 10: return "S0<=10"
    if r <= 50: return "S0 11-50"
    return "S0>50"
def cb(r):
    if r is None: return "无"
    if r <= 20: return "内<=20"
    if r <= 100: return "内21-100"
    return "内>100"
cross = defaultdict(int)
for it in items:
    cross[(rb(it.get("s0_file_rank")), cb(it.get("rank_in_path")))] += 1
cols = ["内<=20", "内21-100", "内>100", "无"]
print("| 文件档 | " + " | ".join(cols) + " | 合计 |")
print("|---|---:|---:|---:|---:|")
for row in ["S0<=10", "S0 11-50", "S0>50", "文件缺失"]:
    cells = [cross.get((row, c), 0) for c in cols]
    if sum(cells) == 0: continue
    print(f"| {row} | " + " | ".join(str(x) for x in cells) + f" | {sum(cells)} |")

# 6) 词面线索按分箱交叉
print("\n[6] 词面零线索（名字与正文都零重合）按文件档分布")
z = Counter()
for it in items:
    if it.get("name_hit", 1) == 0 and it.get("body_token_hits", 1) == 0:
        z[rb(it.get("s0_file_rank"))] += 1
for k, v in z.most_common():
    print(f"    {k}: {v}")

# 7) 项目/仓库分布
print("\n[7] 403 任务的仓库分布（缺失实例视角）")
rp = Counter(r["repo"] for r in rows for _ in r["items"])
for k, v in rp.most_common():
    print(f"    {k}: {v}")
