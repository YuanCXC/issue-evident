"""主评测集 63 题的三段分解 + 一个必须自查的定义性陷阱（只读）。

陷阱：FG{N} 定义为「gold 文件内按全仓函数分取前 N」，而 in_file_rank 正是
同一分数在同一文件内的排序 —— 所以「in_file_rank > 20 → FG20 为 0」是
**定义恒等式**，不是实证发现。本脚本显式验证这一点，避免把它写成结果。
"""
import json
import os
from collections import Counter

WS = "E:/Code_Personal/Subject/evident"
RD = os.environ.get("XCHECK_RD",
                    os.path.join(WS, "runs/early-probes/007-预研/20261108T1838-xcheck"))
R002 = os.path.join(WS, "runs/early-probes/002/20261108T0117-mtcensus")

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
main_set = sorted([i for i in by_iid if 2 <= labels[i]["m"]["S1"] <= 20])

print("=" * 78)
print("自查：FG{N} 与 in_file_rank ≤ N 是否恒等？")
print("=" * 78)
viol = 0
tot = 0
for r in rows:
    for g in r["per_gf"]:
        tot += 1
        ir = g["in_file_rank"] or 10**9
        in_fg20 = "FG20" in g["in_methods"]
        if (ir <= 20) != in_fg20:
            viol += 1
print(f"检查 {tot} 个真实函数，不一致 {viol} 个")
print("→ 0 不一致 = 恒等。**FG20 的成员资格完全由 in_file_rank ≤ 20 决定，"
      "二者是同一排序的两个说法。**")
print("→ 因此「文件内 >20 的函数 FG20 也是 0」是定义性结论，**不是实证发现**。")
print("→ 它能说明的只有：在当前词面打分下，文件内 >20 名 = 20 个名额装不下。")
print("   它**不能**说明「换一种判别信号也救不回来」——那需要另一个分数，本脚本没有。")

print("\n" + "=" * 78)
print("主评测集 63 题：三段分解（K=10 与 K=20 各一份）")
print("=" * 78)


def fc(m, ids):
    return sum(1 for i in ids if by_iid[i]["fc"].get(m))


def fc10(m, ids):
    return sum(1 for i in ids if by_iid[i]["fc10"].get(m))


for K, fn in ((10, fc10), (20, fc)):
    print(f"\n--- K = {K} ---")
    g = fn("G", main_set)
    ff = fn("FF10", main_set)
    fg = fn("FG10" if K == 10 else "FG20", main_set)
    print(f"全仓 G              : {g:>2}/63 = {g/63*100:5.1f}%")
    print(f"最好文件条件化 FF10  : {ff:>2}/63 = {ff/63*100:5.1f}%")
    print(f"完美文件定位 FG{K}   : {fg:>2}/63 = {fg/63*100:5.1f}%  (oracle 上界)")
    print(f"  ├─ 文件定位 + 名额分配缺口: {ff} → {fg} = {fg-ff:>2} 题 ({(fg-ff)/63*100:.1f}pp)")
    print(f"  └─ 文件内词面排序缺口     : {fg} → 63 = {63-fg:>2} 题 ({(63-fg)/63*100:.1f}pp)")

print("\n" + "=" * 78)
print("最好在线方法 FF10 在 63 题上失败的 46 题，缺口分层")
print("=" * 78)
fail = [i for i in main_set if not by_iid[i]["fc"].get("FF10")]
print(f"FF10 失败 {len(fail)}/63 题\n")
b = Counter()
for i in fail:
    fg20_ok = by_iid[i]["fc"].get("FG20")
    files_ok = by_iid[i]["all_gold_files_in_topN"].get("10")
    if not files_ok:
        b["A 真实文件未进 S0 前 10（文件层）"] += 1
    elif not fg20_ok:
        b["B 文件已找到，但真实函数在文件内 >20 名（词面排序）"] += 1
    else:
        b["C 文件已找到且文件内前 20 内，仅名额/排序分配损失"] += 1
for k in ("A 真实文件未进 S0 前 10（文件层）",
          "B 文件已找到，但真实函数在文件内 >20 名（词面排序）",
          "C 文件已找到且文件内前 20 内，仅名额/排序分配损失"):
    print(f"  {k}: {b.get(k,0)} 题")
print(f"  合计 {sum(b.values())} 题")

print("\n" + "=" * 78)
print("死区规模：文件在前 10、但文件内 >20 名的真实函数")
print("=" * 78)
deep_all = [g for r in rows for g in r["per_gf"]
            if (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) > 20]
deep_main = [g for r in rows if r["iid"] in set(main_set) for g in r["per_gf"]
             if (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) > 20]
print(f"全 294 题：{len(deep_all)}/{sum(len(r['per_gf']) for r in rows)} "
      f"= {len(deep_all)/sum(len(r['per_gf']) for r in rows)*100:.1f}%")
print(f"主评测集：{len(deep_main)}/{sum(len(by_iid[i]['per_gf']) for i in main_set)} "
      f"= {len(deep_main)/sum(len(by_iid[i]['per_gf']) for i in main_set)*100:.1f}%")
print("\n这批函数的全仓名次分布（主集）：")
c = Counter()
for g in deep_main:
    rk = g["global_rank"] or 10**9
    c["≤100" if rk <= 100 else ("101–500" if rk <= 500 else
      ("501–2000" if rk <= 2000 else ">2000"))] += 1
for k in ("≤100", "101–500", "501–2000", ">2000"):
    if c.get(k):
        print(f"  {k}: {c[k]}")
