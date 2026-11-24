"""交叉归因的补充派生量（只读）。

补 summarize_xcheck.py 未覆盖、但用户四项要求里明确要的：
  A. R4 在「L3 涉及的任务」上的实际命中与遗漏
  B. 函数级召回 → 题目级全覆盖 的换算（两个指标是否同向）
  C. 文件定位完美时的上界与实际方法的差距
  D. 文件内 >20 名之后是不是死区
  E. 用户优先级 ①②④：函数召回@10、NDCG@10、完整覆盖@10
"""
import json
import math
import os
import statistics as st
from collections import Counter

WS = "E:/Code_Personal/Subject/evident"
R002 = os.path.join(WS, "runs/early-probes/002/20261108T0117-mtcensus")

# 默认指向本节所用运行目录；换运行目录请改这一行或用环境变量 XCHECK_RD
RD = os.environ.get("XCHECK_RD",
                    os.path.join(WS, "runs/early-probes/007-预研/20261108T1838-xcheck"))

K_OUT = 20
MB = (1, 3, 5, 10, 20)
R005 = ["R1p", "R4p", "R5p"]
ONLINE = (["G"] + [f"{p}{n}" for n in MB for p in ("F", "FF", "FR")] + R005)
ORACLE = ["FG10", "FG20"]

rows = []
for line in open(os.path.join(RD, "xcheck_l3.jsonl"), encoding="utf-8"):
    r = json.loads(line)
    if "error" in r:
        continue
    rows.append(r)
by_iid = {r["iid"]: r for r in rows}

labels = {}
for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
    d = json.loads(line)
    labels[d["iid"]] = d

main_set = sorted([i for i in by_iid if 2 <= labels[i]["m"]["S1"] <= K_OUT])
single_set = sorted([i for i in by_iid if labels[i]["m"]["S1"] == 1])
all_set = sorted(by_iid)
NGOLD = sum(len(r["per_gf"]) for r in rows)
NGOLD_MAIN = sum(len(by_iid[i]["per_gf"]) for i in main_set)
NGOLD_SINGLE = sum(len(by_iid[i]["per_gf"]) for i in single_set)


def rec20(m):
    return sum(1 for r in rows for g in r["per_gf"] if m in g["in_methods"])


def fc20(m, ids):
    return sum(1 for i in ids if by_iid[i]["fc"].get(m))


def hit10(m, ids):
    return sum(by_iid[i]["hit10"].get(m, 0) for i in ids)


def fc10(m, ids):
    return sum(1 for i in ids if by_iid[i]["fc10"].get(m))


def ndcg10(m, ids):
    if not ids:
        return 0.0
    return st.mean([by_iid[i]["ndcg10"].get(m, 0.0) for i in ids])


# L3 涉及任务
l3_tasks = sorted([r["iid"] for r in rows
                   if any((g["file_rank"] or 10**9) <= 10 and not g["in_pool100"]
                          for g in r["per_gf"])])
l3_main = [i for i in l3_tasks if i in set(main_set)]

print("=" * 78)
print("E. 用户优先级 ①②④ 的口径（分母 = 主评测集 63 题内的真实函数）")
print("=" * 78)
print(f"\n{'方法':<8}{'函数召回@10':>18}{'函数 NDCG@10':>16}{'完备覆盖@10':>16}")
print("-" * 60)
best_first = ["FF10", "FG10", "R4p", "F10", "R1p", "G", "F20", "FR5"]
for m in best_first:
    if m not in ONLINE and m not in ORACLE:
        continue
    r10 = hit10(m, main_set)
    print(f"{m:<8}{r10:>7}/{NGOLD_MAIN:<10}{ndcg10(m, main_set):>12.4f}    "
          f"{fc10(m, main_set):>6}/{len(main_set):<5}")

print(f"\n分母：主评测集（{len(main_set)} 题）内共 {NGOLD_MAIN} 个真实函数；"
      f"全部 {len(all_set)} 题共 {NGOLD} 个")
print("注：函数召回@10 = 命中真实函数数 / 该子集内真实函数总数；"
      "多函数题只命中 1 个也算部分召回。完备覆盖@10 只统计题目全命中。")

print("\n全 294 题口径（含 m=1）复核：")
print(f"{'方法':<8}{'函数召回@10':>18}{'NDCG@10':>12}{'完备覆盖@10':>14}")
print("-" * 54)
for m in ("FF10", "FG10", "R4p", "F10", "G"):
    print(f"{m:<8}{hit10(m, all_set):>7}/{NGOLD:<10}"
          f"{ndcg10(m, all_set):>10.4f}    {fc10(m, all_set):>6}/{len(all_set):<5}")

print("\n" + "=" * 78)
print("A. R4 在 L3 涉及的任务上")
print("=" * 78)
print(f"L3 涉及题数（全 294）：{len(l3_tasks)}；其中主评测集：{len(l3_main)}；"
      f"m=1：{len([i for i in l3_tasks if labels[i]['m']['S1'] == 1])}")
print(f"\n{'方法':<8}{'L3题全覆盖@20':>16}{'全294题':>12}{'主评测集':>12}")
print("-" * 50)
for m in ("G", "R4p", "FF10", "F10", "FG20"):
    print(f"{m:<8}{fc20(m,l3_main):>8}/{len(l3_main):<7}"
          f"{fc20(m,l3_tasks):>7}/{len(l3_tasks):<4}{fc20(m,main_set):>7}/{len(main_set):<4}")

print("\nL3 题上 R4p 相对 G 的配对差：")
imp = reg = tie = 0
for i in l3_main:
    g = bool(by_iid[i]["fc"].get("G"))
    r4 = bool(by_iid[i]["fc"].get("R4p"))
    if r4 and not g:
        imp += 1
    elif g and not r4:
        reg += 1
    else:
        tie += 1
print(f"  改善 {imp} / 退化 {reg} / 持平 {tie}（共 {len(l3_main)}）")

print("\n" + "=" * 78)
print("B. 函数级召回 vs 题目级全覆盖：是否同向")
print("=" * 78)
pairs = [(m, rec20(m), fc20(m, main_set)) for m in ONLINE]
print(f"\n{'方法':<8}{'函数召回@20':>14}{'主集全覆盖@20':>16}")
print("-" * 40)
for m, r_, f_ in sorted(pairs, key=lambda x: -x[1]):
    print(f"{m:<8}{r_:>8}/372{f_:>12}/63")

xs = [p[1] for p in pairs]
ys = [p[2] for p in pairs]
xs_r = {v: i for i, v in enumerate(sorted(set(xs)))}
ys_r = {v: i for i, v in enumerate(sorted(set(ys)))}
a = [xs_r[v] for v in xs]
b = [ys_r[v] for v in ys]
ma, mb = st.mean(a), st.mean(b)
num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
print(f"\nSpearman(函数召回@20, 题目全覆盖@20) = {num/den:+.4f}  (n={len(pairs)}，手算秩相关)")
print(f"  G    召回 {rec20('G')}/372，全覆盖 {fc20('G',main_set)}/63")
print(f"  FF10 召回 {rec20('FF10')}/372，全覆盖 {fc20('FF10',main_set)}/63")
print("→ 召回高不代表全覆盖高，二者接近正交。")

print("\n" + "=" * 78)
print("C. 文件定位完美时的上界（FG20）与实际最好方法")
print("=" * 78)
print(f"FG20（gold 文件已知）：召回 {rec20('FG20')}/372、全覆盖 {fc20('FG20',main_set)}/63")
print(f"FF10（最好在线）    ：召回 {rec20('FF10')}/372、全覆盖 {fc20('FF10',main_set)}/63")
print(f"差距：函数 {rec20('FG20')-rec20('FF10')} 个、题目 "
      f"{fc20('FG20',main_set)-fc20('FF10',main_set)} 题")

print("\n" + "=" * 78)
print("D. 文件内 >20 名之后是不是死区")
print("=" * 78)
deep = [g for r in rows for g in r["per_gf"]
        if (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) > 20]
print(f"该区函数数：{len(deep)}")
alive = [(m, sum(1 for g in deep if m in g["in_methods"])) for m in ONLINE]
alive = [(m, k) for m, k in alive if k]
if alive:
    for m, k in alive:
        print(f"  {m}: {k}/{len(deep)}")
else:
    print("  全部 19 个在线方法：0/43 —— 完全死区")
rk = [g["global_rank"] for g in deep if g["global_rank"]]
print(f"\n全仓名次：中位 {st.median(rk):.0f}、最小 {min(rk)}、最大 {max(rk)}")
cnt = Counter("≤100" if x <= 100 else ("101–500" if x <= 500 else
            ("501–2000" if x <= 2000 else ">2000")) for x in rk)
for k in ("≤100", "101–500", "501–2000", ">2000"):
    print(f"  {k}: {cnt.get(k,0)}")

print("\n" + "=" * 78)
print("F. 文件预算的性价比（主评测集 63 题，K=10 口径）")
print("=" * 78)
print(f"\n{'N':>3}  {'F{N} 覆盖@10':>14}{'FF{N} 覆盖@10':>15}{'FR{N} 覆盖@10':>15}")
for n in MB:
    print(f"{n:>3}  {fc10(f'F{n}',main_set):>8}/63    "
          f"{fc10(f'FF{n}',main_set):>8}/63    {fc10(f'FR{n}',main_set):>8}/63")
print(f"{'—':>3}  {'全仓 G':>14}{fc10('G',main_set):>8}/63")

