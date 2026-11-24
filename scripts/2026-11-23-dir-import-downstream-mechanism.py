"""112 mechanism: why does +10 gold files in the window produce -3 recall@10?

Splits the 299 tasks three ways:
  A  tasks where extra files brought a gold FILE that s1_10 did not have
  B  tasks where both arms had every gold file (pure displacement risk)
  C  tasks where the extra files brought no gold at all (pure cost)
"""
import json

OUT = "runs/s2-recovery/112-dir-import-downstream/20261123-full299"
rows = [json.loads(l) for l in open(f"{OUT}/rows.jsonl", encoding="utf-8") if l.strip()]
print("tasks", len(rows))

brought = []
both_had = []
no_gold = []
for r in rows:
    b = r["cells"]["s1_10"]
    p = r["cells"]["s1_10_plus"]
    if p["gold_files_in_window"] > b["gold_files_in_window"]:
        brought.append(r)
    elif p["gold_files_in_window"] == b["gold_files_in_window"] and b["gold_files_in_window"] > 0:
        both_had.append(r)
    elif p["gold_files_in_window"] == b["gold_files_in_window"] == 0:
        no_gold.append(r)
    else:
        both_had.append(r)

def summarize(label, group):
    if not group:
        return
    hb = sum(r["cells"]["s1_10"]["hits"]["10"] for r in group)
    hp = sum(r["cells"]["s1_10_plus"]["hits"]["10"] for r in group)
    ng = sum(r["n_gold"] for r in group)
    up = sum(1 for r in group if r["cells"]["s1_10_plus"]["hits"]["10"] > r["cells"]["s1_10"]["hits"]["10"])
    dn = sum(1 for r in group if r["cells"]["s1_10_plus"]["hits"]["10"] < r["cells"]["s1_10"]["hits"]["10"])
    print(f"{label:34s} n={len(group):4d} gold={ng:4d}  base={hb:4d} plus={hp:4d} "
          f"delta={hp-hb:+4d}  up={up:3d} down={dn:3d}")

summarize("A extra brought a gold file", brought)
summarize("B both arms had gold files", both_had)
summarize("C extra brought no gold", no_gold)

print()
print("A detail (extra brought gold):")
for r in brought:
    b = r["cells"]["s1_10"]["hits"]["10"]
    p = r["cells"]["s1_10_plus"]["hits"]["10"]
    print(f"  {r['iid']:38s} goldfiles {b and r['cells']['s1_10']['gold_files_in_window']}"
          f"->{r['cells']['s1_10_plus']['gold_files_in_window']}"
          f"  k10 {b}->{p}  ncand {r['cells']['s1_10']['n_cand']}"
          f"->{r['cells']['s1_10_plus']['n_cand']}")
