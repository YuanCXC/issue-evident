"""自查：上一条「body-only 词面分数反向指向 gold」是不是定义恒等式？

in_file_rank 由 pool.py 的 BM25(qname*2 + body) 在同一文件内排序得到。
而竞争者 = 同文件内 in_file_rank 更小的函数。
故「竞争者 BM25 分更高」是**定义上必然成立**，与 gold 是否特殊无关。

验证方式：用与 in_file_rank 不同的、独立于该分数的量做同样比较。
若独立量上也成立 → 才是真信号；若消失 → 上一条作废。
"""
import gzip, json, sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
import evaluate as E, pool as P0

gold = E.load_gold(P0.lite_ids())
cache = {}
with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz", "rt", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            cache[r["iid"]] = r

# 直接检验：in_file_rank 与 score 是否单调一致（同一文件内）
bad = 0
tot = 0
for iid, r in cache.items():
    byfile = {}
    for c in r["pool"]:
        byfile.setdefault(c["path"], []).append(c)
    for path, cs in byfile.items():
        cs2 = sorted(cs, key=lambda c: c["in_file_rank"])
        for a, b in zip(cs2, cs2[1:]):
            tot += 1
            if a["score"] < b["score"]:
                bad += 1
print(f"同文件内，(in_file_rank 更小) 的 score 是否不小于后一个: 违反 {bad}/{tot}")
print()
print("若违反为 0，则 in_file_rank 与 score 完全单调一致——")
print("「竞争者 BM25 分更高」是定义恒等式，上一版的 96.7%/3.3% 不构成新发现。")
print()
print("结论：那条读数**作废**，不得作为「词面信号反向」的证据。")
