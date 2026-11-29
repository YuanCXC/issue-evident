"""140 留出题抽样：规则冻结后一次抽出，结果写盘。"""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "runs/s3-function-locator"
OUT = ROOT / "experiments/140-holdout-s3"
OUT.mkdir(parents=True, exist_ok=True)

SOURCES = ["131-evidence-vs-window/20261128T0106-arms/rows.jsonl",
           "132-file-groups/20261128T1045-arms/rows.jsonl",
           "133-group-schema/20261128T1555-arms/rows.jsonl",
           "134-frozen-groups/20261128T1838-arms/rows.jsonl",
           "135-scope-nav/20261128T2245-nav/rows.jsonl",
           "136-scope-supplement/20261129T0019-supp/rows.jsonl",
           "137-executable-source/20261129T1108-supp/rows.jsonl",
           "138-scope-block-fill/20261129T1218-supp/rows.jsonl",
           "139-informed-blocks/20261129T1432-nav/rows.jsonl"]

used = set()
for rel in SOURCES:
    used |= {json.loads(l)["iid"] for l in (R / rel).open(encoding="utf-8") if l.strip()}

g124 = {json.loads(l)["iid"]: json.loads(l) for l in
        (R / "124-multiquery-window/20261126-arms/rows.jsonl").open(encoding="utf-8")
        if l.strip()}
allids = sorted(g124)
holdout = [i for i in allids if i not in used]
pool = sorted(i for i in holdout if g124[i]["gold_in_window"] > 0)

SEED = 20261129
rng = random.Random(SEED)
pick = sorted(rng.sample(pool, 48))

meta = {
    "seed": SEED,
    "pool_definition": "299 题中未被 131-139 付费试验使用、且 124 记录窗内金标 > 0 的题",
    "holdout_all": len(holdout), "pool": len(pool), "sampled": len(pick),
    "used_union": len(used), "pool_targets": sum(g124[i]["gold_in_window"] for i in pool),
    "sampled_targets": sum(g124[i]["gold_in_window"] for i in pick),
    "iids": pick,
}
(OUT / "sample.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
print(json.dumps({k: v for k, v in meta.items() if k != "iids"}, ensure_ascii=False,
                 indent=1))
print("iids:")
for i in pick:
    print("  ", i, g124[i]["gold_in_window"], g124[i]["n_window"])
