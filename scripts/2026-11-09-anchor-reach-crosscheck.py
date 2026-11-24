"""独立复算：前 F 个不同文件 x 文件内全部函数 的 gold 可达率。

这是对 scripts/2026-11-09-constraint-anchor-reach.py 的**交叉验证**，
刻意不复用它的任何 helper（不建锚点、不建并集、不建候选流），
只做最朴素的一件事：

    取 world.functions 里前 F 个不同文件路径，
    判断 gold 的 (path, qname) 是否落在这些文件里。

顺便记录每个 gold 在全仓函数序中的名次，用于回答
「文件在前 F、但函数在 200 名以外」有多少个。

两种「前 F 个文件」的口径都算，因为二者不同：
  A) 全仓函数序前 F 个不同文件（M4 实际用的，我的主脚本用的）
  B) S0 文件序前 F 个（s0_paths[:F]）
它们在本数据集上几乎总不相等，若复算口径不同会得到不同数。

用法：python scripts/2026-11-09-anchor-reach-crosscheck.py --workers 8
"""
import argparse, json, sys, time
from collections import Counter
from multiprocessing import Pool as MP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
KEY = "\x00"


def one(args):
    iid, targets = args
    import pool as P
    import p1_access as A

    w = A.P1World(iid)
    try:
        terms, _txt = P.issue_terms(iid)
        w.build(terms)

        # --- 口径 A：全仓函数序前 F 个不同文件（朴素去重，不调任何 helper）---
        fA = {}
        for F in (10, 15):
            picked, seen = [], set()
            for f in w.functions:
                p = f["path"]
                if p in seen:
                    continue
                seen.add(p)
                picked.append(p)
                if len(picked) == F:
                    break
            fA[F] = picked

        # --- 口径 B：S0 文件序前 F 个 ---
        fB = {F: list(w._p0.s0_paths[:F]) for F in (10, 15)}

        # --- 每个 gold 在全仓函数序的名次（找不到记 0）---
        rank = {}
        for i, f in enumerate(w.functions, 1):
            k = f["path"] + KEY + f["qname"]
            if k not in rank:
                rank[k] = i

        rows = []
        for (p, q) in targets:
            rows.append({
                "path": p, "qname": q,
                "rank": rank.get(p + KEY + q),
                "inA10": p in set(fA[10]), "inA15": p in set(fA[15]),
                "inB10": p in set(fB[10]), "inB15": p in set(fB[15]),
                "nfiles": len(w.paths),
            })
        return {"iid": iid, "rows": rows, "n_funcs": len(w.functions)}
    finally:
        w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--outdir", default="")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    import evaluate as E
    import pool as P

    gold = E.load_gold(P.lite_ids())
    tasks = [(i, [tuple(t) for t in g["targets"]])
             for i, g in sorted(gold.items()) if g["targets"]]
    print("题数 %d" % len(tasks), flush=True)

    out = Path(a.outdir) if a.outdir else ROOT / (
        "runs/early-probes/009-mechanism-library/%s-constraint-reach-crosscheck"
        % time.strftime("%Y%m%dT%H%M"))
    out.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    recs = []
    with MP(a.workers) as mp:
        for n, r in enumerate(mp.imap_unordered(one, tasks), 1):
            recs.append(r)
            if n % 50 == 0 or n == len(tasks):
                print("  %d/%d %.0fs" % (n, len(tasks), time.time() - t0), flush=True)

    rows = [x for r in recs for x in r["rows"]]
    n = len(rows)

    def stats(field):
        hit = sum(1 for r in rows if r[field])
        return hit, round(hit / n, 4)

    res = {"n_tasks": len(recs), "n_gold": n}
    for tag, fld in (("F10_funcorder", "inA10"), ("F15_funcorder", "inA15"),
                     ("F10_s0order", "inB10"), ("F15_s0order", "inB15")):
        h, rt = stats(fld)
        res[tag] = {"gold_hit": h, "rate": rt}

    # 文件在前 F、但函数在 200 名以外（含完全不在函数序中）
    for F, fld in ((10, "inA10"), (15, "inA15")):
        sub = [r for r in rows if r[fld]]
        outside = [r for r in sub if r["rank"] is None or r["rank"] > 200]
        missing = [r for r in sub if r["rank"] is None]
        res["outside_top200_F%d" % F] = {
            "n": len(outside),
            "of_reachable": len(sub),
            "share_of_reachable": round(len(outside) / len(sub), 4),
            "share_of_all_gold": round(len(outside) / n, 4),
            "not_in_function_order_at_all": len(missing),
        }

    # 逐桶（用 F=15 口径）
    res["by_rank_band_F15"] = dict(Counter(
        ("rank>200" if (r["rank"] is None or r["rank"] > 200)
         else "rank<=200") for r in rows if r["inA15"]))
    res["wall_s"] = round(time.time() - t0, 1)

    with (out / "crosscheck.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out / "summary.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    print("\n输出 %s" % out)


if __name__ == "__main__":
    main()
