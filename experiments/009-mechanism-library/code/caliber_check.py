"""核对「各独占 12 个」的口径：究竟是 gold 命中，还是仅仅预测集合不同？

背景：§17.26.5 的 anatomy_m4f.py 里那两行是 `sa - sb` / `sb - sa`，
**统计的是 top-10 预测集合的差集，不是 gold 命中**。若口径真的错了，
「各独占 12 个 gold」这一说法就不成立，必须更正。

本脚本按三种口径分别重算，并明确每一处分母：
  K1 预测集合差集（原口径，可能被误读为 gold）
  K2 **gold 命中**差集：只在 gold 集合与预测的交集上取差
  K3 只统计首跑（不含重复运行），并核对 repeats 是否被混入
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                   / "experiments/009-mechanism-library/code"))
import evaluate as E
import pool as P0

ROOT = Path(__file__).resolve().parents[1]
p = sorted((ROOT / "runs/early-probes/009-mechanism-library").glob("*-M4F-real/result.json"))[-1]
d = json.loads(p.read_text(encoding="utf-8"))
rows = d["per_task"]

lite = P0.lite_ids()
gold = E.load_gold(lite)

print(f"来源 {p.parent.name}/result.json")
print(f"n={d['n']}  repeats={d['repeats']}\n")


def gold_set(iid):
    """主口径 S1 的函数目标集。"""
    g = gold[iid]
    out = set()
    for t in (g.get("targets") or []):
        if isinstance(t, dict):
            out.add((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
        elif isinstance(t, (list, tuple)) and len(t) >= 2:
            out.add((t[0], t[1]))
    return out


print("===== 口径核对 =====")
print(f"{'iid':<38} {'K1 M4独':>8} {'K1 M4F独':>9} {'K2 M4独':>8} {'K2 M4F独':>9}")
k1_m4 = k1_m4f = k2_m4 = k2_m4f = 0
detail = []
for r in rows:
    iid = r["iid"]
    a = [tuple(x) for x in r["M4"]["pred"]]
    b = [tuple(x) for x in r["M4F"]["pred"]]
    sa, sb = set(a), set(b)
    g = gold_set(iid)

    # K1 预测集合差集
    k1a, k1b = len(sa - sb), len(sb - sa)
    k1_m4 += k1a
    k1_m4f += k1b

    # K2 gold 命中差集：只比较各自命中的 gold
    ha, hb = sa & g, sb & g
    k2a, k2b = len(ha - hb), len(hb - ha)
    k2_m4 += k2a
    k2_m4f += k2b

    detail.append({"iid": iid, "m": r["m"], "n_gold": len(g),
                   "k1_only_m4": k1a, "k1_only_m4f": k1b,
                   "k2_only_m4": k2a, "k2_only_m4f": k2b,
                   "hit_m4": len(ha), "hit_m4f": len(hb),
                   "only_m4_gold": sorted(ha - hb),
                   "only_m4f_gold": sorted(hb - ha)})
    print(f"{iid:<38} {k1a:>8} {k1b:>9} {k2a:>8} {k2b:>9}")

print(f"\n  K1 合计（预测集合差集）: M4 独 {k1_m4}  M4F 独 {k1_m4f}")
print(f"  K2 合计（gold 命中差集）: M4 独 {k2_m4}  M4F 独 {k2_m4f}")

print("\n===== 判定 =====")
if k1_m4 == k2_m4 and k1_m4f == k2_m4f:
    print("  两种口径数值恰好相同——但这可能是巧合，不能据此认为原口径正确。")
else:
    print(f"  **两种口径不同**：原口径（K1）的 {k1_m4}/{k1_m4f} 统计的是")
    print(f"  「预测集合差集」，不是 gold 命中。按 gold 口径（K2）应为")
    print(f"  M4 独 {k2_m4} / M4F 独 {k2_m4f}。")
    print("  §17.26.5 中「各独占 12 个 gold」的说法须按 K2 更正。")

print("\n===== 逐题 gold 级差异明细 =====")
for x in detail:
    if x["k2_only_m4"] or x["k2_only_m4f"]:
        print(f"  {x['iid']}  m={x['m']} gold={x['n_gold']}  "
              f"命中 M4={x['hit_m4']} M4F={x['hit_m4f']}")
        if x["only_m4f_gold"]:
            print(f"    M4F 新增命中: {x['only_m4f_gold']}")
        if x["only_m4_gold"]:
            print(f"    M4 丢失命中: {x['only_m4_gold']}")

(p.parent / "caliber_check.json").write_text(
    json.dumps({"k1": {"m4": k1_m4, "m4f": k1_m4f},
                "k2": {"m4": k2_m4, "m4f": k2_m4f},
                "per_task": detail}, ensure_ascii=False, indent=2),
    encoding="utf-8")
print(f"\n产物 {p.parent / 'caliber_check.json'}")
