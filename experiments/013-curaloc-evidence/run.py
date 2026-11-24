"""Run a paired CuraLoc evidence ablation on real SiliconFlow replies."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/012-curaloc/code"))

from run import (
    BatchBlocked, InvalidOutput, KS, MODEL, PATHS, RSS_LIMIT, RUNS, RetryIssue,
    ServiceBlocked, Transport, aggregate_ranked, append, evaluate_ranked, issue_batch,
    load_env, load_gold, memguard, openai, rows, save,
)
from curaloc import Repository, array, evidence_order, final_prompt, json_object, plan_prompt, rank_results, ranked_files
from pool import _is_test_path
import psutil


SOURCE = "20261116T003720-siliconflow-lite300"
OUT = ROOT / "runs/curaloc-base/013-curaloc-evidence"
CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
ARMS = ("A_original", "B_bm25_plus2", "C_relations", "D_groups", "E_groups_plus2")
PLAN_EXTRA = """
Also provide 1 to 4 entries in a "checks" list. Each entry names a concrete source question
needed to distinguish plausible edit locations. Identify the two source symbols needed to
answer it using exact inventory SIDs and a verified visible relation. Use this shape:
{"anchor":42,"relation":"callee","peer":17,"question":"Does the caller pass the option unchanged?"}.
The anchor must be a starting symbol. Relation must be callee, caller, override or same_class.
Use only relationships supported by the inventory. Leave checks empty if none are supported.
"""


def stable_rows(path):
    raw = path.read_bytes()
    return [json.loads(line) for line in raw.split(b"\n")[:-1] if line.strip()]


def fingerprint(prompt):
    return sha256(prompt.encode()).hexdigest()


def choose_tasks(baseline, requests, count):
    buckets = defaultdict(list)
    for iid in baseline:
        if all((iid, stage) in requests for stage in ("files", "plan", "rank")):
            buckets[iid.split("__", 1)[0]].append(iid)
    selected = []
    for bucket in buckets.values():
        bucket.sort(key=lambda iid: fingerprint("curaloc-evidence-v1:" + iid), reverse=True)
    while len(selected) < count:
        for repo in sorted(buckets):
            if buckets[repo] and len(selected) < count:
                selected.append(buckets[repo].pop())
        if not any(buckets.values()) and len(selected) < count:
            raise ValueError("Insufficient completed source tasks")
    return selected


def source_data():
    source = RUNS / SOURCE
    original = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if original["model"] != MODEL or not original["full_lite"]:
        raise ValueError("The source must be the full Qwen3-8B batch")
    baseline = {r["iid"]: r for r in stable_rows(source / "rows.jsonl") if r["outcome"] == "ok"}
    requests = {(e["iid"], e["stage"]): e for e in stable_rows(source / "requests.jsonl") if e["status"] == "ok"}
    return original, baseline, requests


def wait_for_worker(pid, out):
    if pid is None:
        return
    try:
        worker = psutil.Process(pid)
        cmdline = worker.cmdline()
        if SOURCE in cmdline and any("012-curaloc" in value for value in cmdline):
            print(f"Waiting for source run PID {pid} to release the SiliconFlow request slot", flush=True)
            save(out / "waiting.json", {"source": SOURCE, "pid": pid})
            worker.wait()
    except psutil.NoSuchProcess:
        pass
    source = RUNS / SOURCE
    identity = lambda entry: (entry["iid"], entry["attempt"])
    confirmed = {identity(e) for e in stable_rows(source / "requests.jsonl")}
    if any(identity(e) not in confirmed for e in stable_rows(source / "started.jsonl")):
        raise ServiceBlocked("The source runner exited with an unconfirmed request")


def sid_key(repo, sid):
    sym = repo.symbols[sid]
    return sym.path, sym.name


def function_keys(repo, sids):
    return [sid_key(repo, sid) for sid in sids if repo.symbols[sid].kind in ("function", "method")]


def bm25_sids(repo, admitted, cache):
    keys = {}
    for sid in admitted:
        key = sid_key(repo, sid)
        if repo.symbols[sid].kind in ("method", "function") and not _is_test_path(key[0]):
            keys.setdefault(key, sid)
    ranked = ((entry["path"], entry["qname"]) for entry in cache["pool"])
    return list(dict.fromkeys(keys[key] for key in ranked if key in keys))


def plan_with_checks(issue, repo, paths, votes, admitted, transport):
    def add_checks(prompt):
        header, body = prompt.split("\n\nIssue:\n", 1)
        return header + "\n\n" + PLAN_EXTRA.strip() + "\n\nIssue:\n" + body

    raw = plan_prompt(issue, repo, paths, votes, admitted,
                      lambda prompt: transport.fits("plan", add_checks(prompt)))
    return add_checks(raw)


def checked_pairs(repo, route, admitted, starts):
    allowed = set(admitted)
    accepted = {}
    for check in array(route.get("checks")):
        if not isinstance(check, dict):
            continue
        anchor, peer = check.get("anchor"), check.get("peer")
        relation, question = check.get("relation"), check.get("question")
        if (type(anchor) is not int or type(peer) is not int or anchor not in starts or peer not in allowed
                or anchor == peer or not isinstance(relation, str) or not isinstance(question, str)
                or not question.strip()):
            continue
        owner = repo.symbols[anchor].owner
        neighbors = {"callee": repo.calls[anchor], "caller": repo.called_by[anchor],
                     "override": repo.overrides[anchor] | repo.overridden_by[anchor],
                     "same_class": repo.methods.get(owner, ())}
        if peer in neighbors.get(relation, ()):
            accepted.setdefault((anchor, peer), question.strip())
    return accepted


def grouped_prompt(render, pairs, fallback, size):
    chosen = []
    for group in [*pairs, *((sid,) for sid in fallback)]:
        candidate = list(dict.fromkeys([*chosen, *group]))
        if len(candidate) > size or candidate == chosen:
            continue
        try:
            _, included = render(candidate)
        except InvalidOutput:
            continue
        if included == candidate:
            chosen = candidate
        if len(chosen) == size:
            break
    return render(chosen)


def add_evidence(render, shown, scored):
    seen = set(shown)
    extra = [sid for sid in scored if sid not in seen][:2]
    return render([*shown, *extra])


def paired_case(iid, repo, issue, cache, baseline, source_requests, transport, out, saved):
    paths, votes = ranked_files(repo, json_object(source_requests[iid, "files"]["text"]))
    admitted = repo.admit(paths)
    original = json_object(source_requests[iid, "plan"]["text"])
    evidence, starts, assessments = evidence_order(repo, original, admitted)
    fits = lambda text: transport.fits("rank", text)
    render = lambda order: final_prompt(issue, repo, original, order, starts, assessments, fits)
    a_prompt, a_shown = render(evidence)
    if (fingerprint(a_prompt) != source_requests[iid, "rank"]["prompt_sha256"]
            or [list(key) for key in function_keys(repo, a_shown)] != baseline["visible_functions"]):
        raise ValueError(f"Source evidence replay differs for {iid}")

    local_ranking = bm25_sids(repo, admitted, cache)
    samples = [(ARMS[0], (a_prompt, a_shown), ()),
               (ARMS[1], add_evidence(render, a_shown, local_ranking), ())]
    shared = {}

    def evaluate_arms(variants):
        for name, (prompt, shown), pairs in variants:
            digest = fingerprint(prompt)
            if name in saved:
                if saved[name]["prompt_sha256"] != digest:
                    raise ValueError(f"Arm checkpoint differs for {iid} {name}")
                shared.setdefault(digest, saved[name])
                continue
            reused = shared.get(digest)
            if reused is None:
                request_id = f"{iid}/{name}"
                order = transport.request(request_id, "rank", prompt, lambda answer: rank_results(answer, shown))
                response = next(e for e in reversed(transport.finished) if e["iid"] == request_id and e["status"] == "ok")
                usage = {key: response[key] for key in ("prompt_tokens", "completion_tokens", "latency_s")}
                functions = function_keys(repo, order)
                files = list(dict.fromkeys(repo.symbols[sid].path for sid in order))
            else:
                functions, files = reused["functions"], reused["files"]
                usage = reused["usage"]
            visible = set(shown)
            row = {"iid": iid, "arm": name, "prompt_sha256": digest, "input_estimate": transport.estimate(prompt),
                   "visible_sids": shown, "visible_functions": function_keys(repo, shown),
                   "functions": functions, "files": files, "validated_pairs": len(pairs),
                   "full_pairs_shown": sum(anchor in visible and peer in visible for anchor, peer in pairs),
                   "usage": usage, "reused_arm": reused["arm"] if reused else None}
            append(out / "arms.jsonl", row)
            saved[name] = row
            shared.setdefault(digest, row)

    evaluate_arms(samples)
    if all(name in saved for name in ARMS[2:]):
        return
    prompt = plan_with_checks(issue, repo, paths, votes, admitted, transport)

    def validate(plan):
        return plan, evidence_order(repo, plan, admitted)

    plan, (fallback, starts, assessments) = transport.request(iid, "plan", prompt, validate)
    pairs = checked_pairs(repo, plan, admitted, starts)
    relations = list(dict.fromkeys([*starts, *(peer for _, peer in pairs), *fallback]))
    visible_plan = {**plan, "hypotheses": [*array(plan.get("hypotheses")),
                    *(f"SID {a}, SID {b}: {question}" for (a, b), question in pairs.items())]}
    render_new = lambda order: final_prompt(issue, repo, visible_plan, order, starts, assessments, fits)
    size = len(a_shown)
    c = grouped_prompt(render_new, (), relations, size)
    d = grouped_prompt(render_new, pairs, relations, size) if pairs else c
    e = add_evidence(render_new, d[1], local_ranking)
    evaluate_arms([(ARMS[2], c, pairs), (ARMS[3], d, pairs), (ARMS[4], e, pairs)])


def summarize(out, completed, events):
    gold = load_gold(completed)
    scores, by_arm = {}, {}
    for arm in ARMS:
        arm_rows = [record["arms"][arm] for record in completed.values()]
        by_arm[arm] = {r["iid"]: evaluate_ranked(r["functions"], gold[r["iid"]].targets, ks=KS, iid=r["iid"])
                       for r in arm_rows}
        scores[arm] = {
            "functions": aggregate_ranked(list(by_arm[arm].values()), ks=KS),
            "file_mrr": statistics.mean(
                next((1 / k for k, path in enumerate(r["files"], 1) if path in gold[r["iid"]].gold_files), 0)
                for r in arm_rows),
            "full_source_coverage": sum(
                bool(gold[r["iid"]].targets)
                and set(gold[r["iid"]].targets) <= set(map(tuple, r["visible_functions"])) for r in arm_rows),
            "mean_input_estimate": statistics.mean(r["input_estimate"] for r in arm_rows),
            "median_rank_api_input_tokens": statistics.median(
                [r["usage"]["prompt_tokens"] for r in arm_rows if r["usage"]["prompt_tokens"] is not None] or [0]),
            "mean_visible_symbols": statistics.mean(len(r["visible_sids"]) for r in arm_rows),
            "tasks_with_verified_pairs": sum(r["validated_pairs"] > 0 for r in arm_rows),
            "total_complete_pairs_shown": sum(r["full_pairs_shown"] for r in arm_rows),
            "reused_rank_calls": sum(r["reused_arm"] is not None for r in arm_rows),
        }
    comparisons = {}
    for left, right in ((0, 1), (0, 2), (2, 3), (3, 4), (1, 4), (0, 4)):
        left, right = ARMS[left], ARMS[right]
        diff = [by_arm[right][iid].per_k[10]["hits"] - by_arm[left][iid].per_k[10]["hits"]
                for iid in completed if gold[iid].targets]
        comparisons[f"{right}_vs_{left}"] = {"gained": sum(n > 0 for n in diff), "lost": sum(n < 0 for n in diff),
                                              "tied": sum(n == 0 for n in diff), "net_targets": sum(diff)}
    accepted = [e for e in events if e["status"] in ("ok", "invalid_output")]
    save(out / "summary.json", {"completed": len(completed), "scores": scores, "paired": comparisons,
        "http_attempts": len(events), "accepted": len(accepted),
        "rate_limited": sum(e["status"] == "rate_limited" for e in events),
        "actual_input_tokens": sum(e["prompt_tokens"] or 0 for e in accepted),
        "actual_output_tokens": sum(e["completion_tokens"] or 0 for e in accepted)})


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, requests = source_data()
    out = OUT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    if args.resume:
        spec = json.loads(manifest_path.read_text(encoding="utf-8"))
        if spec["source"] != SOURCE or spec["arms"] != list(ARMS) or spec["context"] != original["context_estimate"]:
            raise ValueError("Resume parameters differ from the frozen manifest")
    else:
        if any(p.name not in ("stdout.log", "stderr.log") for p in out.iterdir()):
            raise ValueError("Use --resume for an existing run")
        spec = {"source": SOURCE, "iids": choose_tasks(baseline, requests, args.count), "arms": list(ARMS),
                "source_completed_when_selected": len(baseline),
                "context": original["context_estimate"], "model": MODEL, "tool_calls": 0, "embedding_calls": 0}
        save(manifest_path, spec)
    issues, snapshots = issue_batch(spec["iids"])
    with gzip.open(CACHE, "rt", encoding="utf-8") as f:
        cache = {r["iid"]: r for r in map(json.loads, f) if r["iid"] in issues}
    if any(cache[iid]["snapshot_id"] != sid for iid, sid in snapshots.items()):
        raise ValueError("Snapshot IDs differ between the ranking cache and CuraLoc")
    print(f"Frozen {len(spec['iids'])} paired tasks across {len(set(x['repo'] for x in issues.values()))} repositories",
          flush=True)
    if args.prepare_only:
        return 0
    wait_for_worker(args.wait_pid, out)
    env = load_env()
    endpoint = urlsplit(env["LLM_BASE_URL"])
    if (endpoint.scheme, endpoint.hostname, env.get("LLM_MODEL")) != ("https", "api.siliconflow.cn", MODEL):
        raise ValueError("Expected SiliconFlow China and Qwen/Qwen3-8B")
    saved = defaultdict(dict)
    for row in rows(out / "arms.jsonl"):
        saved[row["iid"]][row["arm"]] = row
    completed = {row["iid"]: row for row in rows(out / "rows.jsonl")}
    with openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"], max_retries=0,
                       timeout=openai.Timeout(300, connect=15)) as client:
        transport = Transport(out, spec["context"], 0, client, full=True)
        with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
            pending = [iid for iid in spec["iids"] if iid not in completed]
            while pending:
                retry = []
                for iid in pending:
                    issue = issues[iid]
                    repo = Repository(connection, snapshots[iid], issue["repo"], issue["base_commit"])
                    print(f"{iid} {len(completed)}/{len(spec['iids'])} rss_mib={memguard.rss_mb():.0f} Pool._cache=0",
                          flush=True)
                    try:
                        paired_case(iid, repo, issue["problem_statement"], cache[iid], baseline[iid], requests,
                                    transport, out, saved[iid])
                    except ServiceBlocked as exc:
                        append(out / "pending.jsonl", {"iid": iid, "kind": type(exc).__name__, "error": str(exc)})
                        if isinstance(exc, BatchBlocked):
                            raise
                        if isinstance(exc, RetryIssue):
                            retry.append(iid)
                    else:
                        result = {"iid": iid, "arms": saved[iid]}
                        append(out / "rows.jsonl", result)
                        completed[iid] = result
                    finally:
                        del repo
                        gc.collect()
                    memguard.check(RSS_LIMIT, iid)
                if retry and len(retry) == len(pending) and transport.next_request <= time.monotonic():
                    time.sleep(10)
                pending = retry
    if len(completed) != len(spec["iids"]):
        raise ServiceBlocked(f"{len(spec['iids']) - len(completed)} tasks still pending")
    summarize(out, completed, transport.finished)
    print(f"Completed {len(completed)} paired tasks. See summary.json.", flush=True)
    return 0


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("--run-id", required=True)
    options.add_argument("--count", type=int, default=24)
    options.add_argument("--wait-pid", type=int)
    options.add_argument("--prepare-only", action="store_true")
    options.add_argument("--resume", action="store_true")
    args = options.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ("", ".", "..") or args.count < 1:
        options.error("Expected a run directory name and a positive sample count")
    raise SystemExit(run(args))
