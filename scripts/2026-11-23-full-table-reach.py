"""111: separate the hits that only the full table could reach from those a 50-slot table held.

A gold file at S1 rank > 60 was absent from 074/100's frozen 50-slot table, so any hit on such a
task is structurally unreachable for the earlier stage. Counting those separately states precisely
what extending the table bought, without comparing across batches.
"""
import glob
import json

OUT = "runs/s2-recovery/111-full-candidate-table/20261123-full290"


def main():
    entries = {}
    for p in sorted(glob.glob(f"{OUT}/inputs/*.json")):
        e = json.load(open(p, encoding="utf-8"))
        entries[e["iid"]] = e
    rows = []
    for p in sorted(glob.glob(f"{OUT}/replies/*.json")):
        iid = p.replace("\\", "/").split("/")[-1].replace(".full.json", "")
        v = json.load(open(p, encoding="utf-8"))
        picks = v.get("picks") or []
        gold = set(entries[iid]["gold_targets"])
        if not (set(picks) & gold):
            continue
        rank = next(r["s1_rank"] for r in entries[iid]["table"] if r["path"] in gold)
        rows.append({"iid": iid, "gold_rank": rank,
                     "reachable_before": rank <= 60,
                     "pick_position": next(i for i, q in enumerate(picks, 1) if q in gold)})
    rows.sort(key=lambda r: r["gold_rank"])
    new = [r for r in rows if not r["reachable_before"]]
    old = [r for r in rows if r["reachable_before"]]
    summary = {
        "hits_total": len(rows),
        "reachable_in_50_slot_table": len(old),
        "only_reachable_with_full_table": len(new),
        "new_reach_detail": new,
        "pick_position_median": sorted(r["pick_position"] for r in rows)[len(rows) // 2],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    open(f"{OUT}/reach.json", "w", encoding="utf-8").write(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
