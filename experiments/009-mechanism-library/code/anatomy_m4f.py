"""M4F 结果解剖：输出变了 100%，为什么 Recall@10 一点没变？

回答三件事
  1. top-10 的**集合**变了多少（不只是顺序）
  2. 若集合没变，是顺序变好（NDCG 上升）还是变坏
  3. M4F 独有命中 / M4 独有命中 分别是几题

数据：runs/early-probes/009-mechanism-library/*-M4F-real/result.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
p = sorted((ROOT / "runs/early-probes/009-mechanism-library").glob("*-M4F-real/result.json"))[-1]
d = json.loads(p.read_text(encoding="utf-8"))

rows = d["per_task"]
print(f"题数 {len(rows)}  来源 {p.name}\n")

set_same = set_diff = 0
only_m4 = only_m4f = 0
order_changed_but_set_same = 0
detail = []

for r in rows:
    a = [tuple(x) for x in r["M4"]["pred"]]
    b = [tuple(x) for x in r["M4F"]["pred"]]
    sa, sb = set(a), set(b)
    if sa == sb:
        set_same += 1
        if a != b:
            order_changed_but_set_same += 1
    else:
        set_diff += 1
        oa, ob = sa - sb, sb - sa
        only_m4 += len(oa)
        only_m4f += len(ob)
    detail.append({
        "iid": r["iid"], "m": r["m"],
        "same_order": a == b, "same_set": sa == sb,
        "n_only_m4": len(sa - sb), "n_only_m4f": len(sb - sa),
        "recall_m4": r["M4"]["recall"], "recall_m4f": r["M4F"]["recall"],
        "ndcg_m4": r["M4"]["ndcg"], "ndcg_m4f": r["M4F"]["ndcg"],
        "only_m4": sorted(sa - sb)[:3], "only_m4f": sorted(sb - sa)[:3],
    })

print("===== 1. 输出差异的性质 =====")
print(f"  顺序完全相同: {sum(1 for x in detail if x['same_order'])}/{len(rows)}")
print(f"  集合相同、仅顺序不同: {order_changed_but_set_same}")
print(f"  集合不同: {set_diff}")
print(f"  M4 独有命中函数数: {only_m4}   M4F 独有命中函数数: {only_m4f}")

print("\n===== 2. 逐题 =====")
print(f"{'iid':<38} {'集合变':>6} {'M4独有':>7} {'M4F独有':>8} {'R-M4':>6} {'R-M4F':>7} "
      f"{'N-M4':>7} {'N-M4F':>7}")
for x in detail:
    print(f"{x['iid']:<38} {'是' if not x['same_set'] else '否':>6} "
          f"{x['n_only_m4']:>7} {x['n_only_m4f']:>8} "
          f"{(x['recall_m4'] or 0):>6.0%} {(x['recall_m4f'] or 0):>7.0%} "
          f"{(x['ndcg_m4'] or 0):>7.3f} {(x['ndcg_m4f'] or 0):>7.3f}")

print("\n===== 3. 结论 =====")
if set_diff == 0:
    print("  **top-10 集合完全没变，只有顺序变了。**")
    print("  故 Recall@10 不变是定义使然（召回只看集合），而 NDCG/文件 MRR 上升")
    print("  来自排序位置改善。这不等于「找到了原来漏掉的函数」。")
else:
    print(f"  {set_diff} 题集合发生变化，但召回率未上升 → 换进来的与换出去的等量抵消。")
print(f"\n  NDCG 均值: M4 {d['aggregate']['M4']['ndcg']:.4f} → "
      f"M4F {d['aggregate']['M4F']['ndcg']:.4f} "
      f"({d['aggregate']['M4F']['ndcg'] - d['aggregate']['M4']['ndcg']:+.4f})")
print(f"  文件 MRR: M4 {d['aggregate']['M4']['file_mrr']:.4f} → "
      f"M4F {d['aggregate']['M4F']['file_mrr']:.4f} "
      f"({d['aggregate']['M4F']['file_mrr'] - d['aggregate']['M4']['file_mrr']:+.4f})")

json.dump(detail, (p.parent / "anatomy.json").write_text("", encoding="utf-8") and None,
          ensure_ascii=False) if False else None
(p.parent / "anatomy.json").write_text(
    json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\n产物 {p.parent / 'anatomy.json'}")
