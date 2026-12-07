"""Compare four low-effort DeepSeek plans with frozen 200 and 208 readouts."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import random
import re
import runpy
import sqlite3
import sys
import time
from contextlib import closing
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs" / "s3-function-locator"
PRIOR = RUNS / "200-s3-evidence-queries/20261207-executable-checks"
REFERENCE = RUNS / "208-s3-admission-agreement/20261207-paired-evidence"
AUDIT = RUNS / "206-s3-plan-preserving-admission/20261207-same-width/admission-audit.json"
OUT = RUNS / "209-s3-deepseek-plan-pilot/20261207-low-plan-pilot"
SERVER_DEFAULT = OUT / "server-default"
MODEL = "deepseek-v4.1-flash"
BASE_URL = "https://cn.token.3dpclub.com"
MAX_OUTPUT = 1024
INPUT_LIMIT = 3200
SEED = 20261207
GROUPS = ("outside_scope", "inside_scope", "outside_scope", "existing_supplement")

A208 = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-admission-agreement.py")))
A206 = A208["A"]
B205 = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-scope-backoff-replay.py")))
E200 = B205["E"]
X, P, F, R, S = (B205[k] for k in ("X", "P", "F", "R", "S"))


def materials():
    _, _, prompts = E200["checked"](PRIOR)
    sources = R.read_jsonl(P.SOURCE / "rows.jsonl")
    qwen = X.frozen_rows(PRIOR, "plan")
    older = X.frozen_rows(E200["BASE"], "plan")
    baseline = X.frozen_rows(REFERENCE, "rows")
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert prompts.keys() == sources.keys() == qwen.keys() == older.keys() == baseline.keys() == gold.keys()
    return prompts, sources, qwen, older, baseline, gold


def hits(case, indexes, gold):
    return P.visibility(case, indexes) & gold


def replay(db, iid, sources, history, checks, gold):
    case = P.source_case(iid, sources)
    compiled = E200["compile_case"](db, iid, case, history, checks)
    primary = compiled["tables"]["new_evidence"]
    search = X.Search(case)
    widened, moves = B205["revise"](case, search, checks, compiled, exact_symbol=False)
    base = widened if moves and all(min(move["before"]) == 0 for move in moves) else primary
    proposals = A206["evaluate"](P.source_case(iid, sources), compiled, base, checks)
    selected = A208["evaluate"](P.source_case(iid, sources), compiled, proposals, checks)
    final = selected["tables"]["no_conflict"]
    ranked = [index for check in checks for index in search.rank(check, coupled=True)[0]]
    assert len(final) == len(P.visibility(case, final)) in (25, 26)
    assert final[:len(case["fallback"])] == case["fallback"]
    return {
        "width": len(final), "pre_admission": sorted(hits(case, ranked, gold)),
        "coverage_200": sorted(hits(case, primary, gold)), "coverage_208": sorted(hits(case, final, gold)),
        "table_208": [case["library"][index]["key"] for index in final], "table_indices": final,
        "backoff_swaps": len(moves) if base is widened else 0,
        "agreement_swaps": len(selected["moves"]["no_conflict"]),
    }


def prepare():
    prompts, sources, qwen, older, baseline, gold = materials()
    scored = {r["iid"]: r for r in P.read_json(REFERENCE / "coverage.json")["cases"]}
    groups = {key: set() for key in GROUPS}
    for row in P.read_json(AUDIT)["targets"]:
        iid, target = row["iid"], row["target"]
        if row["in_bound"] and target not in scored[iid]["arms"]["no_conflict"]:
            groups["inside_scope" if row["in_plan_scope"] else "outside_scope"].add(iid)
    for iid, row in scored.items():
        if len(gold[iid]["targets"]) != 1 or not row["arms"]["no_conflict"]:
            continue
        case = P.source_case(iid, sources)
        if not hits(case, case["fallback"], set(map(tuple, gold[iid]["targets"]))):
            groups["existing_supplement"].add(iid)

    rng = random.Random(SEED)
    selected, repos = {}, set()
    for group in GROUPS:
        eligible = sorted(iid for iid in groups[group] if prompts[iid]["estimate"] <= INPUT_LIMIT
                          and gold[iid]["repo"] not in repos)
        iid = rng.choice(eligible)
        selected[iid] = group
        repos.add(gold[iid]["repo"])

    selection = []
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        for iid, group in selected.items():
            packet = F.read_case(PRIOR, iid, prompts)
            assert R.digest(packet["prompt"]) == prompts[iid]["prompt_sha256"]
            truth = set(map(tuple, gold[iid]["targets"]))
            observed = replay(db, iid, sources, older[iid]["checks"], qwen[iid]["checks"], truth)
            assert observed["table_indices"] == baseline[iid]["tables"]["no_conflict"], iid
            assert observed["coverage_208"] == list(map(tuple, scored[iid]["arms"]["no_conflict"])), iid
            selection.append({"iid": iid, "group": group, **prompts[iid], "truth_count": len(truth),
                              "qwen_208_count": len(observed["coverage_208"])})
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"prechecked {len(selection)}/4 {iid} rss={rss:.1f} MiB "
                  f"cache={len(S.P0.Pool._cache)} elapsed={time.monotonic()-start:.1f}s", flush=True)
    R.freeze_json(OUT / "manifest.json", {
        "selection": selection, "random_seed": SEED, "model": MODEL, "base_url": BASE_URL,
        "effort": "low", "temperature": 0.3, "max_output_tokens": MAX_OUTPUT,
        "script_sha256": P.file_hash(Path(__file__)), "historical_outputs_sha256": P.file_hash(REFERENCE / "rows.jsonl"),
        "qwen_input_token_estimate": sum(row["estimate"] for row in selection),
        "max_requests": 4, "issue_executions": 0,
    })
    print(json.dumps(selection, ensure_ascii=False), flush=True)


def manifest():
    frozen = P.read_json(OUT / "manifest.json")
    original = OUT / "initial-runner.py"
    assert frozen["script_sha256"] == P.file_hash(original if original.exists() else Path(__file__))
    assert frozen["historical_outputs_sha256"] == P.file_hash(REFERENCE / "rows.jsonl")
    assert len(frozen["selection"]) == frozen["max_requests"] == 4
    return frozen


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_message(response, api_key):
    if response.headers.get_content_type() != "text/event-stream":
        raw = response.read().decode("utf-8", errors="replace")
        return json.loads(raw.replace(api_key, "[redacted]"))

    message = {"content": [], "usage": {}}
    blocks = {}
    for line in response:
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip().decode("utf-8", errors="replace")
        if data == "[DONE]":
            break
        event = json.loads(data.replace(api_key, "[redacted]"))
        match event.get("type"):
            case "message_start":
                message.update(event["message"])
            case "content_block_start":
                block = event["content_block"]
                block["thinking_characters"] = len(block.pop("thinking", ""))
                blocks[event["index"]] = block
            case "content_block_delta":
                block = blocks[event["index"]]
                delta = event["delta"]
                if "text" in delta:
                    block["text"] = block.get("text", "") + delta["text"]
                if "thinking" in delta:
                    block["thinking_characters"] += len(delta["thinking"])
            case "message_delta":
                message.update(event.get("delta", {}))
                message["usage"].update(event.get("usage", {}))
            case "message_stop":
                break
            case "error":
                raise ValueError("Error in response stream")
    if not message.get("stop_reason"):
        raise ValueError("Missing final response state")
    if blocks:
        message["content"] = [blocks[index] for index in sorted(blocks)]
    return message


def request(opener, api_key, iid, prompt, max_output, *, stream=False):
    body = {"model": MODEL, "system": S.SYSTEM, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3, "output_config": {"effort": "low"}}
    if max_output is not None:
        body["max_tokens"] = max_output
    if stream:
        body["stream"] = True
    message = Request(BASE_URL + "/v1/messages", data=json.dumps(body).encode("utf-8"), method="POST",
                      headers={"content-type": "application/json", "anthropic-version": "2023-06-01",
                               "x-api-key": api_key})
    start = time.monotonic()
    try:
        with opener.open(message, timeout=240 if stream else 75) as response:
            payload = read_message(response, api_key)
    except HTTPError as exc:
        info = exc.read(1000).decode("utf-8", errors="replace").replace(api_key, "[redacted]")
        return {"iid": iid, "status": "http_error", "code": exc.code, "detail": info}
    except (TimeoutError, URLError, ValueError) as exc:
        return {"iid": iid, "status": "outcome_unknown", "detail": type(exc).__name__}
    content = payload.get("content", [])
    return {"iid": iid, "status": "ok" if payload.get("model") == MODEL else "model_unverified",
            "model": payload.get("model"), "request_id": payload.get("id"),
            "text": "\n".join(block.get("text", "") for block in content if block.get("type") == "text")
            .replace(api_key, "[redacted]"),
            "thinking_characters": sum(block.get("thinking_characters", len(block.get("thinking", ""))) for block in content
                                       if block.get("type") == "thinking"),
            "stop_reason": payload.get("stop_reason"), "usage": payload.get("usage", {}),
            "latency_s": round(time.monotonic() - start, 3)}


def run(continuation=False, server_default=False):
    frozen = manifest()
    _, _, prompts = E200["checked"](PRIOR)
    destination = SERVER_DEFAULT if server_default else OUT
    attempts_path = destination / "attempts.jsonl"
    requests_path = destination / "requests.jsonl"
    attempts = R.read_jsonl(attempts_path)
    previous = R.read_jsonl(requests_path)
    assert attempts.keys() == previous.keys(), "Unresolved historical request"
    pending = [row for row in frozen["selection"] if row["iid"] not in attempts]
    if server_default:
        initial = R.read_jsonl(OUT / "attempts.jsonl")
        completed = R.read_jsonl(OUT / "requests.jsonl")
        assert initial.keys() == completed.keys()
        pending = [row for row in pending if row["iid"] not in initial][:1]
        R.freeze_json(destination / "manifest.json", {
            "original_manifest_sha256": P.file_hash(OUT / "manifest.json"),
            "previous_attempts_sha256": P.file_hash(OUT / "attempts.jsonl"),
            "runner_sha256": P.file_hash(Path(__file__)), "model": MODEL, "effort": "low",
            "stream": True, "max_output_tokens": None,
            "eligible_ids": [row["iid"] for row in frozen["selection"] if row["iid"] not in initial],
        })
    if not pending:
        return
    max_output = None if server_default else MAX_OUTPUT
    if continuation:
        assert previous and all(row["status"] == "ok" and type(row["usage"].get("output_tokens")) is int
                                for row in previous.values())
        used = sum(row["usage"]["output_tokens"] for row in previous.values())
        max_output = min(3 * MAX_OUTPUT, 4 * MAX_OUTPUT - used)
        if max_output <= MAX_OUTPUT:
            raise SystemExit("Remaining reserved output does not exceed the initial truncated request.")
        pending = pending[:1]
    else:
        assert all(row["status"] == "ok" and row["checks"] for row in previous.values())
    api_key = os.environ.get("EVIDENT_209_API_KEY")
    if not api_key:
        if not sys.stdin.isatty():
            raise SystemExit("Set EVIDENT_209_API_KEY or use a terminal with hidden input.")
        api_key = getpass.getpass("Model API credential (hidden): ")
    if not re.fullmatch(r"gp-[A-Za-z0-9]+", api_key):
        raise SystemExit("Unrecognized credential format")
    opener = build_opener(NoRedirect())
    for row in pending:
        iid = row["iid"]
        packet = F.read_case(PRIOR, iid, prompts)
        assert R.digest(packet["prompt"]) == row["prompt_sha256"]
        S.append(attempts_path, {"iid": iid, "sha256": row["prompt_sha256"], "max_output_tokens": max_output,
                                "effort": "low", "runner_sha256": P.file_hash(Path(__file__))})
        event = request(opener, api_key, iid, packet["prompt"], max_output, stream=server_default)
        if server_default and event.get("stop_reason") in {"max_tokens", "length"}:
            event["status"] = "truncated"
        event["checks"] = E200["decode"](event, packet["anchors"])
        event["prompt_sha256"] = row["prompt_sha256"]
        S.append(requests_path, event)
        print(json.dumps({k: event.get(k) for k in ("iid", "status", "code", "stop_reason", "usage")}), flush=True)
        if event["status"] != "ok" or not event["checks"]:
            raise SystemExit("Request recorded without a parseable plan.")


def score(destination=OUT):
    frozen = manifest()
    events = R.read_jsonl(destination / "requests.jsonl")
    assert events, "No returned requests"
    _, sources, qwen, older, baseline, gold = materials()
    scored = []
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        for n, entry in enumerate(frozen["selection"], 1):
            iid = entry["iid"]
            event = events.get(iid)
            if not event or event["status"] != "ok" or not event["checks"]:
                continue
            assert event["prompt_sha256"] == entry["prompt_sha256"]
            truth = set(map(tuple, gold[iid]["targets"]))
            old = replay(db, iid, sources, older[iid]["checks"], qwen[iid]["checks"], truth)
            new = replay(db, iid, sources, older[iid]["checks"], event["checks"], truth)
            assert old["table_indices"] == baseline[iid]["tables"]["no_conflict"] and old["width"] == new["width"]
            a, b = set(old["coverage_208"]), set(new["coverage_208"])
            scored.append({"iid": iid, "group": entry["group"], "gold": sorted(truth),
                           "qwen": old, "deepseek": new, "added": sorted(b-a), "lost": sorted(a-b),
                           "qwen_checks": qwen[iid]["checks"], "deepseek_checks": event["checks"]})
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"scored {n}/4 {iid} rss={rss:.1f} MiB cache={len(S.P0.Pool._cache)}", flush=True)
    counts = {"scored": len(scored), "requests": len(events), "gold": sum(len(r["gold"]) for r in scored),
              "qwen_coverage_208": sum(len(r["qwen"]["coverage_208"]) for r in scored),
              "deepseek_coverage_208": sum(len(r["deepseek"]["coverage_208"]) for r in scored),
              "qwen_before_admission": sum(len(r["qwen"]["pre_admission"]) for r in scored),
              "deepseek_before_admission": sum(len(r["deepseek"]["pre_admission"]) for r in scored),
              "added": sum(len(r["added"]) for r in scored), "lost": sum(len(r["lost"]) for r in scored),
              "usage_fields": {field: sum((r.get("usage") or {}).get(field, 0) or 0 for r in events.values())
                               for field in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                             "cache_read_input_tokens")},
              "terminal_requests": 0, "issue_executions": 0}
    filename = "summary.json" if destination == OUT else f"summary-{len(events)}.json"
    R.freeze_json(destination / filename, {"summary": counts, "cases": scored})
    print(json.dumps(counts), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("prepare", "run", "continue", "score", "run-server", "score-server"))
    args = parser.parse_args()
    F.memguard.watch(X.RAM_MIB)
    actions = {"prepare": prepare, "run": run, "continue": lambda: run(continuation=True), "score": score,
               "run-server": lambda: run(server_default=True), "score-server": lambda: score(SERVER_DEFAULT)}
    actions[args.stage]()
