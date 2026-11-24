"""边际收益剪枝的前提测量（零调用）。

核心命题：在**固定检查预算**下，把预算摊给多个文件，是否比「先把一个文件读完」
更能覆盖真实修改函数？若不是，边际收益调度没有可用空间。

四问：
  1. 顺序敏感性：同预算下，文件优先 / 轮转 / 全仓序 三种检查顺序的 gold 覆盖
  2. 递减形状：一个文件内第 k 个函数的边际 gold 产出，vs 换一个新文件的第 1 个
  3. 分支饱和度：池内文件被「读空」时，有多少题的 gold 已在其中
  4. 冗余度：池内同一文件的函数，名次分布是否高度集中（决定「重复读同类证据」）

数据：009 池缓存（前 200 个函数 + s0_paths）与 007 的 gold。全离线，不读 DB。
"""
import gzip, json, statistics as st
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1600-marginal-gain"
OUT.mkdir(parents=True, exist_ok=True)
BUDGETS = (10, 20, 50, 100, 200)


def orders(pool, s0_paths):
    """三种检查顺序，各产出 (path, qname) 序列。

    FF  文件优先：按 S0 文件序，读完一个文件再下一个，文件内按 in_file_rank
    RR  轮转：按 S0 文件序，每轮每个文件取 1 个
    G   全仓序：池内原序（s0_rank）
    """
    by_path = defaultdict(list)
    for f in pool:
        by_path[f["path"]].append(f)
    for p in by_path:
        by_path[p].sort(key=lambda x: x.get("in_file_rank", 10 ** 9))

    ff, seen = [], set()
    for p in s0_paths:
        for f in by_path.get(p, ()):
            k = (f["path"], f["qname"])
            if k not in seen:
                seen.add(k)
                ff.append(k)

    rr, seen = [], set()
    depth = 1
    while len(rr) < len(pool):
        added = False
        for p in s0_paths:
            lst = by_path.get(p, ())
            if depth - 1 < len(lst):
                f = lst[depth - 1]
                k = (f["path"], f["qname"])
                if k not in seen:
                    seen.add(k)
                    rr.append(k)
                    added = True
        depth += 1
        if not added:
            break

    g = [(f["path"], f["qname"]) for f in pool]
    # 兜底：池内未覆盖的文件补在后（三序共用的尾巴不影响同预算比较）
    return ff, rr, g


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
        pool = p["pool"][:200]
        s0 = p["s0_paths"]
        gset = {(g["p"], g["q"]) for g in gfs}
        ff, rr, g = orders(pool, s0)
        rec = {"iid": iid, "n_gold": len(gfs),
               "n_gold_in_pool": len(gset & set((f["path"], f["qname"]) for f in pool)),
               "n_files_pool": len(set(f["path"] for f in pool))}
        for name, seq in (("ff", ff), ("rr", rr), ("g", g)):
            for b in BUDGETS:
                rec[f"{name}@{b}"] = len(set(seq[:b]) & gset)
        # 递减形状：文件优先序里，第 k 个函数的边际 gold
        cum = 0
        curve = []
        for k in range(1, min(60, len(ff)) + 1):
            hit = 1 if ff[k - 1] in gset else 0
            cum += hit
            curve.append(cum)
        rec["curve"] = curve
        recs.append(rec)

    with (OUT / "marginal_records.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n = len(recs)
    tg = sum(r["n_gold_in_pool"] for r in recs)
    print(f"题数 {n}，池内 gold {tg} 个（全 gold {sum(r['n_gold'] for r in recs)}）")

    print("\n===== 1. 检查顺序的敏感性（同预算，池内 gold 覆盖率）=====")
    print(f"{'预算':>5} {'文件优先':>9} {'轮转':>9} {'全仓序':>9} {'RR-FF':>8}")
    for b in BUDGETS:
        ff = sum(r[f"ff@{b}"] for r in recs)
        rr = sum(r[f"rr@{b}"] for r in recs)
        g = sum(r[f"g@{b}"] for r in recs)
        print(f"{b:>5} {ff/tg:>8.1%} {rr/tg:>8.1%} {g/tg:>8.1%} "
              f"{(rr-ff)/tg:>+7.1%}")

    print("\n===== 2. 文件优先的递减曲线（累计 gold 覆盖）=====")
    for k in (5, 10, 20, 30, 40, 60):
        v = [r["curve"][k - 1] for r in recs if len(r["curve"]) >= k]
        if v:
            print(f"  前 {k:>2} 个函数: 平均覆盖 {st.mean(v):.2f} 个 gold/题 "
                  f"（{sum(v)/max(1,len(v)):.2f}）")

    print("\n===== 3. 换文件是否比读同文件剩余函数更值 =====")
    # 对每题：比较「继续读当前文件的下一个」与「跳到下一个文件读第 1 个」的边际命中率
    cont_hit, cont_n = 0, 0
    new_hit, new_n = 0, 0
    for iid, gfs in gold.items():
        p = pools.get(iid)
        if not p:
            continue
        pool = p["pool"][:200]
        s0 = p["s0_paths"]
        gset = {(g["p"], g["q"]) for g in gfs}
        by_path = defaultdict(list)
        for f in pool:
            by_path[f["path"]].append(f)
        for lst in by_path.values():
            lst.sort(key=lambda x: x.get("in_file_rank", 10 ** 9))
        for p_ in s0:
            lst = by_path.get(p_, ())
            for j, f in enumerate(lst):
                k = (f["path"], f["qname"])
                if j == 0:
                    new_n += 1
                    new_hit += 1 if k in gset else 0
                else:
                    cont_n += 1
                    cont_hit += 1 if k in gset else 0
    print(f"  换新文件的第 1 个函数: {new_hit}/{new_n} = {new_hit/max(1,new_n):.2%} 命中")
    print(f"  继续读同文件的后续函数: {cont_hit}/{cont_n} = {cont_hit/max(1,cont_n):.2%} 命中")
    lift = (new_hit/max(1,new_n)) / max(1e-9, cont_hit/max(1,cont_n))
    print(f"  提升度 {lift:.2f}")

    print("\n===== 4. 分支冗余：池内文件的函数聚集 =====")
    print(f"  池内文件数 中位 {st.median(r['n_files_pool'] for r in recs):.0f}")
    print(f"  200 个候选分布在 {st.median(r['n_files_pool'] for r in recs):.0f} 个文件，"
          f"平均每文件 {200/st.median(r['n_files_pool'] for r in recs):.1f} 个")

    print(f"\n产物 {OUT}")


if __name__ == "__main__":
    main()
