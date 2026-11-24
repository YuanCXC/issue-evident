"""「新证据增量」是否有独立信号（零调用）。

边际收益原型里最关键的量是「继续检查是否带来新信息」。离线可测的代理：
某个候选的**符号词元**是否为此前已检查候选未出现过的。

若控制位置（s0_rank 桶）之后，「新词元比例」仍能区分 gold，说明
证据增量有独立信息；若不能，则离线层面测不到，只能靠真实源码内容。
"""
import gzip, json, re, statistics as st
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1630-novelty-signal"
OUT.mkdir(parents=True, exist_ok=True)
BUCKETS = ((1, 5), (6, 20), (21, 50), (51, 100), (101, 200))
TOK = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def toks(q):
    out = set()
    for p in (q or "").split("."):
        for t in TOK.findall(p):
            out.update(x.lower() for x in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", t) or [t.lower()])
    return {t for t in out if len(t) >= 3}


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

    # 每题：按全仓序模拟检查，记录词元新颖度
    agg = defaultdict(lambda: {"n": 0, "g": 0})
    per_task = []
    for iid, gfs in gold.items():
        p = pools.get(iid)
        if not p:
            continue
        pool = p["pool"][:200]
        gset = {(g["p"], g["q"]) for g in gfs}
        seen_tok = set()
        rows = []
        for f in pool:
            k = (f["path"], f["qname"])
            y = 1 if k in gset else 0
            t = toks(f["qname"])
            new = t - seen_tok
            nov = len(new) / max(1, len(t))
            rows.append({"y": y, "nov": nov, "rank": f["s0_rank"], "n_new": len(new)})
            seen_tok |= t
        for r in rows:
            for lo, hi in BUCKETS:
                if lo <= r["rank"] <= hi:
                    hi_bin = "high" if r["nov"] >= 0.5 else "low"
                    key = (lo, hi, hi_bin)
                    agg[key]["n"] += 1
                    agg[key]["g"] += r["y"]
                    break
        per_task.append(rows)

    print("控制位置后，「符号词元新颖度 ≥50%」是否更可能命中 gold\n")
    print(f"{'rank 桶':>10} {'高新颖':>16} {'低新颖':>16} {'差':>8}")
    deltas = []
    for lo, hi in BUCKETS:
        h = agg.get((lo, hi, "high"))
        l = agg.get((lo, hi, "low"))
        if h and l and h["n"] >= 50 and l["n"] >= 50:
            hr, lr = h["g"] / h["n"], l["g"] / l["n"]
            d = hr - lr
            deltas.append(d)
            print(f"{f'{lo}-{hi}':>10} {hr:>7.2%}(n={h['n']:>5}) {lr:>7.2%}"
                  f"(n={l['n']:>5}) {d:>+7.2%}")
    if deltas:
        print(f"\n  桶内差值 中位 {st.median(deltas):+.2%}，"
              f"正 {sum(1 for x in deltas if x > 0)}/{len(deltas)} 桶")

    # 全局：AUC 式的粗糙版本（高新颖 vs 低新颖的整体命中率）
    hi = agg.get((0, 0, "high"))
    print("\n===== 结论读法 =====")
    if deltas and st.median(deltas) > 0.005:
        print("  控制位置后仍有正差 → 证据增量有离线可测的独立信号")
    else:
        print("  控制位置后无稳定正差 → 离线代理测不到证据增量，")
        print("  该量只能由真实源码内容（读取后的判定）提供，离线结构统计无法替代")

    with (OUT / "novelty_records.jsonl").open("w", encoding="utf-8") as f:
        for (lo, hi, b), v in sorted(agg.items()):
            f.write(json.dumps({"lo": lo, "hi": hi, "bin": b, **v},
                               ensure_ascii=False) + "\n")
    print(f"\n产物 {OUT}")


if __name__ == "__main__":
    main()
