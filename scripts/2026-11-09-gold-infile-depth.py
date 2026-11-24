"""零调用：131 个决策空间 gold 的「可判定性」前置测量。

问题：若给一个完美的判定器（能正确识别 gold），它需要读多少个函数才能拿到 gold？
      若所需读取数 <= M4F 的 max_bodies=5，说明空间在预算内存在；
      若远超，说明不是「选择」问题而是「候选组织」问题。

同时测：gold 在它所在文件的 in_file_rank 分布 —— 这决定了
      「按文件内名次读前 k 个」这种零成本策略能否覆盖。
"""
import gzip, json, sys
from collections import Counter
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

# 决策空间 gold：池内 rank>10
dec = []
for iid, g in gold.items():
    r = cache.get(iid)
    if not r or not g["targets"]:
        continue
    order = {(c["path"], c["qname"]): i + 1 for i, c in enumerate(r["pool"])}
    meta = {(c["path"], c["qname"]): c for c in r["pool"]}
    for t in g["targets"]:
        t = tuple(t)
        pr = order.get(t)
        if pr is None or pr <= 10:
            continue
        m = meta[t]
        # 该文件内，严格比 gold 名次更好的函数有几个（= 要读几个才能轮到它）
        same_file_better = sum(1 for c in r["pool"] if c["path"] == t[0] and c["in_file_rank"] < m["in_file_rank"])
        dec.append({"iid": iid, "q": t[1], "pool_rank": pr,
                    "in_file_rank": m["in_file_rank"],
                    "n_before_in_file": same_file_better})

print(f"决策空间 gold = {len(dec)}")
print()
print("=== 在该文件内，名次优于 gold 的池内函数个数（= 按文件内名次读要读几个）===")
bands = Counter()
for d in dec:
    n = d["n_before_in_file"]
    bands["0 (文件内第1)" if n == 0 else
          "1-4" if n < 5 else
          "5-9" if n < 10 else
          "10-19" if n < 20 else ">=20"] += 1
for k in ("0 (文件内第1)", "1-4", "5-9", "10-19", ">=20"):
    print(f"  {k:<14} {bands[k]:>3} = {bands[k]/len(dec):>5.1%}")
print()
cum = 0
for k in ("0 (文件内第1)", "1-4", "5-9", "10-19", ">=20"):
    cum += bands[k]
    print(f"  累计 <= {k}: {cum} = {cum/len(dec):.1%}")
print()
print("=== in_file_rank 分布 ===")
b2 = Counter()
for d in dec:
    r = d["in_file_rank"]
    b2["1-3" if r <= 3 else "4-5" if r <= 5 else "6-10" if r <= 10 else "11+" ] += 1
for k in ("1-3", "4-5", "6-10", "11+"):
    print(f"  in_file_rank {k:<6} {b2[k]:>3} = {b2[k]/len(dec):>5.1%}")
