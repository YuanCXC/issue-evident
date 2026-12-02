"""Replay the old labels before scoring the same four experiments with audited labels."""
from __future__ import annotations

import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s159replay", ROOT / "scripts/2026-12-02-s3-gold-replay.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
S153, S140, S155, S146 = R.S153, R.S140, R.S155, R.S146
RUNS = R.S156.S154.S142.RUNS
H140 = RUNS / "140-holdout-s3/20261129T1550-arms"
TASKS140 = RUNS / "140-holdout-s3/20261129T1546-precheck/tasks.jsonl"
H155 = RUNS / "155-s3-behavior-difference/20261201T190000-blind"
H158 = RUNS / "158-s3-issue-input-contrast/20261202T004910-arms"


def keys(values):
    return [tuple(v) for v in values]


def audit_maps(out):
    gold = R.frozen_gold(out)
    replay_path = out / "replay/rows.jsonl"
    replay = S153.indexed(replay_path)
    freeze = S155.read(replay_path.with_name("freeze.json"))
    assert set(replay) == set(gold) and freeze["rows_sha256"] == S153.text_hash(replay_path)
    assert freeze["gold_sha256"] == S153.text_hash(out / "gold/rows.jsonl")
    old = {r["iid"]: r for r in S153.jsonl(S140.S.E.LABELS) if r["iid"] in gold}
    assert set(old) == set(gold) and all(m["base_commit"] == old[iid]["base_commit"] for iid, m in gold.items())
    return gold, replay, old


def qualify(p):
    return (p["path"], p["function"]) if p else None


def output_lists(replay, old):
    h127 = S153.indexed(S153.HISTORY / "rows.jsonl")
    h140 = S153.indexed(H140 / "rows.jsonl")
    h155 = S153.indexed(H155 / "rows.jsonl")
    h158 = S153.indexed(H158 / "rows.jsonl")
    tasks140 = S153.indexed(TASKS140)
    assert [len(x) for x in (h127, h140, h155, h158)] == [299, 48, 24, 48]
    cases = {}
    review = []
    for iid, original in h127.items():
        labels = set(keys(old[iid]["targets"]["S1"]))
        arms = {a: keys(replay[iid]["picks"][a]) for a in ("A", "B")}
        for a, proposed in arms.items():
            assert len(set(proposed) & labels) == original["arms"][a]["hits"]["10"], (iid, a)
        cases["127", iid] = arms
    for iid, r in h140.items():
        task = tasks140[iid]
        window = keys(task["keys"])
        assert len(window) == r["n_func"] == replay[iid]["window_members"]
        assert S146.sha(json.dumps(window, ensure_ascii=False)) == replay[iid]["window_order_sha256"], iid
        targets = {v["win_rank"] for v in task["targets_window"]}
        assert set(keys(replay[iid]["old_targets_window"])) == {window[v-1] for v in targets}
        arms = {}
        for arm in ("a", "b"):
            emitted = r[f"{arm}_final"][:10]
            assert sorted(set(emitted) & targets) == r[f"{arm}_hit"]
            arms[arm.upper()] = [window[v-1] for v in emitted]
            assert len(set(arms[arm.upper()]) & set(keys(replay[iid]["old_targets_window"]))) == r[f"{arm}_recall"], (iid, arm)
        cases["140", iid] = arms
    for iid, r in h155.items():
        labels = set(keys(old[iid]["targets"]["S1"]))
        raw = keys(replay[iid]["picks"]["A"])
        nominated = qualify(r["proposal"])
        accepted = bool(r["review"] and r["review"]["verdict"] == "accept")
        if nominated is not None:
            assert (nominated in labels) == r["in_gold"]
            assert (nominated in raw) == r["in_127"], iid
        primary = bool(accepted and nominated in labels and nominated not in raw and not r["issue_named"])
        assert primary == r["primary_hit"], iid
        cases["155", iid] = {"127": raw, "reviewed_prepend": R.S156.prepend(raw, nominated if accepted else None)}
        review.append({"iid": iid, "proposal": nominated, "accepted": accepted, "old_hit": nominated in labels,
                       "issue_named": r["issue_named"], "in_127": nominated in raw})
    for iid, r in h158.items():
        labels = set(keys(old[iid]["targets"]["S1"]))
        raw = keys(replay[iid]["picks"]["A"])
        arms = {arm: R.S156.prepend(raw, tuple(r["nominations"][arm]) if r["nominations"][arm] else None)
                for arm in ("A", "B")}
        arms["original"] = raw
        if r["outputs"] is not None:
            assert arms == {k: keys(v) for k, v in r["outputs"].items()}, iid
        hits = {arm: set(values) & labels for arm, values in arms.items()}
        assert {arm: len(h) for arm, h in hits.items()} == r["hits"], iid
        for ref in ("A", "original"):
            assert hits["B"] - hits[ref] == set(keys(r["B_vs"][ref]["gain"]))
            assert hits[ref] - hits["B"] == set(keys(r["B_vs"][ref]["loss"]))
        cases["158", iid] = arms
    return cases, review, sum(r["outputs"] is None for r in h158.values())


def review_stats(reviews, target_map):
    accepted = [r for r in reviews if r["accepted"]]
    hits = [r for r in accepted if tuple(r["proposal"]) in target_map[r["iid"]]]
    primary = [r for r in hits if not (r["in_127"] or r["issue_named"])]
    return {"accepted": len(accepted), "accepted_hits": len(hits), "accepted_outside_gold": len(accepted) - len(hits),
            "unmentioned_missing_127_hits": len(primary), "primary_cases": [r["iid"] for r in primary]}


def scored(phase, iid, experiment, predictions, old, new, replay):
    labels = old if phase == "old" else new
    window = replay[f"{phase}_targets_window"]
    assert set(keys(window)) <= labels
    hits = {arm: sorted(set(values) & labels) for arm, values in predictions.items()}
    return {"iid": iid, "experiment": experiment, "targets": sorted(labels), "targets_window": window,
            "lists": predictions, "hits": hits, "misses": {arm: sorted(labels - set(h)) for arm, h in hits.items()}}


def tables(rows):
    groups = {}
    for r in rows:
        groups.setdefault(r["experiment"], []).append(r)
    result = {}
    for exp, group in groups.items():
        total = sum(len(r["targets"]) for r in group)
        window = sum(len(r["targets_window"]) for r in group)
        tally = {k: sum(len(r["hits"][k]) for r in group) for k in group[0]["hits"]}
        pairwise = {}
        for right, left in {"127": [("B", "A")], "140": [("B", "A")], "155": [("reviewed_prepend", "127")],
                            "158": [("B", "A"), ("B", "original")]}[exp]:
            gained = lost = 0
            for r in group:
                b, a = (set(keys(r["hits"][arm])) for arm in (right, left))
                gained += len(b-a)
                lost += len(a-b)
            pairwise[f"{right}_vs_{left}"] = {"gain": gained, "lost": lost, "net": gained-lost}
        result[exp] = {"tasks": len(group), "targets": total, "targets_window": window,
                       "cases_without_function_target": sum(not r["targets"] for r in group),
                       "arms": {a: {"hits": v, "recall_at_10": v/total if total else None,
                                    "window_recall_at_10": v/window if window else None} for a, v in tally.items()},
                       "pairs": pairwise}
    return result


def old_snapshot(out):
    scoring = out / "old/rows.jsonl"
    freeze = S155.read(scoring.with_name("freeze.json"))
    assert freeze["rows_sha256"] == S153.text_hash(scoring)
    return {(r["experiment"], r["iid"]): r for r in S153.jsonl(scoring)}


def evidence_for(key, gold, old):
    previous = [{"path": hunk["path"], "old_start": hunk["old_start"], "old_len": hunk["old_len"],
                 "scope_span": [start, end]} for hunk in old["hunks"]
                for p, name, start, end in hunk["assigned_S1"] if (p, name) == key]
    actual = [{"file": f["old_path"] if edit["side"] == "old" else f["new_path"], "side": edit["side"],
               "line": edit["line"], "hunk": edit["hunk"], "binding": edit["binding"], "text": edit["text"]}
              for f in gold["files"] for edit in f["edits"] if "target" in edit and tuple(edit["target"]) == key]
    return {"old_assigned_hunks": previous, "confirmed_changed_lines": actual}


def changed_functions(out, before, after, new_gold, old_gold):
    dest = out / "changes/rows.jsonl"
    existing = {(r["experiment"], r["iid"], r["arm"], r["status"], tuple(r["function"]))
                for r in S153.jsonl(dest)} if dest.exists() else set()
    counts = Counter()
    for row in after:
        exp, iid = row["experiment"], row["iid"]
        old = before[exp, iid]
        old_in = set(keys(old["targets_window"]))
        new_in = set(keys(row["targets_window"]))
        for arm in row["hits"]:
            old_h, new_h = (set(keys(x["hits"][arm])) for x in (old, row))
            old_m, new_m = (set(keys(x["misses"][arm])) for x in (old, row))
            status = {"hit_added": new_h-old_h, "hit_removed": old_h-new_h,
                      "miss_added": new_m-old_m, "miss_removed": old_m-new_m}
            for change, targets in status.items():
                for target in sorted(targets):
                    counts[exp, arm, change] += 1
                    if target in (old_in if change.endswith("removed") else new_in):
                        counts[exp, arm, change+"_in_window"] += 1
                    identity = (exp, iid, arm, change, target)
                    if identity not in existing:
                        S140.append(dest, {"experiment": exp, "iid": iid, "arm": arm, "status": change,
                                          "function": target, "in_window": target in old_in | new_in,
                                          **evidence_for(target, new_gold[iid], old_gold[iid])})
    assert len(list(S153.jsonl(dest))) == sum(c for (_, _, k), c in counts.items() if not k.endswith("_window"))
    result = {}
    for (exp, arm, phase), n in sorted(counts.items()):
        result.setdefault(exp, {}).setdefault(arm, {})[phase] = n
    S153.freeze_file(dest.with_name("freeze.json"), {"rows_sha256": S153.text_hash(dest), "counts": result})
    return result


def phase(out, tag):
    gold, replay, labels = audit_maps(out)
    sources = [S153.HISTORY / n for n in ("rows.jsonl", "requests.jsonl", "summary.json")]
    sources += [H140 / "rows.jsonl", H140 / "summary.json", TASKS140, H155 / "rows.jsonl", H155 / "summary.json",
                H158 / "rows.jsonl", H158 / "summary.json", S140.S.E.LABELS, R.S156.S154.S127.SOURCE]
    S153.freeze_file(out / "historical-inputs.json", {
        "sha256": {str(p.relative_to(ROOT).as_posix()): S153.text_hash(p) for p in sources},
        "gold_rows_sha256": S153.text_hash(out / "gold/rows.jsonl"),
        "reconstructed_rows_sha256": S153.text_hash(out / "replay/rows.jsonl")})
    old = {iid: set(keys(raw["targets"]["S1"])) for iid, raw in labels.items()}
    new = {iid: set(keys(raw["targets"])) for iid, raw in gold.items()}
    before = old_snapshot(out) if tag == "new" else None
    cases, review, extra_158 = output_lists(replay, labels)
    dest = out / tag / "rows.jsonl"
    exists = {(r["experiment"], r["iid"]): r for r in S153.jsonl(dest)} if dest.exists() else {}
    for (exp, iid), predictions in sorted(cases.items()):
        row = scored(tag, iid, exp, predictions, old[iid], new[iid], replay[iid])
        if (exp, iid) not in exists:
            S140.append(dest, row)
        else:
            assert exists[exp, iid] == json.loads(json.dumps(row))
    scored_rows = list(S153.jsonl(dest))
    assert len(scored_rows) == len(cases)
    results = tables(scored_rows)
    review155 = review_stats(review, old if tag == "old" else new)
    if tag == "old":
        s127 = S155.read(S153.HISTORY / "summary.json")
        s140 = S155.read(H140 / "summary.json")
        s155 = S155.read(H155 / "summary.json")
        s158 = S155.read(H158 / "summary.json")
        assert results["127"]["targets"] == s127["gold"] and results["127"]["targets_window"] == s127["window_ceiling"]
        assert all(results["127"]["arms"][a]["hits"] == s127["cells"][a]["hits"]["10"] for a in ("A", "B"))
        assert results["140"]["targets_window"] == s140["targets_window"]
        assert all(results["140"]["arms"][a]["hits"] == s140[f"recall10_{a.lower()}"] for a in ("A", "B"))
        assert review155["accepted"] == s155["review_counts"]["accept"] and review155["accepted_outside_gold"] == s155["accepted_outside_gold"]
        assert review155["unmentioned_missing_127_hits"] == s155["primary_hits"]
        assert all(r["hits"] == s158["hits"][a] for a, r in results["158"]["arms"].items()) and extra_158 == 44
    result = {"rows_sha256": S153.text_hash(dest), "phase": tag, "tasks_and_runs": len(scored_rows),
              "results": results, "original_155_criterion": review155, "reconstructed_158_missing_lists": extra_158}
    if tag == "new":
        result["function_changes"] = changed_functions(out, before, scored_rows, gold, labels)
    S153.freeze_file(dest.with_name("freeze.json"), result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", choices=("old", "new"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    R.memguard.watch(S140.S.RSS_LIMIT)
    phase(args.outdir, args.tag)


if __name__ == "__main__":
    main()
