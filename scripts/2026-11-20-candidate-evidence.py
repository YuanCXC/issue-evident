"""074: fixed candidate set, two evidence arms - paths only vs paths plus skeletons.

Protocol: experiments/074-candidate-evidence/README.md

The only difference between arms is the evidence given per candidate. Candidate set, order,
task, model and temperature are identical, so a difference is attributable to evidence alone.

Modes: prepare | gate | run | verify
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.util
import json
import sqlite3
import statistics
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov074", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

# d: dual-branch (load/digest/stamp/resolve/SETTINGS); d.m: 054 base; d.r: relation-jump persist
d_spec = importlib.util.spec_from_file_location("dual074", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m
budget_spec = importlib.util.spec_from_file_location("budget074", ROOT / "scripts/2026-11-19-directed-budget.py")
budget = importlib.util.module_from_spec(budget_spec)
budget_spec.loader.exec_module(budget)
expenses = budget.expenses

# 065 v3 provides file_payload (capped s4_calls skeletons)
prep_spec = importlib.util.spec_from_file_location(
    "prep065v3", ROOT / "scripts/2026-11-19-model-symbol-jump-prepare-v3.py")
prep = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(prep)

EXPERIMENT = "074-candidate-evidence"
BASE = ROOT / "runs" / EXPERIMENT
PROTOCOL = ROOT / "experiments" / EXPERIMENT / "README.md"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
CANDIDATES = 50          # S1 ranks 11..60
PICKS = 5
SYMBOL_CAP = 10          # per-candidate skeleton cap; 12 overflowed the budget on 6 tasks
GATE_IIDS = 6
GATE_MIN_VALID = 4
INPUT_CAP = 22000
ARMS = ("paths", "evidence")
PROTOCOL_KEYS = ("pick",)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def persist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_prompt(iid, issue, candidates, arm):
    """Identical instruction and task across arms; only the per-candidate payload differs."""
    instruction = (
        "You are looking at a fixed list of 50 candidate files from a Python repository. "
        "These candidates are what a retrieval stage proposed next; the issue is unresolved.\n"
        "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
        "Use the exact path strings from the candidate list.\n"
        "Candidates are given in ranking order; position is a weak prior, not evidence.\n"
        "Reply with one JSON object only: "
        "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
    )
    if arm == "paths":
        payload = {"issue": issue, "candidates": [c["path"] for c in candidates]}
    else:
        payload = {"issue": issue,
                   "candidates": [{"path": c["path"], "symbols": c["symbols"]} for c in candidates]}
    return instruction + json.dumps(payload, ensure_ascii=False)


def prepare(out, limit=None):
    """Freeze candidates, prompts, the full S1 order and the zero-call controls."""
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES)
               if r.get("status") == "ok" and r.get("files")}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10])
                    and iid in snapshots and iid in issues and iid in singles)
    if limit:
        missed = missed[:limit]
    (out / "inputs").mkdir(parents=True, exist_ok=True)
    (out / "replies").mkdir(exist_ok=True)
    started, peak = time.monotonic(), memguard.rss_mb()
    hashes, estimates = {}, []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, iid in enumerate(missed, 1):
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            # candidates are S1 ranks 11..60; the order is frozen here and shared by both arms
            raw = ranking[len(seeds):len(seeds) + CANDIDATES]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                candidates = [p for p in raw if p in allowed]
                payload = []
                for p in candidates:
                    blocks, _ = prep.file_payload(repo, p, limit=SYMBOL_CAP)
                    payload.append({"path": p, "symbols": blocks})
                # absolute S1 rank: index in the full order is already 0-based, so +1 only
                rank = {p: i + 1 for i, p in enumerate(ranking) if p in set(candidates)}
            finally:
                del repo
                gc.collect()
            record = {
                "iid": iid, "snapshot_id": snapshots[iid],
                "issue": issues[iid]["problem_statement"],
                "gold_targets": target,
                "candidates": payload,
                "candidate_count": len(payload),
                "target_rank_s1": {t: rank.get(t) for t in target},
                "full_order": ranking,
                "prompts": {arm: build_prompt(iid, issues[iid]["problem_statement"], payload, arm)
                            for arm in ARMS},
            }
            for arm in ARMS:
                record[f"estimate_{arm}"] = base.estimate(record["prompts"][arm])
            estimates.append({"iid": iid, "paths": record["estimate_paths"],
                              "evidence": record["estimate_evidence"],
                              "candidates": len(payload)})
            path = out / "inputs" / (iid + ".json")
            persist(path, record)
            hashes[iid] = digest(path)
            del stats, four, ranking
            gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 7 == 0 or number == len(missed):
                print(f"{number}/{len(missed)} {iid} candidates={len(payload)} "
                      f"paths={record['estimate_paths']} evidence={record['estimate_evidence']} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    # zero-call controls, computed from the frozen candidate sets themselves
    controls = {}
    for k in (5, 10, 20, 50):
        controls[f"s1_continuation_at_{k}"] = sum(
            1 for iid in missed
            if (set(frozen[iid]["gold_files"]) - set(frozen[iid]["files"][:10]))
            and (set(frozen[iid]["gold_files"]) - set(frozen[iid]["files"][:10]))
            <= set(frozen[iid]["files"][:10 + k]))
    member = {}
    over_cap = []
    for iid in missed:
        record = d.load(out / "inputs" / (iid + ".json"))
        paths = {c["path"] for c in record["candidates"]}
        member[iid] = paths
        if record["estimate_evidence"] > INPUT_CAP:
            over_cap.append({"iid": iid, "evidence": record["estimate_evidence"]})
    controls["candidate_set_ceiling"] = sum(
        1 for iid in missed if set(frozen[iid]["gold_files"]) & member[iid])
    # random @5 over the actual candidate sizes, per task
    controls["random_at_5_expected"] = round(sum(
        5 * len(set(frozen[iid]["gold_files"]) & member[iid]) / max(1, len(member[iid]))
        for iid in missed), 2)
    manifest = {
        "experiment": EXPERIMENT,
        "protocol_sha256": digest(PROTOCOL),
        "tasks": len(missed),
        "candidates": CANDIDATES,
        "picks": PICKS,
        "arms": list(ARMS),
        "settings": d.SETTINGS,
        "input_hashes": hashes,
        "gate_iids": missed[:GATE_IIDS],
        "controls": controls,
        "estimates": {"paths_median": statistics.median([e["paths"] for e in estimates]),
                      "evidence_median": statistics.median([e["evidence"] for e in estimates]),
                      "paths_total": sum(e["paths"] for e in estimates),
                      "evidence_total": sum(e["evidence"] for e in estimates)},
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1),
        "api_requests": 0,
    }
    if over_cap:
        manifest["budget_violations"] = over_cap
        print(f"!! {len(over_cap)} tasks exceed the {INPUT_CAP}-token input cap", flush=True)
    persist(out / "manifest.json", manifest)
    print(json.dumps({k: v for k, v in manifest.items() if k != "input_hashes"},
                     ensure_ascii=False, indent=2))


def validate_pick(parsed, allowed):
    """Paths must come from the candidate list; anything else is invalid, not silently dropped."""
    picks, audit = [], {"structure_error": False, "invalid": [], "missing_key": False}
    if not isinstance(parsed, dict):
        audit["structure_error"] = True
        return picks, audit
    raw = None
    for key in PROTOCOL_KEYS:
        if key in parsed:
            raw = parsed[key]
            break
    if raw is None:
        audit["structure_error"] = True
        return picks, audit
    if not isinstance(raw, list):
        audit["structure_error"] = True
        return picks, audit
    seen = set()
    for item in raw[:PICKS]:
        path = item.get("path") if isinstance(item, dict) else item
        if not isinstance(path, str) or not path.strip():
            audit["invalid"].append(str(item)[:80])
            continue
        path = path.strip()
        if path not in allowed:
            audit["invalid"].append(path)
            continue
        if path in seen:
            continue
        seen.add(path)
        picks.append(path)
    return picks, audit


def run_task(client, out, iid, arm, allowed):
    record = d.load(out / "inputs" / (iid + ".json"))
    checkpoint = out / "replies" / f"{iid}.{arm}.json"
    if checkpoint.exists():
        return d.load(checkpoint)
    parsed, reply, error = d.resolve(client, out, iid, f"{arm}", record["prompts"][arm], [])
    picks, audit = validate_pick(parsed, allowed)
    value = {"picks": picks, "audit": audit, "reply": reply, "error": error}
    persist(checkpoint, value)
    return value


def score(iid, value, record):
    target = set(record["gold_targets"])
    picks = value["picks"]
    rank = record["target_rank_s1"]
    hit = [p for p in picks if p in target]
    return {"iid": iid, "picks": picks, "hit": hit, "audit": value["audit"],
            "hit_rank_s1": {p: rank.get(p) for p in hit}, "error": value["error"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "gate", "run", "verify"))
    parser.add_argument("--run-id", default="20261120-evidence42")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    memguard.watch(2400)
    out = BASE / args.run_id
    if args.mode == "prepare":
        prepare(out, args.limit)
        return
    manifest = d.load(out / "manifest.json")
    assert digest(PROTOCOL) == manifest["protocol_sha256"], "protocol changed after freeze"
    assert all(digest(out / "inputs" / (iid + ".json")) == h
               for iid, h in manifest["input_hashes"].items()), "inputs changed after freeze"
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    targets = manifest["gate_iids"] if args.mode == "gate" else \
        [d.load(out / "inputs" / p.name).get("iid") for p in sorted((out / "inputs").iterdir())]
    if args.mode == "gate":
        client = base.Client(out)
        try:
            results = {arm: [] for arm in ARMS}
            with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
                for iid in targets:
                    record = d.load(out / "inputs" / (iid + ".json"))
                    allowed = {c["path"] for c in record["candidates"]}
                    for arm in ARMS:
                        results[arm].append(run_task(client, out, iid, arm, allowed))
            gate = {"status": "PASS", "tasks": len(targets)}
            for arm in ARMS:
                rows = results[arm]
                valid = [r for r in rows if r["picks"]]
                gate[arm] = {"errors": sum(1 for r in rows if r["error"]),
                             "structure_errors": sum(1 for r in rows if r["audit"]["structure_error"]),
                             "nonempty_valid": len(valid),
                             "invalid_paths": sum(len(r["audit"]["invalid"]) for r in rows)}
                if gate[arm]["errors"] or gate[arm]["structure_errors"] or len(valid) < GATE_MIN_VALID:
                    gate["status"] = "FAIL"
            gate["actual"] = expenses(base.rows(out / "requests.jsonl"))
            persist(out / "gate.json", gate)
            print(json.dumps(gate, ensure_ascii=False, indent=2))
        finally:
            client.close()
        return
    if args.mode == "run":
        gate_path = out / "gate.json"
        assert gate_path.exists(), "gate.json missing: run the gate before the main comparison"
        gate = d.load(gate_path)
        assert gate.get("status") == "PASS", f"gate did not pass: {gate.get('status')}"
        assert all(digest(out / "inputs" / (iid + ".json")) == h
                   for iid, h in manifest["input_hashes"].items()), "inputs changed after freeze"
        print(json.dumps({"gate_status": gate["status"], "gate_tasks": gate["tasks"]},
                         ensure_ascii=False), flush=True)
        client = base.Client(out)
        try:
            started, peak = time.monotonic(), memguard.rss_mb()
            for arm in ARMS:
                for number, iid in enumerate(targets, 1):
                    record = d.load(out / "inputs" / (iid + ".json"))
                    allowed = {c["path"] for c in record["candidates"]}
                    run_task(client, out, iid, arm, allowed)
                    if number == 1 or number % 7 == 0 or number == len(targets):
                        print(f"{arm} {number}/{len(targets)} {iid} rss={memguard.rss_mb():.0f}MiB",
                              flush=True)
            persist(out / "completion.json", {"elapsed_s": round(time.monotonic() - started, 1),
                                              "peak_rss_mb": round(peak, 1),
                                              "actual": expenses(base.rows(out / "requests.jsonl"))})
        finally:
            client.close()
        return
    # verify
    rows, summary = [], {"experiment": EXPERIMENT, "tasks": len(targets), "arms": {}}
    for iid in targets:
        record = d.load(out / "inputs" / (iid + ".json"))
        allowed = {c["path"] for c in record["candidates"]}
        entry = {"iid": iid, "gold_targets": record["gold_targets"],
                 "target_rank_s1": record["target_rank_s1"], "arms": {}}
        for arm in ARMS:
            path = out / "replies" / f"{iid}.{arm}.json"
            value = d.load(path) if path.exists() else {"picks": [], "audit": {"invalid": []},
                                                        "reply": "", "error": "missing"}
            entry["arms"][arm] = score(iid, value, record)
        rows.append(entry)
    for arm in ARMS:
        hits = sum(1 for r in rows if r["arms"][arm]["hit"])
        picks = [r["arms"][arm] for r in rows]
        summary["arms"][arm] = {
            "hit_tasks": hits,
            "invalid_paths": sum(len(p["audit"]["invalid"]) for p in picks),
            "empty_replies": sum(1 for p in picks if not p["picks"]),
            "errors": sum(1 for p in picks if p["error"]),
        }
    a = [1 if r["arms"]["evidence"]["hit"] else 0 for r in rows]
    b = [1 if r["arms"]["paths"]["hit"] else 0 for r in rows]
    wins = sum(1 for x, y in zip(a, b) if x > y)
    losses = sum(1 for x, y in zip(a, b) if x < y)
    summary["paired_evidence_vs_paths"] = {"evidence": sum(a), "paths": sum(b),
                                           "wins": wins, "losses": losses,
                                           "ties": len(rows) - wins - losses}
    summary["controls"] = manifest["controls"]
    summary["actual"] = expenses(base.rows(out / "requests.jsonl"))
    summary["note"] = "n=42, no held-out split; development reading only"
    persist(out / "summary.json", summary)
    with (out / "rows.jsonl").open("w", encoding="utf-8") as stream:
        for r in rows:
            stream.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()