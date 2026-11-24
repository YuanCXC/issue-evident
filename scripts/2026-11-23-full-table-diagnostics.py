"""111 diagnostics: out-of-table picks, target reachability, and where the misses land.

Reads only runs/s2-recovery/111-full-candidate-table inputs and replies. No snapshots, no model calls.
"""
import glob
import json
from collections import Counter

OUT = "runs/s2-recovery/111-full-candidate-table/20261123-full290"


def main():
    entries = {}
    for p in sorted(glob.glob(f"{OUT}/inputs/*.json")):
        e = json.load(open(p, encoding="utf-8"))
        entries[e["iid"]] = e
    replies = {}
    for p in sorted(glob.glob(f"{OUT}/replies/*.json")):
        iid = p.replace("\\", "/").split("/")[-1].replace(".full.json", "")
        replies[iid] = json.load(open(p, encoding="utf-8"))

    # 1. is the gold reachable in the table at all?
    not_in_table = [iid for iid, e in entries.items()
                    if not set(e["gold_targets"]) & {r["path"] for r in e["table"]}]

    # 2. out-of-table picks: are any of them the gold?
    oob_gold, oob_all, short = [], Counter(), 0
    for iid, e in entries.items():
        gold = set(e["gold_targets"])
        audit = (replies.get(iid) or {}).get("audit") or {}
        picks = (replies.get(iid) or {}).get("picks") or []
        for path in audit.get("out_of_table") or []:
            oob_all[path] += 1
            if path in gold:
                oob_gold.append((iid, path))
        if len(picks) < 5:
            short += 1

    # 3. hit / miss by whether the reply was complete
    hit_complete = hit_partial = 0
    miss_complete = miss_partial = 0
    for iid, e in entries.items():
        gold = set(e["gold_targets"])
        picks = (replies.get(iid) or {}).get("picks") or []
        hit = bool(set(picks) & gold)
        if len(picks) == 5:
            hit_complete += int(hit)
            miss_complete += int(not hit)
        else:
            hit_partial += int(hit)
            miss_partial += int(not hit)

    # 4. position of the first hit in S1 order, for hits only
    ranks = []
    for iid, e in entries.items():
        gold = set(e["gold_targets"])
        picks = (replies.get(iid) or {}).get("picks") or []
        got = [p for p in picks if p in gold]
        if got:
            rank = next(r["s1_rank"] for r in e["table"] if r["path"] == got[0])
            ranks.append(rank)

    summary = {
        "gold_not_in_table": not_in_table,
        "tasks_with_short_reply": short,
        "out_of_table_distinct_paths": len(oob_all),
        "out_of_table_picks_total": sum(oob_all.values()),
        "out_of_table_that_were_gold": oob_gold,
        "hit_breakdown": {"complete_hit": hit_complete, "complete_miss": miss_complete,
                          "partial_hit": hit_partial, "partial_miss": miss_partial},
        "first_hit_s1_rank": {
            "n": len(ranks),
            "median": sorted(ranks)[len(ranks) // 2] if ranks else None,
            "min": min(ranks) if ranks else None,
            "max": max(ranks) if ranks else None,
            "at_or_below_60": sum(1 for r in ranks if r <= 60),
            "above_60": sum(1 for r in ranks if r > 60),
        },
        "most_common_out_of_table": oob_all.most_common(10),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    open(f"{OUT}/diagnostics.json", "w", encoding="utf-8").write(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
