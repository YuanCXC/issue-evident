"""083 zero-call: does an issue-matched call edge separate files inside one directory?

082/081 established the shape of the failure: the model picks the right MODULE directory
in 16/19 reachable tasks but the right FILE in only 10/19. Inside a directory it sees four
sibling paths and can only guess from the names.

The call graph already carries a fact that was never used: for each candidate, which
function called into it, and under what name. Handing over "some seed called this file"
was useless in 081 because every candidate satisfies it. The question here is whether the
CALLED NAME matches anything the issue asks about - that is a per-candidate difference.

Three signals, all mechanical:

  S1 seed-name hit     a name the issue mentions appears in the callee name
  S2 callee-in-issue   the callee's own name occurs in the issue text
  S3 caller-in-issue   the seed function that made the call is named in the issue

If none of these separates candidates, the experiment is not worth the calls, and this
run says so before any model is invoked.

Also reported: how often the target can be uniquely determined by such a signal, which is
the ceiling for a re-ranking arm.

No model calls.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN081 = ROOT / "runs/s2-recovery/081-seed-neighborhood/20261121-run42"
OUT = ROOT / "runs/s2-recovery/083-issue-edge/20261121-signal42"

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
STOP = {
    "the", "and", "for", "not", "with", "that", "this", "from", "when", "have", "has",
    "was", "were", "are", "but", "can", "cannot", "will", "would", "should", "could",
    "into", "then", "than", "there", "their", "they", "them", "you", "your", "its",
    "it", "is", "be", "to", "of", "in", "on", "at", "as", "by", "or", "if", "we",
    "does", "do", "did", "使用", "问题",
}


def issue_tokens(text):
    """Lowercased identifier-ish tokens the issue mentions, minus prose words."""
    found = set()
    for token in IDENT.findall(text):
        lowered = token.lower()
        if lowered in STOP or len(lowered) < 3:
            continue
        found.add(lowered)
    return found


def caller_tail(caller):
    return caller.rsplit(".", 1)[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    inputs = sorted((RUN081 / "inputs").glob("*.json"))
    if a.limit:
        inputs = inputs[:a.limit]
    rows = []
    for n, path in enumerate(inputs, 1):
        record = json.loads(path.read_text(encoding="utf-8"))
        issue = issue_tokens(record["issue"])
        target = record["gold_targets"][0]
        candidates = record["candidates"]
        per = []
        for cand in candidates:
            names = set()
            callers = set()
            for edge in cand["edges"]:
                # edge text looks like "Axes.bar_label calls _auto_format_str()"
                m = re.match(r"(.+?) calls (.+?)\(\)$", edge)
                if not m:
                    continue
                caller, callee = m.group(1), m.group(2)
                names.add(callee.rsplit(".", 1)[-1].lower())
                callers.add(caller_tail(caller).lower())
            stem = cand["path"].rsplit("/", 1)[-1].removesuffix(".py").lower()
            per.append({
                "path": cand["path"], "prior": cand["prior"],
                "is_target": cand["path"] == target,
                "callee_match": sorted(names & issue),
                "caller_match": sorted(callers & issue),
                "stem_match": stem in issue,
                "dir": cand["path"].rsplit("/", 1)[0],
            })
        # S1: does some candidate's callee name appear in the issue?
        s1 = [c for c in per if c["callee_match"]]
        s2 = [c for c in per if c["caller_match"]]
        s3 = [c for c in per if c["stem_match"]]
        # how many DIRECTORY-SIBLING groups can the signal split?
        groups = {}
        for c in per:
            groups.setdefault(c["dir"], []).append(c)
        multi = {d: v for d, v in groups.items() if len(v) > 1}
        target_dir = target.rsplit("/", 1)[0]
        rows.append({
            "iid": record["iid"], "target": target,
            "target_in_candidates": target in {c["path"] for c in candidates},
            "candidates": len(candidates),
            "multi_file_dirs": len(multi),
            "target_dir_size": len(groups.get(target_dir, [])),
            "s1_callee_matches": len(s1),
            "s1_target_matched": any(c["is_target"] for c in s1),
            "s2_caller_matches": len(s2),
            "s2_target_matched": any(c["is_target"] for c in s2),
            "s3_stem_matches": len(s3),
            "s3_target_matched": any(c["is_target"] for c in s3),
            "s1_unique": len(s1) == 1,
            "s1_examples": [c["callee_match"][:3] for c in s1[:3]],
        })
        if n == 1 or n % 7 == 0 or n == len(inputs):
            print(f"{n}/{len(inputs)} {record['iid']} cand={len(candidates)} "
                  f"s1={len(s1)} s2={len(s2)} s3={len(s3)}", flush=True)

    reach = [r for r in rows if r["target_in_candidates"]]
    summary = {
        "tasks": len(rows),
        "reachable": len(reach),
        "issue_token_signal": {
            name: {
                "tasks_with_any_match": sum(1 for r in rows if r[key] > 0),
                "target_among_matches": sum(1 for r in rows if r[matched]),
                "target_among_matches_of_reachable": sum(1 for r in reach if r[matched]),
                "median_matches_when_any": statistics.median(
                    [r[key] for r in rows if r[key] > 0]) if any(r[key] > 0 for r in rows) else 0,
            }
            for name, key, matched in (
                ("S1_callee_name_in_issue", "s1_callee_matches", "s1_target_matched"),
                ("S2_caller_name_in_issue", "s2_caller_matches", "s2_target_matched"),
                ("S3_file_stem_in_issue", "s3_stem_matches", "s3_target_matched"),
            )
        },
        "uniqueness": {
            "s1_unique_matches_tasks": sum(1 for r in rows if r["s1_unique"]),
            "s1_unique_and_target": sum(1 for r in rows if r["s1_unique"] and r["s1_target_matched"]),
        },
        "directory_pressure": {
            "median_multi_file_dirs": statistics.median([r["multi_file_dirs"] for r in rows]),
            "median_target_dir_size": statistics.median([r["target_dir_size"] for r in rows]),
            "tasks_target_dir_size_ge4": sum(1 for r in rows if r["target_dir_size"] >= 4),
        },
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
