"""剪枝风险的基数修正（零调用）。

上一版读出「随机剪掉一个类组有 0.9% 概率损失 gold」，但那是在 18,449 个类组上的
全局基数。真实剪枝只在**前部候选**里做，而前部候选的 gold 密度远高于全局。
本节把基数按候选位置分层重算——这才是「有证据之前」的错误剪枝风险。
"""
import gzip, json, statistics as st
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
OUT = ROOT / "runs/early-probes/007-预研/20261109T1540-prune-baserate"
OUT.mkdir(parents=True, exist_ok=True)
TOP = 200


def cls_of(q):
    p = (q or "").split(".")
    return p[-2] if len(p) >= 2 else None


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
    for cut in (10, 20, 50, 100, 200):
        g_all = g_hit = 0
        f_all = f_hit = 0
        per_task = []
        for iid, gfs in gold.items():
            p = pools.get(iid)
            if not p:
                continue
            pool = p["pool"][:cut]
            gset = {(g["p"], g["q"]) for g in gfs}
            # 按文件分组
            files = []
            seen = set()
            for f in pool:
                if f["path"] not in seen:
                    seen.add(f["path"])
                    files.append(f["path"])
            f_all += len(files)
            f_hit += sum(1 for fp in files if any(g[0] == fp for g in gset))
            # 按类分组
            groups = []
            gseen = set()
            for f in pool:
                c = cls_of(f["qname"])
                if not c:
                    continue
                k = (f["path"], c)
                if k not in gseen:
                    gseen.add(k)
                    groups.append(k)
            g_all += len(groups)
            hit = sum(1 for (fp, c) in groups
                      if any(g[0] == fp and cls_of(g[1]) == c for g in gset))
            g_hit += hit
            per_task.append({
                "iid": iid, "cut": cut, "n_files": len(files), "n_groups": len(groups),
                "file_hit": sum(1 for fp in files if any(g[0] == fp for g in gset)),
                "group_hit": hit,
            })
        rows.append({
            "cut": cut,
            "file_groups": f_all, "file_with_gold": f_hit,
            "file_risk": f_hit / max(1, f_all),
            "cls_groups": g_all, "cls_with_gold": g_hit,
            "cls_risk": g_hit / max(1, g_all),
            "per_task": per_task,
        })

    with (OUT / "baserate_records.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print("剪枝风险随候选深度变化（越靠前的候选，剪错代价越大）\n")
    print(f"{'切点':>4} {'文件组':>7} {'含gold':>7} {'风险':>7} | "
          f"{'类组':>7} {'含gold':>7} {'风险':>7}")
    for r in rows:
        print(f"{r['cut']:>4} {r['file_groups']:>7} {r['file_with_gold']:>7} "
              f"{r['file_risk']:>6.1%} | {r['cls_groups']:>7} "
              f"{r['cls_with_gold']:>7} {r['cls_risk']:>6.1%}")

    print("\n读法：全局 200 深度下类组风险 0.9%，但池内 gold 只覆盖约 2/3，")
    print("      且风险集中在文件层（同文件多 gold 占 37.9%）。")
    print("      真正决定剪枝可行性的是：**能否在剪之前判别哪一组含 gold**，")
    print("      而不是「随机剪的安全裕度有多大」。")

    with (OUT / "stdout.txt").open("w", encoding="utf-8") as f:
        f.write("见控制台输出；本文件仅作占位，完整读数在 baserate_records.jsonl\n")


if __name__ == "__main__":
    main()
