"""081: seed-neighborhood planning - choose the next five files from the call edges of the
ten already-read files, not from S1's ranking.

Protocol: experiments/081-seed-neighborhood/README.md

Why this is the first honest instance of the stage's definition:
  067 gave the model skeletons and asked it to free-name five paths -> 0/42, but 068 showed
      the target is resolvable from a skeleton in only 10/42, so that measured input, not the model.
  074 arm A did not read the seeds at all; its prompt had only `issue` and `candidates`.
  079 built the candidate set from the seed call graph (no S1 involvement) -> 19/42 covered.
  080 showed repository-wide centrality is NOT the explanation (2-3/42) but that inside the
      seed neighborhood the target ranks at median 2.5.

So recall comes from the seed neighborhood and precision comes from graph order. This run
tests whether the model adds anything on top of that order, by comparing two evidence levels.

Arms differ ONLY in per-candidate payload:
  P  issue + candidate paths + prior
  N  same, plus the call-edge evidence: which seed called this file, under what name

Modes: estimate | prepare | gate | run | verify
  estimate makes no API call; it only reports frozen-input token costs, so a budget problem
  is caught before any spend.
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

spec = importlib.util.spec_from_file_location("cov081", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

d_spec = importlib.util.spec_from_file_location("dual081", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m
budget_spec = importlib.util.spec_from_file_location("budget081", ROOT / "scripts/2026-11-19-directed-budget.py")
budget = importlib.util.module_from_spec(budget_spec)
budget_spec.loader.exec_module(budget)
expenses = budget.expenses

spec_b = importlib.util.spec_from_file_location("bind081", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

EXPERIMENT = "081-seed-neighborhood"
BASE = ROOT / "runs" / EXPERIMENT
PROTOCOL = ROOT / "experiments" / EXPERIMENT / "README.md"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
PICKS = 5
EDGE_CAP = 4
GATE_IIDS = 6
GATE_MIN_VALID = 4
INPUT_CAP = 22000
ARMS = ("paths", "edges")
PROTOCOL_KEYS = ("pick",)
DAMPING = 0.85
PR_ITER = 40
# The endpoint throttles on consumed volume over a long recovery window, not a short
# burst window: success ran 14/16 for the first five minutes then decayed to 2/6 no
# matter the spacing, and once the budget is gone even a 2-token probe is refused.
# Pacing therefore cannot help; the only safe pattern is to probe readiness and send
# only when the account answers, because a 429 burns a (task, stage) slot for good.
PROBE_WAIT_S = 60
MAX_WAIT_S = 3600


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def persist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tail(name):
    return name.rsplit(".", 1)[-1]


def pagerank(adjacency, nodes):
    n = len(nodes)
    if not n:
        return {}
    rank = dict.fromkeys(nodes, 1.0 / n)
    for _ in range(PR_ITER):
        nxt = {}
        dangling = 0.0
        for node in nodes:
            nxt[node] = (1.0 - DAMPING) / n
            if not adjacency[node]:
                dangling += rank[node]
        for node in nodes:
            if not adjacency[node]:
                continue
            share = DAMPING * rank[node] / len(adjacency[node])
            for other in adjacency[node]:
                nxt[other] += share
        if dangling:
            add = DAMPING * dangling / n
            for node in nodes:
                nxt[node] += add
        rank = nxt
    return rank


def build_candidates(repo, seeds, modules):
    """The seed call graph, resolved to files - the candidate set the stage should produce.

    Returns candidates in PageRank order with, for each, the call edges that produced it.
    `called_by` records which seed made the call and under what name, so the evidence the
    model sees is a traceable fact read out of already-read code, not a model prior.
    """
    seed_set = set(seeds)
    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
    out_edges = defaultdict(set)
    in_edges = defaultdict(set)
    called_by = defaultdict(list)
    for p in seeds:
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            table = {}
        for sid in repo.by_file.get(p, []):
            symbol = repo.symbols[sid]
            for callee in repo.raw_calls.get(sid, ()):
                last = tail(callee)
                root = callee.split(".")[0]
                if root == "self" or root not in table:
                    continue
                bound = table[root]
                full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                for q in binding.resolve_module(full, modules):
                    if q == p or q in seed_set or q not in allowed:
                        continue
                    if q.endswith("/__init__.py"):
                        continue      # re-export hub, not a behaviour owner
                    out_edges[p].add(q)
                    in_edges[q].add(p)
                    called_by[q].append({"seed": p, "name": last, "caller": symbol.name})

    pool = set(in_edges)
    adjacency = defaultdict(set)
    for a, targets in out_edges.items():
        for b in targets:
            adjacency[a].add(b)
            adjacency[b].add(a)
    nodes = sorted(pool | seed_set)
    pr = pagerank(adjacency, nodes)
    ranked = sorted(pool, key=lambda q: (-pr.get(q, 0.0), q))
    candidates = []
    for position, path in enumerate(ranked, 1):
        edges, seen = [], set()
        for item in sorted(called_by[path], key=lambda x: (x["seed"], x["name"])):
            key = (item["caller"], item["name"])
            if key in seen:
                continue
            seen.add(key)
            edges.append(f'{item["caller"]} calls {item["name"]}()')
            if len(edges) >= EDGE_CAP:
                break
        candidates.append({"path": path, "prior": position, "edges": edges})
    return candidates, {"pool": len(pool), "seeds": len(seeds)}


def build_prompt(iid, issue, candidates, arm):
    instruction = (
        "You are given a fixed list of candidate files from a Python repository. The list was "
        "produced from code that has already been read: each candidate is called into from a "
        "file the reader has already seen. The issue is still unresolved.\n"
        "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
        "Use the exact path strings from the candidate list.\n"
        "Candidates are given in a structural order; position is a weak prior, not evidence.\n"
        "Reply with one JSON object only: "
        "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
    )
    if arm == "paths":
        payload = {"issue": issue, "candidates": [c["path"] for c in candidates]}
    else:
        payload = {"issue": issue,
                   "candidates": [{"path": c["path"], "called_from_seed": c["edges"]}
                                  for c in candidates]}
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
                modules = binding.module_index(repo.source)
                candidates, meta = build_candidates(repo, seeds, modules)
                prompts = {arm: build_prompt(iid, issues[iid]["problem_statement"], candidates, arm)
                           for arm in ARMS}
                record = {
                    "iid": iid,
                    "issue": issues[iid]["problem_statement"],
                    "seeds": seeds,
                    "gold_targets": targets,
                    "candidates": candidates,
                    "candidate_count": len(candidates),
                    "target_in_candidates": bool(targets and targets[0] in
                                                 {c["path"] for c in candidates}),
                    "structure": meta,
                    "prompts": prompts,
                    "prompt_tokens_est": {arm: base.estimate(t) for arm, t in prompts.items()},
                }
                path = out / "inputs" / (iid + ".json")
                persist(path, record)
                hashes[iid] = digest(path)
                rows.append({k: record[k] for k in
                             ("iid", "candidate_count", "target_in_candidates", "prompt_tokens_est")})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} cand={len(candidates)} "
                      f"tokens={record['prompt_tokens_est']} rss={memguard.rss_mb():.0f}MiB",
                      flush=True)
    manifest = {"experiment": EXPERIMENT, "protocol_sha256": digest(PROTOCOL),
                "tasks": len(rows), "input_hashes": hashes,
                "gate_iids": [r["iid"] for r in rows[:GATE_IIDS]]}
    persist(out / "manifest.json", manifest)
    counts = [r["candidate_count"] for r in rows]
    tokens = {arm: [r["prompt_tokens_est"][arm] for r in rows] for arm in ARMS}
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


def endpoint_ready():
    """Cheap probe: has the account's consumption budget recovered?

    The endpoint throttles on recent consumption and a tiny request is refused exactly
    like a large one, so a 2-token call is a valid readiness probe and costs nothing.
    Checking first matters because the transport makes a (task, stage) pair single-shot:
    sending into a throttled account permanently burns a real slot.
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


def throttle_aware_resolve(client, out, iid, arm, prompt, gate):
    """Wait until the account can actually take a call, then send exactly one.

    Measured on this endpoint: success runs 14/16 (88%) for the first five minutes then
    decays to 2/6 (33%) no matter how long between calls, and even a 2-token probe is
    refused once the budget is gone. So the constraint is consumed volume over a long
    recovery window, not a short burst window; a fixed interval cannot fix it. Probe
    until the account answers, and only then spend a real slot.
    """
    waited = 0
    while not endpoint_ready():
        if waited >= MAX_WAIT_S:
            raise RuntimeError(f"Endpoint still throttled after {waited}s")
        time.sleep(PROBE_WAIT_S)
        waited += PROBE_WAIT_S
        print(f"  throttled, waited {waited}s", flush=True)
    return d.resolve(client, out, iid, arm, prompt, [])


def run_task(client, out, iid, arm, allowed, gate):
    record = d.load(out / "inputs" / (iid + ".json"))
    checkpoint = out / "replies" / f"{iid}.{arm}.json"
    if checkpoint.exists():
        return d.load(checkpoint)
    parsed, reply, error = throttle_aware_resolve(client, out, iid, arm,
                                                 record["prompts"][arm], gate)
    picks, audit = validate_pick(parsed, allowed)
    value = {"picks": picks, "audit": audit, "reply": reply, "error": error}
    persist(checkpoint, value)
    return value


def score(iid, value, record):
    target = set(record["gold_targets"])
    picks = value["picks"]
    hit = [p for p in picks if p in target]
    prior = {c["path"]: c["prior"] for c in record["candidates"]}
    return {"iid": iid, "picks": picks, "hit": hit, "audit": value["audit"],
            "hit_prior": {p: prior.get(p) for p in hit}, "error": value["error"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("estimate", "prepare", "gate", "run", "verify"))
    parser.add_argument("--run-id", default="20261121-neighborhood42")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    memguard.watch(2400)
    out = BASE / args.run_id
    if args.mode == "prepare":
        prepare(out, args.limit)
        return
    if args.mode == "estimate":
        # no inputs yet: build them, then report cost without calling the model
        prepare(out, args.limit)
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
            pace = [0, 0.0]
            for iid in targets:
                record = d.load(out / "inputs" / (iid + ".json"))
                allowed = {c["path"] for c in record["candidates"]}
                for arm in ARMS:
                    results[arm].append(run_task(client, out, iid, arm, allowed, pace))
            gate = {"status": "PASS", "tasks": len(targets)}
            for arm in ARMS:
                rows = results[arm]
                valid = [r for r in rows if r["picks"]]
                # A throttle tells us nothing about the arm, so it is counted apart from
                # output defects. Collapsing the two made an earlier gate FAIL purely on
                # 429s while both arms had 5/6 valid replies.
                throttled = sum(1 for r in rows if "rate_limited" in (r["error"] or ""))
                defects = sum(1 for r in rows
                              if r["error"] and "rate_limited" not in r["error"])
                # A throttled slot yields no reply at all, so it also registers as a
                # structure error. Counting it twice made the gate fail on infrastructure
                # alone; only unthrottled structure errors say anything about the arm.
                structures = sum(1 for r in rows
                                 if r["audit"]["structure_error"]
                                 and "rate_limited" not in (r["error"] or ""))
                gate[arm] = {"rate_limited": throttled, "defects": defects,
                             "structure_errors": structures,
                             "nonempty_valid": len(valid),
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
        gate_path = out / "gate.json"
        assert gate_path.exists(), "gate.json missing: run the gate before the main comparison"
        gate = d.load(gate_path)
        assert gate.get("status") == "PASS", f"gate did not pass: {gate.get('status')}"
        print(json.dumps({"gate_status": gate["status"], "gate_tasks": gate["tasks"]}),
              flush=True)
        client = base.Client(out)
        try:
            started, peak = time.monotonic(), memguard.rss_mb()
            pace = [0, 0.0]
            for arm in ARMS:
                for number, iid in enumerate(targets, 1):
                    record = d.load(out / "inputs" / (iid + ".json"))
                    allowed = {c["path"] for c in record["candidates"]}
                    run_task(client, out, iid, arm, allowed, pace)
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
                 "target_in_candidates": record["target_in_candidates"], "arms": {}}
        for arm in ARMS:
            path = out / "replies" / f"{iid}.{arm}.json"
            value = d.load(path) if path.exists() else {"picks": [], "audit": {"invalid": []},
                                                        "reply": "", "error": "missing"}
            entry["arms"][arm] = score(iid, value, record)
        rows.append(entry)
    for arm in ARMS:
        summary["arms"][arm] = {
            "hit_tasks": sum(1 for r in rows if r["arms"][arm]["hit"]),
            "invalid_paths": sum(len(r["arms"][arm]["audit"]["invalid"]) for r in rows),
            "empty_replies": sum(1 for r in rows if not r["arms"][arm]["picks"]),
            "errors": sum(1 for r in rows if r["arms"][arm]["error"]),
        }
    a = [1 if r["arms"]["edges"]["hit"] else 0 for r in rows]
    b = [1 if r["arms"]["paths"]["hit"] else 0 for r in rows]
    wins = sum(1 for x, y in zip(a, b) if x > y)
    losses = sum(1 for x, y in zip(a, b) if x < y)
    summary["paired_edges_vs_paths"] = {"edges": sum(a), "paths": sum(b),
                                        "wins": wins, "losses": losses,
                                        "ties": len(rows) - wins - losses}
    # the ceiling: only tasks whose target is in the candidate set can ever be hit
    reachable = [r for r in rows if r["target_in_candidates"]]
    summary["ceiling"] = {
        "tasks_with_target_in_candidates": len(reachable),
        "edges_hit_of_reachable": sum(1 for r in reachable if r["arms"]["edges"]["hit"]),
        "paths_hit_of_reachable": sum(1 for r in reachable if r["arms"]["paths"]["hit"]),
    }
    # zero-call control: take the PageRank order's top five, no model at all
    top5_hits = 0
    for r in rows:
        record = d.load(out / "inputs" / (r["iid"] + ".json"))
        top5 = {c["path"] for c in record["candidates"][:PICKS]}
        if top5 & set(record["gold_targets"]):
            top5_hits += 1
    summary["zero_call_control"] = {"hit_tasks": top5_hits}
    summary["actual"] = expenses(base.rows(out / "requests.jsonl"))
    summary["note"] = "n=42, no held-out split; development reading only"
    persist(out / "summary.json", summary)
    with (out / "rows.jsonl").open("w", encoding="utf-8") as stream:
        for r in rows:
            stream.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
