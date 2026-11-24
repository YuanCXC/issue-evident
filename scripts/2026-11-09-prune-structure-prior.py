"""动态剪枝的结构前提探针（零调用）。

回答三件事，都只用池内候选与 gold 结构，不需要模型：

1. **gold 的结构分布**：真实修改函数在文件/类上的聚集程度。
   若 gold 高度孤立，则「按类剪掉整组」风险小；若 gold 与大量非 gold 同类，则风险大。
2. **候选冗余度**：池内前 200 个候选里，有多少可以靠「同文件同类的兄弟」被
   一次读完，从而省掉单独的检查决策。
3. **错误剪枝的损失上界**：假设剪掉「与某 gold 同类或同文件」的整组，
   会损失多少 gold —— 这是「按结构组剪枝」最坏情况的直接读数。

口径：294 道可测题，池 = runs/009 池缓存的前 200 个全仓 BM25 函数。
"""
import gzip, json, statistics as st
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1530-prune-prior"
OUT.mkdir(parents=True, exist_ok=True)
TOP = 200


def cls_of(qname):
    """`Class.method` → `Class`；模块级函数 → None。"""
    parts = (qname or "").split(".")
    return parts[-2] if len(parts) >= 2 else None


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

    recs = []
    for iid, gfs in gold.items():
        p = pools.get(iid)
        if not p:
            continue
        pool = p["pool"][:TOP]
        # gold 在池内的下标
        key2i = {(f["path"], f["qname"]): i for i, f in enumerate(pool)}
        gset = {(g["p"], g["q"]) for g in gfs}
        g_in_pool = [(g["p"], g["q"]) for g in gfs if (g["p"], g["q"]) in key2i]

        # 1. gold 的聚集：与另一 gold 同文件 / 同类
        by_file = Counter(x["p"] for x in gfs)
        by_cls = Counter((x["p"], cls_of(x["q"])) for x in gfs if cls_of(x["q"]))
        g_file_grouped = sum(1 for x in gfs if by_file[x["p"]] >= 2)
        g_cls_grouped = sum(1 for x in gfs
                            if cls_of(x["q"]) and by_cls[(x["p"], cls_of(x["q"]))] >= 2)

        # 2. 池内冗余：类 → 池内函数数
        pool_cls = Counter()
        for f in pool:
            c = cls_of(f["qname"])
            if c:
                pool_cls[(f["path"], c)] += 1
        n_cls_groups = len(pool_cls)
        big_groups = sum(1 for v in pool_cls.values() if v >= 3)
        # 若每个类只做 1 次检查决策，需要多少决策才能覆盖池内所有类成员
        covered_if_class_decision = sum(pool_cls.values())
        decisions_if_class = n_cls_groups + (len(pool) - covered_if_class_decision)

        # 3. 错误剪枝损失上界：池内每个「类组」中，含 gold 的比例
        cls_has_gold = set()
        cls_all = set()
        for f in pool:
            c = cls_of(f["qname"])
            if not c:
                continue
            k = (f["path"], c)
            cls_all.add(k)
            if (f["path"], f["qname"]) in gset:
                cls_has_gold.add(k)
        # 剪掉一个不含 gold 的类组，零损失；剪掉含 gold 的，全损
        safe_groups = len(cls_all) - len(cls_has_gold)

        recs.append({
            "iid": iid, "n_gold": len(gfs), "n_gold_in_pool": len(g_in_pool),
            "g_file_grouped": g_file_grouped, "g_cls_grouped": g_cls_grouped,
            "pool_size": len(pool), "pool_cls_groups": n_cls_groups,
            "pool_big_groups": big_groups,
            "decisions_if_class": decisions_if_class,
            "cls_groups": len(cls_all), "cls_groups_with_gold": len(cls_has_gold),
            "safe_groups": safe_groups,
            "g_cls_grouped_in_pool": sum(
                1 for g in g_in_pool if cls_of(g[1])
                and pool_cls[(g[0], cls_of(g[1]))] >= 2),
        })

    with (OUT / "prior_records.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n = len(recs)
    print(f"题数 {n}")
    tg = sum(r["n_gold"] for r in recs)
    print("\n===== 1. gold 的结构聚集 =====")
    print(f"  gold 函数总数 {tg}")
    print(f"  与另一 gold 同文件: {sum(r['g_file_grouped'] for r in recs)} = "
          f"{sum(r['g_file_grouped'] for r in recs)/tg:.1%}")
    print(f"  与另一 gold 同类  : {sum(r['g_cls_grouped'] for r in recs)} = "
          f"{sum(r['g_cls_grouped'] for r in recs)/tg:.1%}")
    print(f"  因此 {1-sum(r['g_cls_grouped'] for r in recs)/tg:.1%} 的 gold 在类层面是孤立的")

    print("\n===== 2. 池内候选的类冗余 =====")
    dec = [r["decisions_if_class"] for r in recs]
    print(f"  池 {TOP} 个候选，若「一个类只做 1 次决策」需要 {st.median(dec):.0f} 次（中位）")
    print(f"  省下的检查决策: {TOP - st.median(dec):.0f} 次 = {(TOP-st.median(dec))/TOP:.1%}")
    print(f"  池内类组数中位 {st.median(r['pool_cls_groups'] for r in recs):.0f}，"
          f"≥3 成员的类组中位 {st.median(r['pool_big_groups'] for r in recs):.0f}")

    print("\n===== 3. 按类剪枝的错误损失 =====")
    tot_groups = sum(r["cls_groups"] for r in recs)
    tot_gold_groups = sum(r["cls_groups_with_gold"] for r in recs)
    print(f"  池内类组 {tot_groups} 个，其中含 gold 的 {tot_gold_groups} 个 "
          f"= {tot_gold_groups/tot_groups:.1%}")
    print(f"  即「随机剪掉一个类组」有 {tot_gold_groups/tot_groups:.1%} 概率损失 gold")
    # 逐题：如果只能剪掉 K 个类组，损失多少 gold
    print("\n  若每题可安全剪掉「不含 gold」的类组，则剪掉这些组零损失；"
          "关键是能否在剪之前知道哪组不含 gold：")
    print(f"  含 gold 的组占比 {tot_gold_groups/tot_groups:.1%}，"
          f"这是「无证据随机剪枝」的基线错误率")

    print(f"\n产物 {OUT}")


if __name__ == "__main__":
    main()
