"""零调用：全量口径下，「起点选错文件」与「文件内选错函数」各占多少？

M4 的起点来自一次模型调用，在 plan 里同时选 start_symbol 与 relation。
但 start_symbol 只能在 idx（= F=10 文件 × 每文件前 3 函数 = 30 个符号）里选。
故：
  - 若 gold 文件不在 top-10 文件 → 起点必然选错（文件层）
  - 若 gold 文件在 top-10 但 gold 不在该文件前 3 → 起点必然选错（函数层 by_file[:3]）
  - 只有 gold 恰在前 3 时，起点才「可能」选对

这就是 §17.29 测的东西，但它只是 12 题。这里在全量 372 gold 上复核。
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
for iid, g in gold.items():
    r = cache.get(iid)
    if not r or not g["targets"]:
        continue
    pool = r["pool"]
    # 全仓函数序里前 10 个不同文件
    files, seen = [], set()
    for c in pool:            # 注意：pool 只有前 200，文件序近似
        if c["path"] not in seen:
            seen.add(c["path"]); files.append(c["path"])
        if len(files) >= 10:
            break
    for t in g["targets"]:
        t = tuple(t)
        if t[0] not in files:
            cats["① gold 文件不在池前10文件 → 起点必然错"] += 1
            continue
        infile = [c for c in pool if c["path"] == t[0]]
        pos = next((i + 1 for i, c in enumerate(infile) if c["qname"] == t[1]), None)
        if pos is None:
            cats["① gold 文件在前10但 gold 不在池内"] += 1
        elif pos <= 3:
            cats["③ gold 在文件前3 → 起点可选对"] += 1
        else:
            cats["② gold 文件在前10 但不在文件前3 → 起点必然错"] += 1

tot = sum(cats.values())
print(f"372 gold 逐条归到「起点可达性」:")
for k, v in sorted(cats.items()):
    print(f"  {k:<46} {v:>4} = {v/tot:>5.1%}")
print()
print("即使起点全选对（③），也只有", cats["③ gold 在文件前3 → 起点可选对"], "个 gold 可被触及。")
print("这解释了为什么 M4F 无论怎么改读取窗口都测不出增益：")
print("可动区间被「起点可达性」封在", f"{cats['③ gold 在文件前3 → 起点可选对']/tot:.1%}", "。")
