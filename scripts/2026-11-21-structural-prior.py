"""089: does showing the model a structural rank it can weigh improve one-hop selection?

081 gave the model a PageRank-ordered list but told it "position is a weak prior, not
evidence", and truncated each candidate's edge list at four. Both defects made the ordering
unusable, so the 10/42 reading measured the model against a signal it was told to ignore.

086/087 then found a better order with no model at all: distinct callee-name count scores
8/42 against PageRank's 3/42, and the gain is not a size artefact - normalising by file size
collapses it to 2 and 1.

Crucially the two hit sets barely overlap: model 10, callee_count 8, intersection 3, union 15.
They use different information (structural aggregation vs file-name semantics), so this arm
gives the model the structural number and lets it weigh both, instead of forbidding one.

Protocol: experiments/089-structural-prior/README.md

Two arms, identical candidate set and order, differing only in whether the structural count
is visible:

  P  paths        path strings only, no rank claim either way
  R  ranked       path + "called by N distinct functions", order stated as structural

Modes: estimate | prepare | gate | run | verify
  estimate makes no API call; token cost and the cap check are reported before any spend.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.util
import json
import os
import sqlite3
import statistics
import sys
import time
import warnings
from collections import defaultdict
from pathlib import Path

import openai

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov089", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

d_spec = importlib.util.spec_from_file_location("dual089", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m
budget_spec = importlib.util.spec_from_file_location("budget089", ROOT / "scripts/2026-11-19-directed-budget.py")
budget = importlib.util.module_from_spec(budget_spec)
budget_spec.loader.exec_module(budget)
expenses = budget.expenses

spec_b = importlib.util.spec_from_file_location("bind089", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

EXPERIMENT = "089-structural-prior"
BASE = ROOT / "runs" / EXPERIMENT
PROTOCOL = ROOT / "experiments" / EXPERIMENT / "README.md"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
PICKS = 5
GATE_IIDS = 6
GATE_MIN_VALID = 4
INPUT_CAP = 22000
ARMS = ("paths", "ranked")
PROTOCOL_KEYS = ("pick",)
PROBE_WAIT_S = 60
MAX_WAIT_S = 3600


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def persist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def onehop(repo, seeds, modules):
    """One-hop candidate set with the structural count that scored best in 086.

    Distinct callee NAMES, not call sites: a file called forty times under one name is one
    habit, while a file called under twelve different names is the place where twelve
    behaviours live. That distinction is what separated callee_count from caller_count.
    """
    seed_set = set(seeds)
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    tables = {}
    for p in seeds:
        try:
            tables[p] = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            tables[p] = {}
    names = defaultdict(set)
    for p in seeds:
        table = tables[p]
        for sid in repo.by_file.get(p, []):
            for callee in repo.raw_calls.get(sid, ()):
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                        continue
                    names[q].add(callee.rsplit(".", 1)[-1])
    ordered = sorted(names, key=lambda q: (-len(names[q]), q))
    return [{"path": q, "prior": i + 1, "callee_names": len(names[q])}
            for i, q in enumerate(ordered)]


def build_prompt(iid, issue, candidates, arm):
    instruction = (
        "You are given a fixed list of candidate files from a Python repository. Each was "
        "produced from code that has already been read: it is a file that the already-read "
        "files call into. The issue is still unresolved.\n"
        "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
        "Use the exact path strings from the candidate list.\n"
    )
    if arm == "paths":
        payload = {"issue": issue, "candidates": [c["path"] for c in candidates]}
    else:
        instruction += (
            "The candidates are ordered by structural evidence: the number of distinct "
            "function names that call into that file from the already-read code. A file "
            "called into under many different names hosts many behaviours, so it is a "
            "candidate for where a bug lives; a file reached through a single narrow call "
            "is less likely to be the implementation you want. This is evidence, not a rule "
            "- weigh it against what the issue describes.\n"
        )
        payload = {"issue": issue,
                   "candidates": [{"path": c["path"],
                                   "called_by_distinct_functions": c["callee_names"]}
                                  for c in candidates]}
    instruction += ("Reply with one JSON object only: "
                    "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n")
    return instruction + json.dumps(payload, ensure_ascii=False)


def prepare(out, limit=None):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if limit:
        missed = missed[:limit]
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    rows, hashes = [], {}
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            seed_set = set(seeds)
            targets = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                candidates = onehop(repo, seeds, binding.module_index(repo.source))
                prompts = {arm: build_prompt(iid, issues[iid]["problem_statement"], candidates, arm)
                           for arm in ARMS}
                record = {
                    "iid": iid, "issue": issues[iid]["problem_statement"], "seeds": seeds,
                    "gold_targets": targets, "candidates": candidates,
                    "candidate_count": len(candidates),
                    "target_in_candidates": bool(targets and targets[0] in
                                                 {c["path"] for c in candidates}),
                    "target_prior": next((c["prior"] for c in candidates
                                          if targets and c["path"] == targets[0]), None),
                    "prompts": prompts,
                    "prompt_tokens_est": {arm: base.estimate(t) for arm, t in prompts.items()},
                }
                path = out / "inputs" / (iid + ".json")
                persist(path, record)
                hashes[iid] = digest(path)
                rows.append({k: record[k] for k in
                             ("iid", "candidate_count", "target_in_candidates", "target_prior")})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} cand={len(candidates)} "
                      f"tokens={record['prompt_tokens_est']} rss={memguard.rss_mb():.0f}MiB", flush=True)
    manifest = {"experiment": EXPERIMENT, "protocol_sha256": digest(PROTOCOL),
                "tasks": len(rows), "input_hashes": hashes,
                "gate_iids": [r["iid"] for r in rows[:GATE_IIDS]]}
    persist(out / "manifest.json", manifest)
    counts = [r["candidate_count"] for r in rows]
    tokens = {arm: [json.loads((out / "inputs" / (r["iid"] + ".json"))
                               .read_text(encoding="utf-8"))["prompt_tokens_est"][arm] for r in rows]
              for arm in ARMS}
    summary = {
        "tasks": len(rows),
        "candidate_count": {"median": statistics.median(counts), "min": min(counts),
                            "max": max(counts), "total": sum(counts)},
        "target_in_candidates": sum(1 for r in rows if r["target_in_candidates"]),
        "prompt_tokens": {arm: {"median": statistics.median(v), "max": max(v),
                                "total": sum(v), "over_cap": sum(1 for x in v if x > INPUT_CAP)}
                          for arm, v in tokens.items()},
    }
    persist(out / "prepare.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def validate_pick(parsed, allowed):
    picks, audit = [], {"structure_error": False, "invalid": [], "missing_key": False}
    if not isinstance(parsed, dict):
        audit["structure_error"] = True
        return picks, audit
    raw = next((parsed[k] for k in PROTOCOL_KEYS if k in parsed), None)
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
        if path not in allowed or path in seen:
            audit["invalid"].append(path)
            continue
        seen.add(path)
        picks.append(path)
    return picks, audit


def endpoint_ready():
    """Probe the account's consumption budget before spending a real slot.

    The transport makes a (task, stage) pair single-shot: the first 429 makes it
    permanently terminal, so pacing alone cannot help and a readiness check must come first.
    A 2-token probe is refused exactly like a full request once the budget is gone.
    """
    env = base.load_env()
    probe = openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"],
                          max_retries=0, timeout=60)
    try:
        probe.chat.completions.create(model=env.get("LLM_MODEL", "Qwen/Qwen3-8B"),
                                      messages=[{"role": "user", "content": "ok"}],
                                      max_tokens=2, temperature=0.1)
        return True
    except Exception:
        return False
    finally:
        probe.close()


def run_task(client, out, iid, arm, allowed):
    record = d.load(out / "inputs" / (iid + ".json"))
    checkpoint = out / "replies" / f"{iid}.{arm}.json"
    if checkpoint.exists():
        return d.load(checkpoint)
    waited = 0
    while not endpoint_ready():
        if waited >= MAX_WAIT_S:
            raise RuntimeError(f"endpoint still throttled after {waited}s")
        time.sleep(PROBE_WAIT_S)
        waited += PROBE_WAIT_S
        print(f"  throttled, waited {waited}s", flush=True)
    parsed, reply, error = d.resolve(client, out, iid, arm, record["prompts"][arm], [])
    picks, audit = validate_pick(parsed, allowed)
    value = {"picks": picks, "audit": audit, "reply": reply, "error": error}
    persist(checkpoint, value)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("estimate", "prepare", "gate", "run", "verify"))
    parser.add_argument("--run-id", default="20261121-prior42")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    memguard.watch(2400)
    out = BASE / args.run_id
    if args.mode in ("prepare", "estimate"):
        prepare(out, args.limit)
        if args.mode == "estimate":
            print("\n=== estimate only, no API call made ===")
        return
    manifest = d.load(out / "manifest.json")
    assert digest(PROTOCOL) == manifest["protocol_sha256"], "protocol changed after freeze"
    assert all(digest(out / "inputs" / (iid + ".json")) == h
               for iid, h in manifest["input_hashes"].items()), "inputs changed after freeze"
    targets = manifest["gate_iids"] if args.mode == "gate" else \
        [d.load(out / "inputs" / p.name).get("iid") for p in sorted((out / "inputs").iterdir())]
    if args.mode == "gate":
        client = base.Client(out)
        try:
            results = {arm: [] for arm in ARMS}
            for iid in targets:
                record = d.load(out / "inputs" / (iid + ".json"))
                allowed = {c["path"] for c in record["candidates"]}
                for arm in ARMS:
                    results[arm].append(run_task(client, out, iid, arm, allowed))
                    time.sleep(3)
            gate = {"status": "PASS", "tasks": len(targets)}
            for arm in ARMS:
                rows = results[arm]
                valid = [r for r in rows if r["picks"]]
                throttled = sum(1 for r in rows if "rate_limited" in (r["error"] or ""))
                defects = sum(1 for r in rows if r["error"] and "rate_limited" not in r["error"])
                structures = sum(1 for r in rows if r["audit"]["structure_error"]
                                 and "rate_limited" not in (r["error"] or ""))
                gate[arm] = {"rate_limited": throttled, "defects": defects,
                             "structure_errors": structures, "nonempty_valid": len(valid),
                             "invalid_paths": sum(len(r["audit"]["invalid"]) for r in rows)}
                if defects or structures or len(valid) < GATE_MIN_VALID:
                    gate["status"] = "FAIL"
            gate["actual"] = expenses(base.rows(out / "requests.jsonl"))
            persist(out / "gate.json", gate)
            print(json.dumps(gate, ensure_ascii=False, indent=2))
        finally:
            client.close()
        return
    if args.mode == "run":
        gate = d.load(out / "gate.json")
        assert gate.get("status") == "PASS", f"gate did not pass: {gate.get('status')}"
        print(json.dumps({"gate_status": gate["status"]}), flush=True)
        client = base.Client(out)
        try:
            started, peak = time.monotonic(), memguard.rss_mb()
            for arm in ARMS:
                for number, iid in enumerate(targets, 1):
                    record = d.load(out / "inputs" / (iid + ".json"))
                    allowed = {c["path"] for c in record["candidates"]}
                    run_task(client, out, iid, arm, allowed)
                    if number == 1 or number % 7 == 0 or number == len(targets):
                        print(f"{arm} {number}/{len(targets)} {iid} "
                              f"rss={memguard.rss_mb():.0f}MiB", flush=True)
            persist(out / "completion.json", {"elapsed_s": round(time.monotonic() - started, 1),
                                              "peak_rss_mb": round(peak, 1),
                                              "actual": expenses(base.rows(out / "requests.jsonl"))})
        finally:
            client.close()
        return
    rows, summary = [], {"experiment": EXPERIMENT, "tasks": len(targets), "arms": {}}
    for iid in targets:
        record = d.load(out / "inputs" / (iid + ".json"))
        entry = {"iid": iid, "gold_targets": record["gold_targets"],
                 "candidate_count": record["candidate_count"],
                 "target_in_candidates": record["target_in_candidates"],
                 "target_prior": record.get("target_prior"), "arms": {}}
        for arm in ARMS:
            path = out / "replies" / f"{iid}.{arm}.json"
            value = d.load(path) if path.exists() else {"picks": [], "audit": {"invalid": []},
                                                       "reply": "", "error": "missing"}
            target = set(record["gold_targets"])
            picks = value["picks"]
            prior = {c["path"]: c["prior"] for c in record["candidates"]}
            entry["arms"][arm] = {
                "picks": picks, "hit": [p for p in picks if p in target],
                "audit": value["audit"], "error": value["error"],
                "picked_priors": [prior.get(p) for p in picks],
            }
        rows.append(entry)
    for arm in ARMS:
        summary["arms"][arm] = {
            "hit_tasks": sum(1 for r in rows if r["arms"][arm]["hit"]),
            "empty_replies": sum(1 for r in rows if not r["arms"][arm]["picks"]),
            "invalid_paths": sum(len(r["arms"][arm]["audit"]["invalid"]) for r in rows),
            "median_picked_prior": statistics.median(
                [p for r in rows for p in r["arms"][arm]["picked_priors"] if p]) if rows else None,
            "top1_is_rank1": sum(1 for r in rows if r["arms"][arm]["picked_priors"]
                                 and r["arms"][arm]["picked_priors"][0] == 1),
        }
    both = [r for r in rows if r["arms"]["paths"]["picks"] and r["arms"]["ranked"]["picks"]]
    wins = sum(1 for r in both if r["arms"]["ranked"]["hit"] and not r["arms"]["paths"]["hit"])
    losses = sum(1 for r in both if r["arms"]["paths"]["hit"] and not r["arms"]["ranked"]["hit"])
    summary["paired"] = {"tasks_both_valid": len(both),
                         "ranked_hit": sum(1 for r in both if r["arms"]["ranked"]["hit"]),
                         "paths_hit": sum(1 for r in both if r["arms"]["paths"]["hit"]),
                         "wins": wins, "losses": losses}
    reach = [r for r in rows if r["target_in_candidates"]]
    summary["ceiling"] = {"reachable": len(reach),
                          "ranked_hit_of_reachable": sum(1 for r in reach if r["arms"]["ranked"]["hit"]),
                          "paths_hit_of_reachable": sum(1 for r in reach if r["arms"]["paths"]["hit"])}
    # zero-call control: take the presented order's top five, no model at all
    top5_hits = 0
    for r in rows:
        record = d.load(out / "inputs" / (r["iid"] + ".json"))
        top5 = {c["path"] for c in record["candidates"][:PICKS]}
        if top5 & set(record["gold_targets"]):
            top5_hits += 1
    summary["zero_call_top5"] = top5_hits
    summary["actual"] = expenses(base.rows(out / "requests.jsonl"))
    summary["note"] = "n=42, no held-out split; development reading only"
    persist(out / "summary.json", summary)
    with (out / "rows.jsonl").open("w", encoding="utf-8") as stream:
        for r in rows:
            stream.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
