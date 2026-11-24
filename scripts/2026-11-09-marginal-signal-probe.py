"""边际收益信号 vs 排序信号：谁能预测「下一个被读的函数是不是 gold」（零调用）。

上一探针给出的「换文件命中率 1.85% vs 继续读同文件 0.52%，提升 3.53 倍」，
可能只是**全仓 BM25 序本身**的效应（换文件时读到的是该文件最高分函数）。
本节做判别：把「位置先验」与「检查历史」分开。

四个预测器，各自给「下一个候选是 gold」打分
  P1 位置     ：全仓 s0_rank 越小越好（排序基线，不含任何检查历史）
  P2 文件新鲜 ：该文件尚未被检查过（换文件收益）
  P3 文件内深 ：同一文件已被读的函数数越少越好（边际递减）
  P4 组合     ：P1 + P2 + P3（边际收益原型的可离线部分）

评价：逐候选的 AUC 与 top-K 命中。**注意 P2/P3 会随检查顺序变化，是动态量。**
"""
import gzip, json, statistics as st
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1610-marginal-signal"
OUT.mkdir(parents=True, exist_ok=True)


def auc(scores, labels):
    """Mann-Whitney AUC：scores 越大越像正例。无正例或无负例返回 None。"""
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for q in neg:
            wins += 1.0 if p > q else 0.5 if p == q else 0.0
    return wins / (len(pos) * len(neg))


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

    rows = []
    for iid, gfs in gold.items():
        p = pools.get(iid)
        if not p:
            continue
        pool = p["pool"][:200]
        gset = {(g["p"], g["q"]) for g in gfs}
        # 模拟一次「按全仓序逐个检查」的过程，记录每一步的四个特征
        seen_file = defaultdict(int)
        for f in pool:
            k = (f["path"], f["qname"])
            y = 1 if k in gset else 0
            fresh = 1 if seen_file[f["path"]] == 0 else 0
            depth = seen_file[f["path"]]
            rank = f["s0_rank"]
            rows.append({
                "iid": iid, "y": y,
                "f_pos": 1.0 / (1.0 + rank),     # 位置先验
                "f_fresh": float(fresh),
                "f_depth": 1.0 / (1.0 + depth),
            })
            seen_file[f["path"]] += 1
        # 组合：三项乘积（对应对数上的和）
        for r in rows:
            if r["iid"] == iid:
                r["f_comb"] = r["f_pos"] * (1.0 + r["f_fresh"]) * r["f_depth"]

    with (OUT / "signal_records.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    labels = [r["y"] for r in rows]
    print(f"候选总数 {len(rows)}，gold {sum(labels)}（池内）")
    print("\n===== 各特征的 AUC（越大越能区分 gold）=====")
    res = {}
    for name in ("f_pos", "f_fresh", "f_depth", "f_comb"):
        a = auc([r[name] for r in rows], labels)
        res[name] = a
        print(f"  {name:<10} AUC {a:.4f}" if a else f"  {name:<10} AUC n/a")

    print("\n===== 读法 =====")
    print(f"  位置先验单独 AUC {res['f_pos']:.4f}")
    print(f"  加入检查历史（组合）AUC {res['f_comb']:.4f}")
    d = res["f_comb"] - res["f_pos"]
    print(f"  组合 - 位置 = {d:+.4f}")
    if d <= 0.005:
        print("  → 检查历史几乎不提供位置先验之外的信息；边际收益调度无离线依据")
    else:
        print("  → 检查历史提供了位置先验之外的信息，值得进一步验证")

    # 分题 AUC，看稳定性
    by_iid = defaultdict(list)
    for r in rows:
        by_iid[r["iid"]].append(r)
    per = []
    for iid, rs in by_iid.items():
        a = auc([r["f_comb"] for r in rs], [r["y"] for r in rs])
        b = auc([r["f_pos"] for r in rs], [r["y"] for r in rs])
        if a is not None and b is not None:
            per.append(a - b)
    if per:
        print(f"\n  逐题 (组合-位置) AUC 差: 中位 {st.median(per):+.4f}, "
              f"正 {sum(1 for x in per if x>0)}/{len(per)} 题")

    print(f"\n产物 {OUT}")


if __name__ == "__main__":
    main()
