"""逐层拆解 M4F 在 12 题上的 gold 流失，把「容量」与「实现」分开。

层级：
  L0 全部 gold                      372（全量）/ 13（12题）
  L1 gold 文件在池前10文件内
  L2 gold 在池前200（可访问宇宙内）
  L3 gold 进入 seed 集合（F=10 文件 × 每文件前3）—— 本实现硬编码
  L4 gold 进入 execute 的 20 个候选
  L5 gold 被 read_evidence 读到
  L6 gold 在 top-10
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
cache = {}
with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz", "rt", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            cache[r["iid"]] = r

AB = json.load(open(ROOT / "runs/early-probes/009-mechanism-library/20261109T1823-M4F-ablation/result.json", encoding="utf-8"))
mech = M.REGISTRY["M4F"]()
cnt = {k: 0 for k in ("L0", "L1", "L2", "L3", "L4", "L5", "L6")}
rows = []
for pt in AB["per_task"]:
    iid = pt["iid"]
    g = gold.get(iid)
    if not g or not g["targets"]:
        continue
    terms, _ = P0.issue_terms(iid)
    w = P1.P1World(iid, enable=("open_pool", "structure", "source"))
    try:
        w.build(terms)
        allf = w.all_functions()
        pool200 = {(c["path"], c["qname"]) for c in cache[iid]["pool"]}
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"]); files.append(f["path"])
            if len(files) >= mech.params["f_files"]:
                break
        idx = {}
        n = 0
        for path in files:
            for f in w.by_file(path)[:3]:
                n += 1
                idx[f"S{n}"] = f
        seeds = {(f["path"], f["qname"]) for f in idx.values()}
        start = pt.get("plan_start")
        start_f = w.function(*start) if start else None
        if start_f is None:
            cands = []
        else:
            plan = {"start": start_f, "start_key": None,
                    "relation": "contain", "hypothesis": None}
            cands = mech.execute(w, plan, idx, budget=20)
        candset = {(f["path"], f["qname"]) for f in cands}
        bodies = mech.read_evidence(w, {"start": start_f}, cands) if start_f else []
        readset = {(b["func"]["path"], b["func"]["qname"]) for b in bodies}
        top10 = {tuple(x) for x in (pt["B"].get("pred") or [])[:10]}
        for t in g["targets"]:
            t = tuple(t)
            cnt["L0"] += 1
            inL = ["L0"]
            if t[0] in files: cnt["L1"] += 1; inL.append("L1")
            if t in pool200: cnt["L2"] += 1; inL.append("L2")
            if t in seeds: cnt["L3"] += 1; inL.append("L3")
            if t in candset: cnt["L4"] += 1; inL.append("L4")
            if t in readset: cnt["L5"] += 1; inL.append("L5")
            if t in top10: cnt["L6"] += 1; inL.append("L6")
            rows.append({"iid": iid, "gold": t, "levels": inL})
    finally:
        w.close()
        import pool
        pool.Pool._cache.clear()

print("12 题 13 个 gold 的逐层留存：")
labels = {"L0": "全部 gold", "L1": "文件在池前10文件", "L2": "gold 在池前200",
          "L3": "进 seed（本实现 :3）", "L4": "进 execute 20 候选",
          "L5": "被读到", "L6": "进 top-10"}
for k in ("L0", "L1", "L2", "L3", "L4", "L5", "L6"):
    print(f"  {labels[k]:<24} {cnt[k]:>2} / {cnt['L0']}  = {cnt[k]/cnt['L0']:>6.1%}")
print()
for r in rows:
    print(f"  {r['iid']:<38} {r['gold'][1][:28]:<30} {'->'.join(r['levels'])}")
