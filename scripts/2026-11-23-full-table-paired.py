"""111 paired comparisons against every zero-call baseline, plus where the hits came from.

Reads only stored artefacts. No API calls.
"""
import glob
import json
from math import comb

OUT = "runs/s2-recovery/111-full-candidate-table/20261123-full290"
PRIOR = "runs/s2-recovery/109-mechanical-baselines/20261123-base299/rows.jsonl"
CONTROL = "runs/s2-recovery/110-judgment-rule/20261123-judgment/picks.jsonl"


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def main():
    entries = {}
    for p in sorted(glob.glob(f"{OUT}/inputs/*.json")):
        e = json.load(open(p, encoding="utf-8"))
        entries[e["iid"]] = e
    hits = {}
    for p in sorted(glob.glob(f"{OUT}/replies/*.json")):
        iid = p.replace("\\", "/").split("/")[-1].replace(".full.json", "")
        v = json.load(open(p, encoding="utf-8"))
        hits[iid] = bool(set(v.get("picks") or []) & set(entries[iid]["gold_targets"]))

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in open(PRIOR, encoding="utf-8") if l.strip()}
    control = {json.loads(l)["iid"]: json.loads(l)
               for l in open(CONTROL, encoding="utf-8") if l.strip()}

    arms = {}
    for arm in ("sr_next5", "func_proj", "dir_import"):
        arms[arm] = {iid: bool(prior[iid]["arms"][arm]["hit"]) for iid in hits}
    arms["control"] = {iid: bool(control[iid]["hits"]["control"]) for iid in hits}

    out = {}
    for arm, values in arms.items():
        only_full = sum(1 for i in hits if hits[i] and not values[i])
        only_arm = sum(1 for i in hits if values[i] and not hits[i])
        both = sum(1 for i in hits if hits[i] and values[i])
        out[arm] = {"baseline_hits": sum(values.values()),
                    "only_full": only_full, "only_baseline": only_arm, "both": both,
                    "neither": len(hits) - only_full - only_arm - both,
                    "net": only_full - only_arm,
                    "p": round(exact_p(only_full, only_arm), 6)}

    # where did the hits come from, in S1 rank space?
    buckets = {"11-60": 0, "61-300": 0}
    for iid, e in entries.items():
        if not hits[iid]:
            continue
        gold = set(e["gold_targets"])
        rank = next(r["s1_rank"] for r in e["table"] if r["path"] in gold)
        buckets["11-60" if rank <= 60 else "61-300"] += 1

    # would a 50-slot table have been enough for these hits?
    summary = {"full_hits": sum(hits.values()),
               "paired": out,
               "hit_gold_s1_rank_bucket": buckets,
               "note": "p is two-sided exact McNemar (binomial sign test on discordant pairs)"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    open(f"{OUT}/paired.json", "w", encoding="utf-8").write(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
