"""Zero-call decision analysis for 059: is the read budget causally responsible at all?

Compares the recorded ranking against the same reply restricted to base cards, which is
what a zero-read S2 would have offered. Any gold recovered outside that ceiling is the
only possible contribution of the read budget.
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_decision", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m
KS = (1, 3, 5, 10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    manifest = d.load(out / "manifest.json")
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    result = {"tasks": len(rows), "groups": {}, "ranking_identity": {}, "unique_gold": {}}
    all_unique = {arm: set() for arm in b.ARMS}
    for name, iids in manifest["groups"].items():
        subset = [r for r in rows if r["iid"] in iids]
        g = {"tasks": len(subset), "arms": {}}
        for arm in b.ARMS:
            full = {str(k): 0 for k in KS}
            base_only = {str(k): 0 for k in KS}
            only_from_read = {str(k): set() for k in KS}
            for row in subset:
                iid = row["iid"]
                p = d.load(out / "inputs" / (iid + ".json"))
                base = {c["path"] for c in p["online"]["cards"]}
                seeds = set(p["online"]["seeds"])
                miss = set(originals[iid]["gold_files"]) - seeds
                ranking = row["arms"][arm]["ranking"]
                restricted = [x for x in ranking if x in base]
                for k in KS:
                    full[str(k)] += len(miss & set(ranking[:k]))
                    base_only[str(k)] += len(miss & set(restricted[:k]))
                    only_from_read[str(k)] |= (miss & set(ranking[:k])) - set(restricted[:k])
            g["arms"][arm] = {
                "full_ranking": full, "base_cards_only": base_only,
                "gained_only_from_appended_cards": {k: sorted(v) for k, v in only_from_read.items()},
                "lost_by_restricting_to_base": {k: full[k] - base_only[k] for k in full}}
            for k in KS:
                all_unique[arm] |= only_from_read[str(k)]
        result["groups"][name] = g
    identical = Counter()
    for row in rows:
        r100 = row["arms"]["independent"]["ranking"]
        for arm in ("merged", "mechanical"):
            if r100 == row["arms"][arm]["ranking"]:
                identical[arm + "_vs_independent_same_order"] += 1
            elif r100[:5] == row["arms"][arm]["ranking"][:5]:
                identical[arm + "_vs_independent_same_top5"] += 1
    result["ranking_identity"] = dict(identical)
    result["unique_gold_from_appended_any_k"] = {arm: sorted(v) for arm, v in all_unique.items()}
    # Cost to obtain the single differing outcome.
    union = manifest["groups"]["union"]
    u = result["groups"]["union"]["arms"]
    result["decision"] = {
        "at5_independent": u["independent"]["full_ranking"]["5"],
        "at5_merged": u["merged"]["full_ranking"]["5"],
        "at5_mechanical": u["mechanical"]["full_ranking"]["5"],
        "at5_base_only_independent": u["independent"]["base_cards_only"]["5"],
        "at5_base_only_merged": u["merged"]["base_cards_only"]["5"],
        "at5_base_only_mechanical": u["mechanical"]["base_cards_only"]["5"],
        "read_budget_contribution_at5": {arm: len(v["gained_only_from_appended_cards"]["5"])
                                         for arm, v in u.items()},
        "tokens_independent": 967645, "tokens_merged": 966507, "tokens_mechanical": 494771}
    result["api_calls"] = 0
    result["script_sha256"] = d.digest(Path(__file__))
    m.save(out / "decision-analysis.json", result)
    print(json.dumps(result["groups"]["union"], ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k not in ("groups",)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()