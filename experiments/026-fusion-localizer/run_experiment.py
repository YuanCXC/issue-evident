"""Run the four paired evidence schedules on SWE-bench Lite snapshots."""
from __future__ import annotations

import argparse
from contextlib import closing, nullcontext
import gc
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "experiments/012-curaloc/code"))

from run import (MODEL, PATHS, RSS_LIMIT, RUNS, Transport, append, issue_batch,
                 lite_ids, load_env, load_gold, memguard, openai, rows, save)
from curaloc import InvalidOutput, Repository, evidence_order, json_object, rank_results
from pool import Pool, _is_test_path

from fusion import ARMS, FUNCTIONS, POOL_SIZE, READS, make_plan_prompt, retrieve, schedule


SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
CONTEXT = 28672


def replay_inputs():
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl") if row["outcome"] == "ok"}
    plans = {row["iid"]: row for row in rows(SOURCE / "requests.jsonl")
             if row["stage"] == "plan" and row["status"] == "ok" and row["iid"] in baseline}
    return {iid: (baseline[iid]["scoped_files"], plans[iid]["text"]) for iid in plans}


def cohort(args, frozen):
    if args.iid:
        selected = args.iid
    else:
        eligible = [iid for iid in lite_ids() if args.mode == "live" or iid in frozen]
        first_by_repo = {}
        for iid in eligible:
            first_by_repo.setdefault(iid.rsplit("-", 1)[0], iid)
        selected = list(dict.fromkeys([*first_by_repo.values(), *eligible]))[:args.count]
        if len(selected) != args.count:
            raise ValueError("Requested count exceeds the eligible cohort")
    if args.mode == "replay" and set(selected) - frozen.keys():
        raise ValueError("A replay case is missing its historical CuraLoc plan")
    return selected


def keys(repo, sids):
    return [[sym.path, sym.name] for sid in sids if (sym := repo.symbols[sid]).kind in FUNCTIONS]


def execute(repo, issue, iid, frozen, transport):
    retrieval = retrieve(repo, issue)
    ranked, plain, _, _ = retrieval
    if frozen is None:
        prompt, admitted = make_plan_prompt(repo, issue, ranked, lambda text: transport.fits("plan", text))

        def validate_plan(value):
            evidence_order(repo, value, admitted)
            return value

        route = transport.request(iid, "plan", prompt, validate_plan)
        original = set()
    else:
        paths, reply = frozen
        original = set(repo.admit(paths))
        admitted = list(dict.fromkeys([*ranked, *sorted(original)]))
        admitted = [sid for sid in admitted if not _is_test_path(repo.symbols[sid].path)]
        route = json_object(reply)

    outputs, audit = schedule(repo, issue, route, admitted, retrieval, lambda text: transport.fits("rank", text))
    if audit.get("challenger") is not None:
        audit["outside_historical_admission"] = audit["challenger"] not in original if frozen else None
    records = {}
    reused_ranks = {}
    for arm, (prompt, shown) in outputs.items():
        if len(shown) != len(set(shown)) or len(shown) > READS or not set(shown) <= set(admitted):
            raise ValueError(f"Evidence budget or identity violation for {iid}/{arm}")
        fingerprint = sha256(prompt.encode()).hexdigest()
        ranking = None
        if frozen is None:
            if fingerprint not in reused_ranks:
                reused_ranks[fingerprint] = transport.request(
                    f"{iid}/{arm}", "rank", prompt, lambda value: rank_results(value, shown))
            ranking = keys(repo, reused_ranks[fingerprint])
        records[arm] = {"read_sids": shown, "visible_functions": keys(repo, shown), "functions": ranking,
                        "estimated_prompt_tokens": transport.estimate(prompt), "prompt_sha256": fingerprint}
    return {"iid": iid, "admitted_functions": keys(repo, admitted), "retrieved_functions": keys(repo, ranked),
            "plain_functions": keys(repo, plain), "arms": records, "swap": audit}


def summarize(records, mode, requests):
    gold = load_gold(records)
    labels = {iid: gold[iid].key_set() if iid in gold else set() for iid in records}
    total = sum(map(len, labels.values()))
    totals = {arm: {"visible": 0, "read_blocks": 0, "prompt_tokens_estimated": 0,
                    "final_hits_at_10": 0 if mode == "live" else None} for arm in ARMS}
    paired = {arm: {"newly_visible": 0, "lost_visible": 0} for arm in ARMS if arm != "route"}
    triggers = {"eligible": 0, "applied": 0, "applied_outside_historical_admission": 0}
    retrieval = {"plain_hits": 0, "typed_fusion_hits": 0}
    for iid, row in records.items():
        expected = labels[iid]
        retrieval["plain_hits"] += len(expected & set(map(tuple, row.get("plain_functions", []))))
        retrieval["typed_fusion_hits"] += len(expected & set(map(tuple, row.get("retrieved_functions", []))))
        audit = row["swap"]
        triggers["eligible"] += audit["eligible"]
        triggers["applied"] += audit["applied"]
        triggers["applied_outside_historical_admission"] += bool(
            audit["applied"] and audit.get("outside_historical_admission"))
        baseline = expected & set(map(tuple, row["arms"]["route"]["visible_functions"]))
        for arm, obs in row["arms"].items():
            visible = expected & set(map(tuple, obs["visible_functions"]))
            value = totals[arm]
            value["visible"] += len(visible)
            value["read_blocks"] += len(obs["read_sids"])
            value["prompt_tokens_estimated"] += obs["estimated_prompt_tokens"]
            if obs["functions"] is not None:
                value["final_hits_at_10"] += len(expected & set(map(tuple, obs["functions"][:10])))
            if arm in paired:
                paired[arm]["newly_visible"] += len(visible - baseline)
                paired[arm]["lost_visible"] += len(baseline - visible)
    for value in totals.values():
        value["visible_micro_recall"] = value["visible"] / total if total else None
        hits = value["final_hits_at_10"]
        value["final_micro_recall_at_10"] = hits / total if hits is not None and total else None
    return {"mode": mode, "issues": len(records), "gold_functions": total, "arms": totals,
            "invalid_evidence": sum(row.get("outcome") == "invalid_evidence" for row in records.values()),
            "retrieval_at_60": retrieval, "vs_route": paired, "swap": triggers, "model_requests": len(requests),
            "model_prompt_tokens": sum(event.get("prompt_tokens") or 0 for event in requests),
            "model_completion_tokens": sum(event.get("completion_tokens") or 0 for event in requests)}


def run(args):
    memguard.watch(RSS_LIMIT)
    frozen = replay_inputs() if args.mode == "replay" else {}
    selected = cohort(args, frozen)
    issues, snapshots = issue_batch(selected)
    out = PATHS.runs / HERE.name / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / "manifest.json"
    config = {"mode": args.mode, "iids": selected, "snapshots": snapshots, "context": CONTEXT,
              "model": MODEL, "candidate_limit": POOL_SIZE, "read_limit": READS, "arms": list(ARMS),
              "source": SOURCE.name if frozen else None,
              "code": {file.name: sha256(file.read_bytes()).hexdigest()
                       for file in (Path(__file__), HERE / "fusion.py")}}
    if frozen:
        config["frozen_input_sha256"] = sha256(json.dumps({iid: frozen[iid] for iid in selected},
                                                        ensure_ascii=False).encode()).hexdigest()
    if manifest.exists() and config != json.loads(manifest.read_text(encoding="utf-8")):
        raise ValueError("Run configuration or implementation changed. Use a new run ID.")
    if not manifest.exists():
        save(manifest, config)

    result_path = out / "rows.jsonl"
    records = {row["iid"]: row for row in rows(result_path)}
    if records.keys() - set(selected):
        raise ValueError("Checkpoint contains an issue outside the cohort")
    pending = [iid for iid in selected if iid not in records]
    client = nullcontext(None)
    if args.mode == "live" and pending:
        env = load_env()
        if env.get("LLM_MODEL") != MODEL:
            raise ValueError(f"The live experiment requires the CuraLoc model {MODEL}")
        client = openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"],
                               max_retries=0, timeout=openai.Timeout(300, connect=15))
    with client as api, closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        transport = Transport(out, CONTEXT, 0, api, full=True)
        for iid in pending:
            issue = issues[iid]
            repo = Repository(connection, snapshots[iid], issue["repo"], issue["base_commit"])
            try:
                try:
                    row = execute(repo, issue["problem_statement"], iid, frozen.get(iid), transport)
                except InvalidOutput as error:
                    row = {"iid": iid, "outcome": "invalid_evidence", "error": str(error),
                           "swap": {"eligible": False, "applied": False},
                           "arms": {arm: {"read_sids": [], "visible_functions": [],
                                           "estimated_prompt_tokens": 0,
                                           "functions": [] if api else None} for arm in ARMS}}
                append(result_path, row)
                records[iid] = row
            finally:
                del repo
                gc.collect()
            rss = memguard.check(RSS_LIMIT, iid)
            if len(records) % 4 == 0 or len(records) == len(selected):
                print(f"{len(records)}/{len(selected)} rss_mib={rss:.0f} Pool._cache={len(Pool._cache)}", flush=True)
    save(out / "summary.json", summarize(records, args.mode, transport.finished))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--mode", choices=("replay", "live"), default="replay")
    parser.add_argument("--iid", action="append", help="Select a fixed issue. Repeat for multiple issues.")
    parser.add_argument("--count", type=int, default=12)
    args = parser.parse_args()
    if not args.run_id or Path(args.run_id).name != args.run_id or args.run_id in {".", ".."} or args.count < 1:
        parser.error("Provide a single directory name for --run-id and a positive --count")
    run(args)


if __name__ == "__main__":
    main()
