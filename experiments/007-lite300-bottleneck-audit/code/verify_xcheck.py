"""交叉归因：最后两处必须核实的量（只读）。

  G. 文件内 >20 名后的 43 个函数，连「文件定位完美」也救不回来吗？
  H. 完美文件定位下仍无法在 K=10 全覆盖的题，缺口在哪一层？
"""
import json
import os
import statistics as st
from collections import Counter

WS = "E:/Code_Personal/Subject/evident"
RD = os.environ.get("XCHECK_RD",
                    os.path.join(WS, "runs/early-probes/007-预研/20261108T1838-xcheck"))
R002 = os.path.join(WS, "runs/early-probes/002/20261108T0117-mtcensus")

K_OUT = 20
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

print("=" * 76)
print("G. 文件内 >20 名后的 43 个函数：文件定位完美时能救回几个？")
print("=" * 76)
deep = [(r["iid"], g) for r in rows for g in r["per_gf"]
        if (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) > 20]
print(f"函数数：{len(deep)}，分布在 {len({i for i,_ in deep})} 题")
for m in ("FG10", "FG20"):
    k = sum(1 for _, g in deep if m in g["in_methods"])
    print(f"  {m}: {k}/{len(deep)} = {k/len(deep)*100:.1f}%")
print("\n→ 若 FG10 也接近 0，说明「文件内 >20」这批在纯词面排序下是真死区，")
print("  不是文件预算问题，只能靠新的判别信息。")

print("\n" + "=" * 76)
print("H. 完美文件定位下，K=10 仍无法全覆盖的 63-30=33 题，缺口在哪")
print("=" * 76)
fail = [i for i in main_set if not by_iid[i]["fc10"].get("FG10")]
ok = [i for i in main_set if by_iid[i]["fc10"].get("FG10")]
print(f"FG10 在 K=10 全覆盖：{len(ok)}/{len(main_set)}；失败 {len(fail)}/{len(main_set)}")

print("\n失败题的真实函数在 gold 文件内的名次（前 10 之外）分布：")
b = Counter()
for i in fail:
    for g in by_iid[i]["per_gf"]:
        ir = g["in_file_rank"] or 10**9
        if ir <= 10:
            b["文件内前 10（被 K=10 名额挤出）"] += 1
        elif ir <= 20:
            b["文件内 11–20"] += 1
        elif ir <= 50:
            b["文件内 21–50"] += 1
        else:
            b["文件内 >50"] += 1
for k in ("文件内前 10（被 K=10 名额挤出）", "文件内 11–20", "文件内 21–50", "文件内 >50"):
    print(f"  {k}: {b.get(k,0)}")

print("\n这些失败题里，是否有「即便给满 20 个名额也覆盖不了」的：")
fail20 = [i for i in fail if not by_iid[i]["fc"].get("FG20")]
print(f"  FG20 也失败：{len(fail20)}/{len(fail)} 题  ← 文件内前 20 都装不下真实函数")
print(f"  FG20 能救回：{len(fail)-len(fail20)} 题  ← 只是 K=10 → K=20 的名额问题")

print("\n进一步：FG20 也失败的那些题，真实函数在 gold 文件内的名次：")
c = Counter()
for i in fail20:
    for g in by_iid[i]["per_gf"]:
        ir = g["in_file_rank"] or 10**9
        c["≤10" if ir <= 10 else ("11–20" if ir <= 20 else ("21–50" if ir <= 50 else ">50"))] += 1
for k in ("≤10", "11–20", "21–50", ">50"):
    if c.get(k):
        print(f"  文件内 {k}: {c[k]}")
print(f"\n  这些题的真函数个数：{sum(len(by_iid[i]['per_gf']) for i in fail20)} 个，"
      f"分布在 {len(fail20)} 题")

print("\n" + "=" * 76)
print("I. 一个必须说清的口径差异：K=10 与 K=20 的排序完全不同")
print("=" * 76)
for m in ("G", "FF10", "F10", "FG10"):
    k10 = sum(1 for i in main_set if by_iid[i]["fc10"].get(m))
    k20 = sum(1 for i in main_set if by_iid[i]["fc"].get(m))
    print(f"  {m:<6} 完备覆盖@10 = {k10}/63 ({k10/63*100:5.1f}%)   "
          f"完备覆盖@20 = {k20}/63 ({k20/63*100:5.1f}%)")
print("\n注：K=10 与 K=20 不是同一排序截断，20 个名额还能覆盖 K=10 救不回的题。")
