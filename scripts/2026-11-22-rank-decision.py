"""Decision-relevant readings on the 101 rank data, still zero-call.

Three questions a downstream actually asks:

1. If it reads files in returned order and stops at the first hit, how many files does it read
   per task? This is the only case where rank has direct value.
2. Is the rank-1 rate among hits different between arms, or is the MRR gap an artefact of a few
   tasks? Reported with an exact test.
3. Does the kept rank faithfully represent what the model returned? Already answered for the
   drop case; here we only restate the cap behaviour so the reads-to-hit number is honest.
"""
from __future__ import annotations

import json
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/101-rank-diagnostic/20261122-rank42"
ARMS = ("paths", "source")
PICKS = 5


def fisher_two_sided(a, b, c, d):
    """Exact two-sided Fisher test on the 2x2 table [[a,b],[c,d]]."""
    n = a + b + c + d
    row1, col1 = a + b, a + c
    def prob(x):
        return comb(row1, x) * comb(n - row1, col1 - x) / comb(n, col1)
    lo = max(0, col1 - (n - row1))
    hi = min(row1, col1)
    obs = prob(a)
    return min(1.0, sum(prob(x) for x in range(lo, hi + 1) if prob(x) <= obs + 1e-12))


def main():
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    replies = {}
    for p in (RUN / "replies").iterdir():
        iid, stage, _ = p.name.split(".", 2)
        replies[(iid, stage)] = json.loads(p.read_text(encoding="utf-8"))

    report = {}
    ranks = {a: [] for a in ARMS}
    reads = {a: [] for a in ARMS}     # reads until first hit, capped
    for iid in sorted(entries):
        gold = set(entries[iid]["gold_targets"])
        for arm in ARMS:
            value = replies.get((iid, arm)) or {}
            picks = value.get("picks") or []
            rank = next((i for i, p in enumerate(picks, 1) if p in gold), None)
            ranks[arm].append(rank)
            # downstream reads in order, stops at first hit, gives up after 5 files
            reads[arm].append(rank if rank else PICKS)

    # 1. reads to first hit, capped at 5 (downstream reads in order)
    report["reads_to_first_hit"] = {
        arm: {"mean": round(sum(reads[arm]) / len(reads[arm]), 3),
              "total": sum(reads[arm]),
              "tasks": len(reads[arm])} for arm in ARMS}
    d = [reads["source"][i] - reads["paths"][i] for i in range(len(reads["paths"]))]
    report["reads_to_first_hit"]["paired_diff"] = {
        "mean": round(sum(d) / len(d), 3), "net": sum(d),
        "wins": sum(1 for x in d if x < 0), "losses": sum(1 for x in d if x > 0),
        "ties": sum(1 for x in d if x == 0)}

    # 2. rank-1 rate among hits
    a_hits = [r for r in ranks["paths"] if r]
    b_hits = [r for r in ranks["source"] if r]
    a_r1 = sum(1 for r in a_hits if r == 1)
    b_r1 = sum(1 for r in b_hits if r == 1)
    report["rank1_among_hits"] = {
        "paths": {"rank1": a_r1, "hits": len(a_hits), "rate": round(a_r1 / len(a_hits), 3)},
        "source": {"rank1": b_r1, "hits": len(b_hits), "rate": round(b_r1 / len(b_hits), 3)},
        "fisher_exact_p": round(fisher_two_sided(a_r1, len(a_hits) - a_r1,
                                                 b_r1, len(b_hits) - b_r1), 4),
        "note": "conditional on hitting; both arms have small denominators"}

    # 3. MRR under a reads-to-first-hit lens: reciprocal of reads, capped arms score 0
    for arm in ARMS:
        mrr = [1.0 / r if r else 0.0 for r in ranks[arm]]
        report.setdefault("mrr5_by_arm", {})[arm] = round(sum(mrr) / len(mrr), 4)

    (OUT / "decision.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
