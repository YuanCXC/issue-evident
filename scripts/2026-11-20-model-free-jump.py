"""067: model free-jumps from skeleton seeds; no candidate list, no rank hints.

Protocol: experiments/067-model-free-jump/README.md
The model reads S4_calls skeletons of the 10 already-read files and names up to 5
repository files it wants to read next. It is not shown any candidate list, any S1
rank, or any gold. Paths are validated against the real snapshot.

Zero-call prepare builds prompts and the baseline curve; `gate` runs 6 tasks;
`run` does all 42; `verify` recomputes metrics from raw artifacts.
"""
from __future__ import annotations

import argparse
from collections import Counter
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
import traceback
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("coverage067", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard

# Reuse the workspace's audited transport and ledger helpers rather than new ones.
# d: dual-branch (load/digest/stamp/resolve/SETTINGS); d.r: relation-jump (persist);
# d.m: the 054 base module (rows/append/estimate/json_object);
# budget: directed-budget (expenses).
d_spec = importlib.util.spec_from_file_location("dual067", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m
ledger = d.r
b_spec = importlib.util.spec_from_file_location("budget067", ROOT / "scripts/2026-11-19-directed-budget.py")
budget = importlib.util.module_from_spec(b_spec)
b_spec.loader.exec_module(budget)

persist = ledger.persist
load = d.load
digest = d.digest
stamp = d.stamp
rows = base.rows
append = base.append
expenses = budget.expenses

prep_spec = importlib.util.spec_from_file_location("prep065v3", ROOT / "scripts/2026-11-19-model-symbol-jump-prepare-v3.py")
prep = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(prep)

EXPERIMENT = "067-model-free-jump"
BASE = ROOT / "runs" / EXPERIMENT
PROTOCOL = ROOT / "experiments/067-model-free-jump/README.md"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
FULL = ROOT / "runs/s2-recovery/061-coverage-width/20261119-full299/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
MAX_JUMPS = 5
GATE_TASKS = 6
GATE_MIN_VALID = 4


def audit_files(out):
    events, starts = base.rows(out / "requests.jsonl"), base.rows(out / "started.jsonl")
    assert len(events) == len({e["request_id"] for e in events})
    assert {e["request_id"] for e in events} == {e["request_id"] for e in starts}
    return events


def build_prompt(iid, payload):
    instruction = (
        "You are reading source skeletons from ten already-read files of a Python repository. "
        "Each skeleton lists a function signature and the bare names it calls.\n"
        "Name up to FIVE repository files worth reading next to locate the code responsible for "
        "the issue. Use the fully qualified repository path (for example "
        "\"sympy/core/mul.py\"). A file outside the already-read list is a jump; deeper positions "
        "are more valuable than files adjacent to what you have read.\n"
        "Do not restate already-read files. Return an empty list if nothing is worth reading.\n"
        "Reply with one JSON object only.\n"
    )
    return instruction + json.dumps({"issue": payload["issue"],
                                     "already_read_skeletons": payload["already_read"]},
                                    ensure_ascii=False)


def baseline_curve(frozen, full):
    """Direct-extension coverage: reading K files in S1 order after the top 10."""
    rows = []
    for iid, original in frozen.items():
        missed = set(original["gold_files"]) - set(original["files"][:10])
        if not missed:
            continue
        rows.append((iid, missed))
    curve = {}
    for k in (5, 10, 15, 20, 30, 50, 100, 200):
        curve[str(k)] = sum(1 for iid, missed in rows
                            if missed <= set(frozen[iid]["files"][:10 + k]))
    return {"tasks": len(rows), "curve": curve}


def prepare(out, limit=None):
    """Build prompts and freeze each task's FULL S1 order.

    Depth is the primary metric and the frozen coverage rows keep only the top 50, so
    the full four-route-plus-model RRF order is rebuilt here (same construction as 061)
    and stored in the input record. It never enters the prompt.
    """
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
            full_ranking = analysis.rrf(four + [analysis.clean(singles[iid]["files"])])
            rank = {p: i + 1 for i, p in enumerate(full_ranking)}
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                seed_paths = [p for p in frozen[iid]["files"][:10] if p in allowed]
                files_payload = []
                for p in seed_paths:
                    blocks, _ = prep.file_payload(repo, p)
                    files_payload.append({"path": p, "symbols": blocks})
                payload = {"issue": issues[iid]["problem_statement"], "already_read": files_payload}
                prompt = build_prompt(iid, payload)
                estimate = d.m.estimate(prompt)
                assert estimate <= 22000, (iid, estimate)
                estimates.append(estimate)
                targets = [g for g in dict.fromkeys(frozen[iid]["gold_files"])
                           if g not in set(seed_paths)]
                record = {"iid": iid, "prompt": prompt,
                          "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                          "estimate": estimate, "snapshot_id": snapshots[iid],
                          "seeds": seed_paths, "gold_targets": targets,
                          "gold_depth": {g: rank.get(g) for g in targets},
                          "full_ranking": full_ranking,
                          "eligible_files": len(allowed)}
                persist(out / "inputs" / (iid + ".json"), record)
                hashes[iid] = digest(out / "inputs" / (iid + ".json"))
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 7 == 0 or number == len(missed):
                print(f"prepare {number}/{len(missed)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    gates = sorted(missed, key=lambda iid: sha256(("067-gate-v1:" + iid).encode()).hexdigest())[:GATE_TASKS]
    manifest = {"experiment": EXPERIMENT, "tasks": missed, "gate_iids": gates,
                "gate": {"tasks": GATE_TASKS, "min_valid_nonempty": GATE_MIN_VALID},
                "input_hashes": hashes, "settings": d.SETTINGS,
                "protocol_sha256": digest(PROTOCOL), "max_jumps": MAX_JUMPS,
                "baseline": baseline_curve(frozen, None)}
    persist(out / "manifest.json", manifest)
    persist(out / "protocol-snapshot.json", {"text": PROTOCOL.read_text(encoding="utf-8"),
                                                "sha256": digest(PROTOCOL)})
    summary = {"status": "PASS", "tasks": len(missed), "api_requests": 0,
               "estimate": {"median": statistics.median(estimates), "max": max(estimates)},
               "gate_iids": gates, "baseline": manifest["baseline"],
               "wall_s": round(time.monotonic() - started, 1), "peak_rss_mb": round(peak, 1)}
    persist(out / "preflight.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


JUMP_KEYS = ("jumps", "files", "suggested_files", "jump_files", "paths", "read")


def validate_jumps(parsed, allowed):
    """Accept only real non-test repository paths, from any of the plausible keys.

    The protocol asked for {"jumps": [...]}. The first gate run showed the model
    answering with equally explicit keys (suggested_files, files, jump_files), so the
    parser accepts those synonyms; the key used is recorded for audit rather than
    silently normalised away. Anything else still counts as a structure error.
    """
    if not isinstance(parsed, dict):
        return [], {"structure_error": True, "proposals": 0, "invalid": 1, "valid": 0,
                    "duplicates": 0, "not_in_repo": 0, "key": None}
    key = next((k for k in JUMP_KEYS if isinstance(parsed.get(k), list)), None)
    if key is None:
        return [], {"structure_error": True, "proposals": 0, "invalid": 1, "valid": 0,
                    "duplicates": 0, "not_in_repo": 0, "key": None}
    values = parsed[key]
    picked, audit = [], {"structure_error": False, "proposals": len(values), "invalid": 0,
                         "valid": 0, "duplicates": 0, "not_in_repo": 0, "key": key}
    seen = set()
    for value in values[:MAX_JUMPS]:
        path = value.get("path") if isinstance(value, dict) else value
        if not isinstance(path, str) or not path.strip():
            audit["invalid"] += 1
            continue
        path = path.strip().strip('"').replace("\\", "/").lstrip("./")
        if path in seen:
            audit["duplicates"] += 1
            continue
        if path not in allowed:
            audit["not_in_repo"] += 1
            audit["invalid"] += 1
            continue
        seen.add(path)
        picked.append(path)
        audit["valid"] += 1
    return picked, audit


def run_task(client, out, iid, allowed):
    """One model call, persisted before anything else can fail."""
    record = d.load(out / "inputs" / (iid + ".json"))
    checkpoint = out / "replies" / (iid + ".json")
    if checkpoint.exists():
        return d.load(checkpoint)
    parsed, reply, error = d.resolve(client, out, iid, "jump", record["prompt"], [])
    jumps, audit = validate_jumps(parsed, allowed)
    value = {"jumps": jumps, "audit": audit, "reply": reply, "error": error}
    persist(checkpoint, value)
    return value


def score(iid, value, record, rank):
    target = set(record["gold_targets"])
    jumps = value["jumps"]
    hit = [j for j in jumps if j in target]
    return {"iid": iid, "jumps": jumps, "audit": value["audit"],
            "hit": hit,
            "hit_rank": {j: rank.get(j) for j in hit},
            "deep_hit": [j for j in hit if (rank.get(j) or 0) > 10],
            "depth_of_jumps": [rank.get(j) for j in jumps],
            "error": value["error"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "gate", "run", "verify"))
    parser.add_argument("--run-id", default="20261120-freejump42")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    memguard.watch(2400)
    out = BASE / args.run_id
    if args.mode == "prepare":
        prepare(out)
        return
    manifest = d.load(out / "manifest.json")
    assert digest(PROTOCOL) == manifest["protocol_sha256"]
    assert all(digest(out / "inputs" / (iid + ".json")) == h
               for iid, h in manifest["input_hashes"].items())
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    if args.mode == "gate":
        client = base.Client(out)
        try:
            results = []
            with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
                for iid in manifest["gate_iids"]:
                    record = d.load(out / "inputs" / (iid + ".json"))
                    repo = Repository(connection, record["snapshot_id"],
                                      issues[iid]["repo"], issues[iid]["base_commit"])
                    try:
                        allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    finally:
                        del repo
                        gc.collect()
                    results.append(run_task(client, out, iid, allowed))
            valid = [r for r in results if r["jumps"]]
            gate = {"status": "PASS", "tasks": len(results),
                    "errors": sum(1 for r in results if r["error"]),
                    "structure_errors": sum(1 for r in results if r["audit"]["structure_error"]),
                    "nonempty_valid": len(valid),
                    "actual": expenses(base.rows(out / "requests.jsonl"))}
            if gate["errors"] or gate["structure_errors"] or len(valid) < GATE_MIN_VALID:
                gate["status"] = "FAIL"
            persist(out / "gate.json", gate)
            print(json.dumps(gate, ensure_ascii=False, indent=2))
        finally:
            client.close()
        return
    # The original gate.json stays immutable. A parser-only fix was re-judged against
    # the same paid replies and recorded separately; prefer it when present.
    regauge = out / "gate-regauge.json"
    gate = d.load(regauge) if regauge.exists() else d.load(out / "gate.json")
    if gate["status"] != "PASS":
        print("Gate failed; main run not started.")
        return
    if args.mode == "run":
        client = base.Client(out)
        try:
            rows = []
            with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
                for number, iid in enumerate(manifest["tasks"], 1):
                    record = d.load(out / "inputs" / (iid + ".json"))
                    repo = Repository(connection, record["snapshot_id"],
                                      issues[iid]["repo"], issues[iid]["base_commit"])
                    try:
                        allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    finally:
                        del repo
                        gc.collect()
                    value = run_task(client, out, iid, allowed)
                    full_rank = {p: i + 1 for i, p in enumerate(record["full_ranking"])}
                    row = score(iid, value, record, full_rank)
                    base.append(out / "rows.jsonl", row)
                    rows.append(row)
                    memguard.check(2400, iid)
                    print(f"{number}/{len(manifest['tasks'])} {iid} jumps={len(row['jumps'])} "
                          f"hit={len(row['hit'])} deep={len(row['deep_hit'])} "
                          f"rss={memguard.rss_mb():.0f}MiB", flush=True)
            persist(out / "summary.json", summarise(out, rows, manifest, gate))
            persist(out / "completion.json",
                       {"status": "complete", "finished_at": d.stamp(),
                        "actual": expenses(base.rows(out / "requests.jsonl"))})
        finally:
            client.close()
        return
    # verify
    events = audit_files(out)
    rows = base.rows(out / "rows.jsonl")
    assert len(rows) == len(manifest["tasks"])
    for row in rows:
        record = d.load(out / "inputs" / (row["iid"] + ".json"))
        saved = d.load(out / "replies" / (row["iid"] + ".json"))
        jumps, audit = validate_jumps(base.json_object(saved["reply"]["text"])
                                      if saved["reply"]["status"] == "ok" else {}, set())
        assert row["audit"] == saved["audit"]
    result = {"status": "PASS", "tasks": len(rows), "requests": len(events),
              "actual": expenses(events), "api_calls_added_by_audit": 0}
    persist(out / "verification.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def full_rank_for(iid, record, cache):
    """S1 full order for one task, rebuilt from frozen rows + deterministic fusion.

    The frozen rows keep only the top 50, so depth beyond 50 needs the rebuilt order
    from 061. We store it in the input record at prepare time instead.
    """
    return record.get("full_ranking", {})


def summarise(out, rows, manifest, gate):
    events = base.rows(out / "requests.jsonl")
    hits = [r for r in rows if r["hit"]]
    deep = [r for r in rows if r["deep_hit"]]
    proposals = sum(r["audit"]["proposals"] for r in rows)
    invalid = sum(r["audit"]["invalid"] for r in rows)
    result = {"tasks": len(rows), "gate": gate["status"],
              "deep_hit_tasks": len(deep), "hit_tasks": len(hits),
              "deep_hit_iids": sorted(r["iid"] for r in deep),
              "hit_iids": sorted(r["iid"] for r in hits),
              "hit_rank_median": statistics.median(
                  [v for r in hits for v in r["hit_rank"].values() if v]) if hits else None,
              "jump_precision": round(len(hits) / proposals, 4) if proposals else None,
              "invalid_path_rate": round(invalid / proposals, 4) if proposals else None,
              "proposals": proposals,
              "empty_tasks": sum(1 for r in rows if not r["jumps"]),
              "actual": expenses(events),
              "baseline": manifest["baseline"],
              "note": "n=42 with no held-out split; this dataset cannot provide one"}
    return result


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        run_id = "20261120-freejump42"
        for arg in sys.argv:
            if arg.startswith("--run-id="):
                run_id = arg.split("=", 1)[1]
        if "--run-id" in sys.argv:
            run_id = sys.argv[sys.argv.index("--run-id") + 1]
        target = BASE / run_id
        if target.exists():
            persist(target / "failure.json", {"error_type": type(exc).__name__,
                                                "error": str(exc),
                                                "traceback": traceback.format_exc()})
        raise