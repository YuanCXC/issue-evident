"""Paired request-budget evaluation of the pinned SWE-Adept localizer."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import gc
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
import openai

from adapter import (
    FILTERS, MAX_INPUT, MAX_OUTPUT, MAX_SEARCH_OUTPUT, MODEL, REVISION, UPSTREAM,
    ContextBudgetExceeded, SiliconFlow,
    bind_snapshot_tools, export_snapshot, load_upstream, project_locations,
    release_snapshot_tools,
)
from src.config.paths import PATHS
from src.evaluation.gold import load_gold
from src.evaluation.ranking import evaluate_ranked
from src.evaluation.report import aggregate_ranked
from src.faithful.bridge import RateLimitExhausted, RequestOutcomeUnknown


RUNS = ROOT / "baselines/swe-adept/runs"
KS = (1, 3, 5, 10)
SEED = 20261115
RSS_LIMIT_MB = 1800
P1 = ROOT / "runs/locator/20261114T1530-p1-int2/metrics-final/per_task.jsonl"


def entries(path):
    if path.exists():
        with path.open(encoding="utf-8") as file:
            for line in file:
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def save(path, payload):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def load_batch(limit, explicit_ids):
    lite = set(json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"])
    issues = {}
    by_repo = defaultdict(list)
    for row in entries(PATHS.issues_jsonl):
        iid = row["instance_id"]
        if iid in lite:
            issues[iid] = {key: row[key] for key in ("repo", "base_commit", "problem_statement")}
            by_repo[row["repo"]].append(iid)
    if set(issues) != lite:
        raise ValueError("Missing local Lite issues")
    if explicit_ids:
        iids = explicit_ids
    else:
        rng = random.Random(SEED)
        for iids_in_repo in by_repo.values():
            iids_in_repo.sort()
            rng.shuffle(iids_in_repo)
        # One randomly sampled issue per repo before taking a second issue from any repo.
        iids = [group[i] for i in range(max(map(len, by_repo.values())))
                for _, group in sorted(by_repo.items()) if i < len(group)][:limit]
    if not iids or len(set(iids)) != len(iids) or set(iids) - lite:
        raise ValueError("Expected nonempty, unique Lite instance IDs")
    snapshots = {row["iid"]: row["snapshot_id"] for row in entries(PATHS.derived_snapshot_map)
                 if row["iid"] in iids}
    return iids, issues, snapshots


def summarize(path, manifest, done):
    arms = {}
    gold = load_gold(manifest["iids"])
    if set(gold) != set(manifest["iids"]):
        raise ValueError("Missing S1 evaluation labels")
    paired = [iid for iid in manifest["iids"] if all((iid, b) in done for b in manifest["budgets"])]
    for budget in manifest["budgets"]:
        # Use the same attempted issues for both arms, including empty/failed results.
        rows = [done[(iid, budget)] for iid in paired]
        ranked = [evaluate_ranked(row["functions"], gold[row["instance_id"]].targets,
                                  ks=KS, iid=row["instance_id"]) for row in rows]
        counts = [len(row["calls"]) for row in rows]
        files = {}
        for k in KS:
            ranks = [next((i for i, file in enumerate(row["files"][:k], 1)
                           if file in gold[row["instance_id"]].gold_files), None) for row in rows]
            files[k] = {
                "hit": statistics.mean(rank is not None for rank in ranks) if ranks else None,
                "mrr": statistics.mean(1 / rank if rank else 0 for rank in ranks) if ranks else None,
            }
        arms[budget] = {"attempted": sum(b == budget for _, b in done),
                        "scored": len(rows), "finished": sum(row["outcome"] == "ok" for row in rows),
                        "functions": aggregate_ranked(ranked, ks=KS), "files": files,
                        "total_requests": sum(counts), "mean_requests": statistics.mean(counts) if counts else None,
                        "mean_wall_s": statistics.mean(row["wall_s"] for row in rows) if rows else None}
    p1_rows = {row["iid"]: row for row in entries(P1) if row["iid"] in paired}
    p1 = None
    if paired and set(p1_rows) == set(paired):
        ranked = [evaluate_ranked(p1_rows[iid]["pred"], gold[iid].targets, ks=KS, iid=iid) for iid in paired]
        p1 = {"functions": aggregate_ranked(ranked, ks=KS),
              "file_hit_at_10": statistics.mean(p1_rows[iid]["file_level"]["file_hit_at_k"]["10"] for iid in paired),
              "mean_requests": statistics.mean(p1_rows[iid]["report_gen_calls"] for iid in paired)}
    save(path / "summary.json", {"manifest": manifest, "paired_iids": paired, "arms": arms, "p1": p1})


def localize(author, transport, prompts, tools, connection, issue, snapshot, path, chunks, files,
             iid, budget, out):
    calls = []
    started = time.monotonic()
    result = {"instance_id": iid, "budget": budget, "calls": calls,
              "locations": [], "files": [], "functions": []}
    append(out / "started.jsonl", {"instance_id": iid, "budget": budget})
    def record_call(call):
        append(out / "requests.jsonl", {"instance_id": iid, "budget": budget, **call})

    transport.begin(budget, calls, record_call)
    try:
        agent = author.CodeLocationAgent(model=MODEL, tools=tools, prompt_template=prompts,
                                         temperature=0.1, enable_caching=False)
        agent.tool_trace = False
        locations = agent.search(repo_name=issue["repo"].split("/")[-1], repo_path=str(path),
                                 chunks_file=str(chunks), issue_description=issue["problem_statement"],
                                 max_iterations=budget - FILTERS,
                                 log_file=str(out / f"{iid}-{budget}.log"))
        pred_files, pred_functions, unresolved = project_locations(connection, snapshot, files, locations)
        result.update(outcome="ok" if pred_files else "empty_output", locations=locations,
                      files=pred_files, functions=pred_functions, unmapped=unresolved)
    except (ContextBudgetExceeded, RateLimitExhausted, RequestOutcomeUnknown, openai.APIStatusError) as exc:
        result.update(outcome=type(exc).__name__, http_status=getattr(exc, "status_code", None),
                      provider_code=getattr(exc, "code", None))
    finally:
        release_snapshot_tools()
        gc.collect()
    result["wall_s"] = round(time.monotonic() - started, 3)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--iids", nargs="+")
    parser.add_argument("--budgets", type=int, nargs="+", default=[5, 8])
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--tokens-per-window", type=int, default=9500)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")
    if (args.limit < 1 or args.interval < 0 or args.tokens_per_window < 1
        or len(set(args.budgets)) != len(args.budgets) or min(args.budgets) <= FILTERS):
        parser.error("Invalid sample size, request interval, or request budgets")
    out = RUNS / args.run_id
    out.mkdir(parents=True, exist_ok=args.resume)
    memguard.watch(limit_mb=RSS_LIMIT_MB)
    iids, issues, snapshots = load_batch(args.limit, args.iids)
    manifest = {"experiment": "011-swe-adept-budget", "upstream": REVISION, "model": MODEL,
                "iids": iids, "budgets": args.budgets, "max_input_estimate": MAX_INPUT,
                "max_output": MAX_OUTPUT, "max_search_output": MAX_SEARCH_OUTPUT,
                "interval_s": args.interval, "seed": SEED,
                "tokens_per_window": args.tokens_per_window,
                "prepare_only": args.prepare_only}
    if args.resume:
        if json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
            parser.error("Resume parameters must match the frozen manifest")
    else:
        save(out / "manifest.json", manifest)
    done = {(row["instance_id"], row["budget"]): row for row in entries(out / "rows.jsonl")}
    recorded = defaultdict(list)
    for call in entries(out / "requests.jsonl"):
        recorded[(call["instance_id"], call["budget"])].append(call)
    for row in entries(out / "started.jsonl"):
        key = (row["instance_id"], row["budget"])
        if key not in done:
            interrupted = {**row, "outcome": "interrupted_unknown", "calls": recorded[key],
                           "wall_s": 0, "locations": [], "files": [], "functions": []}
            append(out / "rows.jsonl", interrupted)
            done[key] = interrupted
    transport = None if args.prepare_only else SiliconFlow(args.interval, args.tokens_per_window)
    author, build_code_tree = load_upstream(transport)
    prompts = author.load_agent_config(UPSTREAM / "code_location_agent_config.yaml")
    tools = author.load_tool_definitions(UPSTREAM / "tools/tool_definitions.yaml")
    consecutive_limits = 0
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for index, iid in enumerate(iids):
            arm_order = args.budgets if index % 2 == 0 else list(reversed(args.budgets))
            pending = [b for b in arm_order if (iid, b) not in done]
            if not pending:
                continue
            issue = issues[iid]
            snapshot = snapshots[iid]
            with TemporaryDirectory(prefix="snapshot-", dir=out) as work:
                path = Path(work) / "repo"
                chunks = Path(work) / "chunks.json"
                files = export_snapshot(connection, snapshot, issue["repo"], issue["base_commit"], path)
                build_code_tree(str(path), str(chunks))
                print(f"[{index + 1}/{len(iids)}] {iid} files={len(files)} chunks_mib={chunks.stat().st_size / 2**20:.1f} "
                      f"rss_mib={memguard.rss_mb():.0f} Pool._cache=0 (unused)", flush=True)
                if args.prepare_only:
                    continue
                bind_snapshot_tools(author, files)
                for budget in pending:
                    row = localize(author, transport, prompts, tools, connection, issue, snapshot,
                                   path, chunks, files, iid, budget, out)
                    append(out / "rows.jsonl", row)
                    done[(iid, budget)] = row
                    print(f"  budget={budget} {row['outcome']} requests={len(row['calls'])} "
                          f"files={len(row['files'])} functions={len(row['functions'])} wall_s={row['wall_s']}", flush=True)
                    summarize(out, manifest, done)
                    memguard.check(RSS_LIMIT_MB, iid)
                    if row["outcome"] in ("RequestOutcomeUnknown", "BadRequestError", "AuthenticationError",
                                          "PermissionDeniedError", "NotFoundError"):
                        return 1
                    consecutive_limits = consecutive_limits + 1 if row["outcome"] == "RateLimitExhausted" else 0
                    if consecutive_limits >= 3:
                        return 1
                    if consecutive_limits:
                        transport.next_request = max(transport.next_request, time.monotonic() + 65)
            gc.collect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
