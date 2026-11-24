"""Two follow-ups on the 101 rank diagnostic, still zero-call.

1. Raw vs kept rank. The validator drops out-of-table paths before scoring, so the rank of the
   first gold is a position among *kept* items. If a model emitted out-of-table paths ahead of
   the gold, the kept rank understates the true return position. This recomputes both and
   reports how many tasks are affected.

2. Sample size. 100's paired design had 10 discordant tasks out of 42 (23.8%). Given that
   discordance rate, how many independent tasks are needed to detect a net gain of a given
   size with the same paired test? Reported for several candidate effects so the next round
   can be sized rather than guessed.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/101-rank-diagnostic/20261122-rank42"
ARMS = ("paths", "source")
PICKS = 5


def raw_rank(parsed, gold):
    """Position of the first gold among *all* returned items, ignoring validation."""
    if not isinstance(parsed, dict):
        return None
    items = parsed.get("pick")
    if not isinstance(items, list):
        return None
    for i, item in enumerate(items, 1):
        value = item.get("path") if isinstance(item, dict) else item
        if isinstance(value, str) and value.strip() in gold:
            return i if i <= PICKS else None
    return None


def main():
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    replies = {}
    for p in (RUN / "replies").iterdir():
        iid, stage, _ = p.name.split(".", 2)
        replies[(iid, stage)] = json.loads(p.read_text(encoding="utf-8"))

    report = {"raw_vs_kept": {}, "sample_size": {}}

    # ---------- 1. raw vs kept rank ----------
    diffs = []
    for arm in ARMS:
        shifted, checked, lost = 0, 0, 0
        for iid in sorted(entries):
            gold = set(entries[iid]["gold_targets"])
            value = replies.get((iid, arm)) or {}
            kept = value.get("picks") or []
            dropped = value.get("audit", {}).get("out_of_table") or []
            kept_rank = next((i for i, p in enumerate(kept, 1) if p in gold), None)
            raw = raw_rank(value.get("parsed"), gold)
            checked += 1
            if kept_rank != raw:
                shifted += 1
                diffs.append({"iid": iid, "arm": arm, "kept_rank": kept_rank,
                              "raw_rank": raw, "dropped": dropped})
            if kept_rank and raw is None:
                lost += 1
        report["raw_vs_kept"][arm] = {
            "tasks": checked, "kept_rank_differs_from_raw": shifted,
            "hit_but_gold_beyond_fifth_raw": lost, "detail": [d for d in diffs if d["arm"] == arm]}

    # ---------- 2. sample size for a paired binary comparison ----------
    # McNemar: n = (z_a/2 * sqrt(pi) + z_b * sqrt(pi - delta^2))^2 / delta^2
    # pi = discordant rate (p01 + p10), delta = p01 - p10
    z_a, z_b = 1.959963985, 0.841621234   # two-sided 0.05, power 0.80
    observed_discordant = 10 / 42
    sizes = {}
    for label, disc, delta in (
        ("observed (disc 0.238, delta -0.0476)", observed_discordant, -0.0476),
        ("gain +5 net per 42 (delta 0.119)", 0.30, 0.119),
        ("gain +3 net per 42 (delta 0.071)", 0.28, 0.071),
        ("gain +2 net per 42 (delta 0.048)", 0.26, 0.048),
        ("gain +1 net per 42 (delta 0.024)", 0.25, 0.024),
    ):
        pi = disc
        n = (z_a * math.sqrt(pi) + z_b * math.sqrt(max(1e-9, pi - delta ** 2))) ** 2 / delta ** 2
        sizes[label] = {"assumed_discordant": disc, "delta": delta,
                        "tasks_needed": int(math.ceil(n)),
                        "requests_two_arms": int(math.ceil(n)) * 2}
    report["sample_size"] = {
        "rule": "McNemar, two-sided alpha 0.05, power 0.80, paired binary Hit@5",
        "observed_discordant_rate_42_tasks": round(observed_discordant, 4),
        "sizes": sizes,
        "note": "tasks, not requests; each task costs two requests in a two-arm design",
    }

    (OUT / "followups.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
