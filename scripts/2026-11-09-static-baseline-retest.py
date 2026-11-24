"""自查 §7.3：我测的「文件内名次优先」是不是错的基线？

原实现：sorted(pool, key=(in_file_rank, s0_rank)) → 全局按「文件内第几名」排序，
即所有文件的第1名先、再所有文件的第2名……这**不是**「每文件取前 k 个」。

正确基线应是：取 S0 前 N 个文件，每文件取 in_file_rank 前 k 个。
这正是 005/007 的 FF/FR 族。必须重测，否则 §7.3 的「静态全无效」站不住。
"""
import gzip, json, sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import evaluate as E, pool as P0

gold = E.load_gold(P0.lite_ids())
cache = {}
with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz", "rt", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            cache[r["iid"]] = r

def run(name, fn):
    hit = 0
    tot = 0
    for iid, g in gold.items():
        r = cache.get(iid)
        if not r or not g["targets"]:
            continue
        pool = r["pool"]
        gset = {tuple(t) for t in g["targets"]}
        out = fn(pool, r["s0_paths"])[:10]
        hit += len(gset & set(out))
        tot += len(gset)
    print(f"  {name:<42} {hit:>3} / {tot} = {hit/tot:>6.2%}")
    return hit

print("重测：各种静态策略的命中（输出 top-10）")
print()
run("M0 = 池内原序前10", lambda pool, s0: [(c["path"], c["qname"]) for c in pool[:10]])

# 错误基线（原 §7.3 用的）
def bad(pool, s0):
    o = sorted(pool, key=lambda c: (c["in_file_rank"], c["s0_rank"]))
    return [(c["path"], c["qname"]) for c in o]
run("[原§7.3] 全局按 in_file_rank 排序", bad)

# 正确基线：S0 前 N 文件 × 每文件 in_file_rank 前 k
def perfile(N, k):
    def f(pool, s0):
        byf = {}
        for c in pool:
            byf.setdefault(c["path"], []).append(c)
        out = []
        for p in s0[:N]:
            for c in sorted(byf.get(p, []), key=lambda c: c["in_file_rank"])[:k]:
                out.append((c["path"], c["qname"]))
        return out
    return f

for N, k in ((10, 1), (10, 2), (10, 3), (10, 5), (10, 10), (20, 5), (50, 5)):
    run(f"S0前{N}文件 × 每文件内前{k}", perfile(N, k))

# 全池按 s0_rank 取前 10（= M0 的另一写法，应相同）
run("全池按 s0_rank 前10", lambda pool, s0: [(c["path"], c["qname"]) for c in sorted(pool, key=lambda c: c["s0_rank"])][:10])
