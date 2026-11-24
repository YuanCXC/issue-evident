
"""干净的同题集对比：在完全相同的任务上，比「输出前 10」这个同一预算。

我们的读数来自 order-cache（全仓 BM25 序，已落盘，零重建）。
"""
import json, sys, math
from pathlib import Path
ROOT = Path(r"E:/Code_Personal/Subject/evident")
sys.path.insert(0, str(ROOT/"experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")
import evaluate as E, pool as P0

gold = E.load_gold(P0.lite_ids())
oc = json.loads((ROOT/"runs/early-probes/009-mechanism-library/20261111T1605-budget-zero/order-cache.json").read_text(encoding="utf-8"))

beta = {}
p = Path(r"E:/Code_Personal/Subject/evident-beta/_tmp/iteration96-b3-gap-report-20261024/results.jsonl")
with p.open(encoding="utf-8") as f:
    for line in f:
        if not line.strip(): continue
        d=json.loads(line); beta[d["instance_id"]]=d

def is_test(p):
    segs=p.split("/")
    if any(s in ("test","tests","testing") for s in segs[:-1]): return True
    b=segs[-1]
    return b.startswith("test_") or b.endswith("_test.py") or b=="test.py" or b.startswith("conftest")

# 共同题集：有函数级 gold + order-cache 有 + beta 有
common = sorted([i for i in gold if gold[i]["targets"] and i in oc and "err" not in oc[i] and i in beta])
print("共同题数 %d" % len(common))

tot=0
H={}
for iid in common:
    tot += len(gold[iid]["targets"])
print("gold 总数 %d" % tot)
print()

def recall(keyfn, K=10):
    h=0
    for iid in common:
        tg={(a,b) for a,b in gold[iid]["targets"]}
        h += len(set(keyfn(iid)[:K]) & tg)
    return h

def ours_all(iid, filt=False):
    g = [tuple(x) for x in (oc[iid].get("glob") or [])]
    return [x for x in g if not is_test(x[0])] if filt else g

def beta_fn(iid, K=None):
    fs = ((beta[iid].get("rankings") or {}).get("functions") or [])
    return [(e["path"], e["symbol"]) for e in fs if e.get("symbol")]

print("%-34s %6s %10s %10s" % ("方案", "K", "命中", "召回"))
rows = [
  ("① 我们：全仓BM25（含测试）", lambda i: ours_all(i, False)),
  ("② 我们：全仓BM25 + 剔测试", lambda i: ours_all(i, True)),
  ("③ beta：最终输出序", lambda i: beta_fn(i)),
]
for K in [10, 20, 40]:
    for name, fn in rows:
        h = recall(fn, K)
        print("%-34s %6d %10d %9.2f%%" % (name, K, h, 100*h/tot))
    print()

print("=== 池内召回（不经模型选择，纯检索能拿到多少）===")
# 我们的全仓序前 40（剔测试）
h = recall(lambda i: ours_all(i, True), 40)
print("  我们 全仓BM25+剔测试 前40: %d/%d = %.2f%%" % (h, tot, 100*h/tot))
# beta 的已检查实体全集
h2=0
for iid in common:
    tg={(a,b) for a,b in gold[iid]["targets"]}
    fs=set(beta_fn(iid))
    h2 += len(fs & tg)
print("  beta 已检查实体全集:      %d/%d = %.2f%%" % (h2, tot, 100*h2/tot))
print()
print("说明：beta 平均检查 %.1f 个实体；我们前 40 是同一深度。" % (
    sum(len(beta_fn(i)) for i in common)/len(common)))
