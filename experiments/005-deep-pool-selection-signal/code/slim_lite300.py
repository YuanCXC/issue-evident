"""把 runs/early-probes/005-lite300 的逐题结果压成精简表（可复算 verdict 所有判定数字）。

原始 per_task.jsonl 含每题完整候选池与 6 类评分向量（18.8 MB），只留本地。
精简表保留：逐题 × 方法 × L 的 (完整覆盖, 命中数) + 分层 + oracle 标记。

用法：python slim_lite300.py --rundir runs/early-probes/005-lite300/<ts>-<hash>
"""
import argparse
import json
import os

K = 20
LS = (20, 50, 100, 200)
METHODS = ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5", "M1", "M2")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    recs = {}
    for line in open(os.path.join(args.rundir, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        recs[r["iid"]] = r

    out_path = os.path.join(args.rundir, "per_task_slim.jsonl")
    n = 0
    with open(out_path, "w", encoding="utf-8") as fo:
        for iid in sorted(recs):
            r = recs[iid]
            gold = {(p, q) for p, q in r["gold"]}
            m = len(gold)
            rec = {
                "iid": iid, "repo": r["repo"], "m": m,
                "n_gold_files": r["n_gold_files"],
                "in_main": 2 <= m <= K,
                "split": "single" if m == 1 else ("main" if 2 <= m <= K else "excluded"),
                "pool_size": r["pool_size"],
                "full": {}, "hits": {},
            }
            for L in LS:
                poolL = {(r["cands"][j]["p"], r["cands"][j]["q"])
                         for j in range(len(r["cands"]))
                         if any(0 < x <= L for x in r["cands"][j]["r"])}
                rec["full"][str(L)] = {}
                rec["hits"][str(L)] = {}
                for meth in METHODS:
                    keys = {(r["cands"][j]["p"], r["cands"][j]["q"])
                            for j in r["sel"][meth][str(L)]}
                    rec["full"][str(L)][meth] = gold.issubset(keys)
                    rec["hits"][str(L)][meth] = len(gold & keys)
                rec["full"][str(L)]["oracle"] = (m <= K and gold.issubset(poolL))
            fo.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            n += 1

    sz = os.path.getsize(out_path)
    print(f"-> {out_path}（{n} 行，{sz/1e6:.2f} MB）")


if __name__ == "__main__":
    main()
