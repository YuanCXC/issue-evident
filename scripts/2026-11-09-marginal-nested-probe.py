"""检查历史的净信息增量（零调用）。

上一探针的乘积组合式 AUC 反而低于位置先验（0.7282 vs 0.8062），但那是**我随手定的
乘法形式**造成的——乘积会把强特征压成弱特征。本节直接测：给定位置先验后，
检查历史还能提供多少增量。

做法：logistic 式的简单分层——把候选按 s0_rank 分成若干桶，桶内再比
「文件是否已被检查过 / 已读深度」。若桶内仍有稳定差异，说明历史有独立信息。
"""
import gzip, json, statistics as st
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1620-marginal-nested"
OUT.mkdir(parents=True, exist_ok=True)
BUCKETS = ((1, 5), (6, 20), (21, 50), (51, 100), (101, 200))


def main():
    gold = {}
    for line in XC.open(encoding="utf-8"):
        r = json.loads(line)
        gold[r["iid"]] = r["per_gf"]
    pools = {}
    with gzip.open(PC, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            pools[d["iid"]] = d

    # 逐桶统计：池内按全仓序检查一遍，记录每个候选的 (是否新文件, 已读深度)
    agg = defaultdict(lambda: {"n": 0, "g": 0})
    for iid, gfs in gold.items():
        p = pools.get(iid)
        if not p:
            continue
        pool = p["pool"][:200]
        gset = {(g["p"], g["q"]) for g in gfs}
        seen = defaultdict(int)
        for f in pool:
            k = (f["path"], f["qname"])
            y = 1 if k in gset else 0
            fresh = seen[f["path"]] == 0
            depth = seen[f["path"]]
            seen[f["path"]] += 1
            for lo, hi in BUCKETS:
                if lo <= f["s0_rank"] <= hi:
                    key = (lo, hi, fresh, min(depth, 3))
                    agg[key]["n"] += 1
                    agg[key]["g"] += y
                    break

    rows = []
    print("按位置桶分层，观察「换新文件」与「已读深度」在桶内的作用\n")
    for lo, hi in BUCKETS:
        print(f"--- s0_rank {lo}-{hi} ---")
        for fresh in (True, False):
            line = []
            for cap in (0, 1, 2, 3):
                key = (lo, hi, fresh, cap)
                a = agg.get(key)
                if a and a["n"] >= 30:
                    rate = a["g"] / a["n"]
                    line.append(f"深度{cap}: {rate:.2%}(n={a['n']})")
                    rows.append({"lo": lo, "hi": hi, "fresh": fresh,
                                 "depth": cap, "n": a["n"], "g": a["g"],
                                 "rate": rate})
            tag = "新文件" if fresh else "已访问"
            print(f"  {tag}: " + "  ".join(line) if line else f"  {tag}: (样本不足)")

    # 桶内：同一桶里 fresh 组 vs 已访问组的命中率差
    print("\n===== 桶内「换新文件」的净效应（控制位置后）=====")
    deltas = []
    for lo, hi in BUCKETS:
        f0 = agg.get((lo, hi, True, 0))
        o1 = agg.get((lo, hi, False, 1))
        if f0 and o1 and f0["n"] >= 30 and o1["n"] >= 30:
            d = f0["g"] / f0["n"] - o1["g"] / o1["n"]
            deltas.append(d)
            print(f"  {lo}-{hi}: 新文件首读 {f0['g']/f0['n']:.2%} vs "
                  f"同文件第 2 个 {o1['g']/o1['n']:.2%}  差 {d:+.2%}")
    if deltas:
        print(f"\n  桶内差值 中位 {st.median(deltas):+.2%}, 正 "
              f"{sum(1 for x in deltas if x>0)}/{len(deltas)} 桶")

    with (OUT / "nested_records.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"\n产物 {OUT}")


if __name__ == "__main__":
    main()
