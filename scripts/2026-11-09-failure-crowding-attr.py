"""零调用：131 个决策空间 gold 被谁挤掉了？

三个候选解释，逐一定量：
  H1 同文件被兄弟挤掉（Correct File, Wrong Function / premature anchoring）
  H2 在同文件里但文件本身不在前 10 文件
  H3 被完全无关的高分词函数挤掉（BM25 稀释）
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

cats = Counter()
detail = []
for iid, g in gold.items():
    r = cache.get(iid)
    if not r or not g["targets"]:
        continue
    pool = r["pool"]
    top10 = pool[:10]
    top10_files = {c["path"] for c in top10}
    top10_cls = set()
    for c in top10:
        q = c["qname"]
        if "." in q:
            top10_cls.add((c["path"], q.rsplit(".", 1)[0]))
    order = {(c["path"], c["qname"]): i + 1 for i, c in enumerate(pool)}
    for t in g["targets"]:
        t = tuple(t)
        pr = order.get(t)
        if pr is None or pr <= 10:
            continue  # 只看决策空间
        path, qn = t
        # H1: 同文件有 top10 函数
        same_file_hit = path in top10_files
        # H1b: 同类有 top10 函数
        cls = (path, qn.rsplit(".", 1)[0]) if "." in qn else None
        same_cls_hit = cls in top10_cls if cls else False
        # 该文件在 s0_paths 的名次
        fpos = next((i + 1 for i, p in enumerate(r["s0_paths"]) if p == path), None)
        if same_file_hit:
            cats["H1 同文件已有 top10 函数（被兄弟挤掉）"] += 1
        elif fpos and fpos <= 10:
            cats["H2 文件在前10但该文件无函数进top10"] += 1
        elif fpos:
            cats["H3 文件在 S0 11-20"] += 1
        else:
            cats["H4 文件在 S0 20 名之外"] += 1
        detail.append({"iid": iid, "q": qn, "rank": pr, "same_file_hit": same_file_hit,
                       "same_cls_hit": same_cls_hit, "file_s0": fpos})

tot = len(detail)
print(f"决策空间 gold（池内、未进 top10）= {tot}")
print()
for k, v in sorted(cats.items(), key=lambda x: -x[1]):
    print(f"  {k:<44} {v:>3} = {v/tot:>5.1%}")
print()
print(f"其中同类 sibling 已有 top10 函数的: {sum(1 for d in detail if d['same_cls_hit'])} = {sum(1 for d in detail if d['same_cls_hit'])/tot:.1%}")
print()
print("关键判读：若 H1 占多数 → 决策空间的本质是「同文件/同类内的候选选择」，")
print("         这正是源码内容能起作用的地方（名字区分不了，要看代码）。")
