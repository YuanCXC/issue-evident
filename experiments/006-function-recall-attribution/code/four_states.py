"""核验用户给出的四状态分解，并导出 403 道任务清单（只读）。

四状态（用户表）：
  A  R4 已完整覆盖                      133  12.54%
  B  真实函数全部在池内，但没选全        377  35.53%
  C  真实文件全部可达，但函数没召回全    403  37.98%
  D  至少一个真实文件不可达              148  13.95%

读 runs/early-probes/005 的逐题候选与选择结果，写 runs/early-probes/006-预研/<ts>-attr/tasks403.jsonl。

用法：
  python four_states.py --rundir runs/early-probes/006-预研/<ts>-attr
"""
import argparse
import json
import os

R005 = r"E:/Code_Personal/Subject/evident/runs/early-probes/005/20261108T1504-17693f1"
R002 = r"E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"
K = 20
L = 200


def pool_of(r):
    """U_200：任一路在该深度内出现过。"""
    return [j for j in range(len(r["cands"]))
            if any(0 < x <= L for x in r["cands"][j]["r"])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True, help="输出目录，如 runs/early-probes/006-预研/<ts>-attr")
    ap.add_argument("--run005", default=R005, help="005 运行目录（逐题候选与选择结果）")
    args = ap.parse_args()
    os.makedirs(args.rundir, exist_ok=True)

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    recs = {}
    for line in open(os.path.join(args.run005, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        recs[r["iid"]] = r

    main_set = sorted([i for i in recs if 2 <= labels[i]["m"]["S1"] <= K])
    print(f"主评测集 {len(main_set)} 题")

    A = B = C = D = 0
    groups = {"A": [], "B": [], "C": [], "D": []}
    d4 = []
    for i in main_set:
        r = recs[i]
        gold = {(p, q) for p, q in r["gold"]}
        pool = pool_of(r)
        pool_keys = {(r["cands"][j]["p"], r["cands"][j]["q"]) for j in pool}
        pool_files = {r["cands"][j]["p"] for j in pool}
        gold_files = {p for p, _ in gold}
        r4_keys = {(r["cands"][j]["p"], r["cands"][j]["q"]) for j in r["sel"]["R4"][str(L)]}

        func_ok = gold.issubset(pool_keys)
        file_ok = gold_files.issubset(pool_files)
        r4_ok = gold.issubset(r4_keys)

        if r4_ok:
            A += 1
            groups["A"].append(i)
        elif func_ok:
            B += 1
            groups["B"].append(i)
        elif file_ok:
            C += 1
            groups["C"].append(i)
            miss = sorted(gold - pool_keys)
            d4.append({"iid": i, "repo": r["repo"],
                       "n_gold": len(gold), "n_missing": len(miss),
                       "missing": [list(x) for x in miss],
                       "pool_size": len(pool),
                       "n_gold_files": r["n_gold_files"]})
        else:
            D += 1
            groups["D"].append(i)

    n = len(main_set)
    print()
    print("| 状态 | 题数 | 占比 | 用户表 | 一致 |")
    print("|---|---:|---:|---:|:---:|")
    for name, cnt, want in (("A R4 已完整覆盖", A, 133),
                            ("B 函数全在池内但没选全", B, 377),
                            ("C 文件可达但函数没召回全", C, 403),
                            ("D 至少一个真实文件不可达", D, 148)):
        print(f"| {name} | {cnt} | {cnt/n*100:.2f}% | {want} | "
              f"{'✅' if cnt == want else '❌'} |")
    print(f"| **合计** | **{A+B+C+D}** | 100% | 1061 | "
          f"{'✅' if A+B+C+D == n else '❌'} |")

    out = os.path.join(args.rundir, "tasks403.jsonl")
    d4.sort(key=lambda x: x["iid"])
    with open(out, "w", encoding="utf-8") as fo:
        for d in d4:
            fo.write(json.dumps(d, ensure_ascii=False) + "\n")
    print(f"\n-> {out}（{len(d4)} 题）")

    # 403 的基本形态
    import statistics as st
    if d4:
        print(f"\n**403 道形态**：缺失函数数中位 {st.median([d['n_missing'] for d in d4]):.0f}、"
              f"均值 {st.mean([d['n_missing'] for d in d4]):.2f}、最大 {max(d['n_missing'] for d in d4)}")
        print(f"每题 gold 函数数中位 {st.median([d['n_gold'] for d in d4]):.0f}")
        print(f"池大小中位 {st.median([d['pool_size'] for d in d4]):.0f}")
        from collections import Counter
        print(f"缺失函数数分布 {dict(sorted(Counter(d['n_missing'] for d in d4).items()))}")


if __name__ == "__main__":
    main()
