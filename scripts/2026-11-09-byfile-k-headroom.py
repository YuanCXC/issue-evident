"""零调用：把 by_file[:3] 放开到 k，可动区间能提到多大？

§7.13 显示 M4F 的 L2→L3 损失（84.6%→30.8%）几乎全部来自 by_file[:3]。
本脚本回答：k 取多少才能让可动区间 >= 60%（§8.3 给下一步的门槛）。

同时给出「放开 k 的代价」：种子数增加 → 规划阶段的候选符号数增加 → token 成本。
"""
import gzip, json, sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import evaluate as E, pool as P0, p1_access as P1
import mechanism as M
import m4_curaloc, m4f_curaloc_body

gold = E.load_gold(P0.lite_ids())
AB = json.load(open(ROOT / "runs/early-probes/009-mechanism-library/20261109T1823-M4F-ablation/result.json", encoding="utf-8"))
iids = [pt["iid"] for pt in AB["per_task"]]
mech = M.REGISTRY["M4F"]()

print("12 题上，把 by_file[:k] 的 k 从 3 放开，看 gold 进入种子集合的比例：")
print()
print(f"{'k':>3} {'gold入种子':>10} {'占比':>8} {'种子总数':>10} {'相对k=3的倍数':>14}")
print("-" * 50)
base = None
for k in (3, 5, 10, 15, 20, 999):
    hit = 0
    tot = 0
    nseed = 0
    for iid in iids:
        g = gold.get(iid)
        if not g or not g["targets"]:
            continue
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid, enable=("open_pool", "structure", "source"))
        try:
            w.build(terms)
            allf = w.all_functions()
            files, seen = [], set()
            for f in allf:
                if f["path"] not in seen:
                    seen.add(f["path"]); files.append(f["path"])
                if len(files) >= mech.params["f_files"]:
                    break
            seeds = set()
            n = 0
            for path in files:
                fl = w.by_file(path)
                take = fl if k == 999 else fl[:k]
                for f in take:
                    n += 1
                    seeds.add((f["path"], f["qname"]))
            nseed += n
            for t in g["targets"]:
                tot += 1
                if tuple(t) in seeds:
                    hit += 1
        finally:
            w.close()
            import pool
            pool.Pool._cache.clear()
    if k == 3:
        base = nseed
    ratio = f"{nseed/base:.1f}x" if base else "-"
    print(f"{k:>3} {hit:>7}/{tot:<3} {hit/tot:>7.1%} {nseed:>10} {ratio:>14}")
print()
print("注：种子数增加会同时增加规划阶段的紧凑描述数量与 token 成本，")
print("    故 k 不是越大越好——需要同时报成本。")
