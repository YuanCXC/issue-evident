"""Replay 176's selected diagnostic cases with empty and original read menus."""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s176", ROOT / "scripts/2026-12-04-s3-optional-source-request.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
R = P.R.R165
E176 = S162.RUNS / "176-s3-optional-source-request"
PRE176 = E176 / "20261204T125000-offline"
RUN176 = E176 / "20261204T125200-menu"
ARMS = ("A", "B")
SEED = 17720261204
EXP = "177-s3-menu-ablation"


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    original = S162.jload(PRE176 / "sample.json")
    prior, freeze = S162.frozen_stage(PRE176, "preflight", original["ids"])
    before_path = RUN176 / "rows.jsonl"
    before = S153.indexed(before_path)
    summary = S162.jload(RUN176 / "summary.json")
    assert summary["rows_sha256"] == S153.text_hash(before_path) and set(before) == set(original["ids"])
    request_path = RUN176 / "requests.jsonl"
    received, f = S162.frozen_stage(RUN176, "responses", original["ids"])
    assert f["requests_sha256"] == S153.text_hash(request_path)
    requests = S153.indexed(request_path)
    ids = sorted(i for i, row in before.items() if len(row["hits"]) != len(row["125_B_hits"]))
    assert len(ids) == 38
    first_a = set(random.Random(SEED).sample(ids, len(ids) // 2))
    orders = {i: list(ARMS if i in first_a else ARMS[::-1]) for i in ids}
    config = original["request_config"]
    assert config["model"] == R.S125.MODEL and config["max_tokens"] == R.P.MAX_OUTPUT
    meter = P.P.S171.Meter(tokenizer, config["system"])
    plan = {"ids": ids, "orders": orders, "seed": SEED, "experiment": EXP, "request_config": config,
            "176_preflight_sha256": freeze["rows_sha256"], "176_score_sha256": summary["rows_sha256"],
            "176_requests_sha256": f["requests_sha256"], "runner_sha256": S153.text_hash(Path(__file__)),
            "diagnostic_only": True, "third_calls": 0}
    S153.freeze_file(out / "sample.json", plan)
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    for iid in ids:
        file = S163.artifact(out, "preflight", iid)
        if iid in done:
            assert S155.digest(file) == done[iid]["packet_sha256"]
            continue
        source = P.artifact(PRE176, prior, iid)
        prompt = source["prompt"]
        prefix, payload = prompt.rsplit("\n", 1)
        body = json.loads(payload)
        assert prefix + "\n" == P.INSTRUCTION and body["read_menu"]
        assert P.P.compact(body) == payload
        assert len(body["candidates"]) == 20
        a_prompt = prefix + "\n" + P.P.compact({**body, "read_menu": []})
        a_tokens, b_tokens = meter.prompt(a_prompt), meter.prompt(prompt)
        old_req = requests[iid]
        assert S162.S146.sha(prompt) == old_req["prompt_sha256"]
        assert b_tokens == prior[iid]["prompt_tokens"] == old_req["prompt_tokens"] == received[iid]["prompt_tokens"]
        assert b_tokens - a_tokens == prior[iid]["menu_tokens"]
        packet = {"iid": iid, "keys": source["keys"], "menus": {"A": {}, "B": source["menu"]},
                  "prompts": {"A": a_prompt, "B": prompt}, "prompt_tokens": {"A": a_tokens, "B": b_tokens}}
        sha = S163.write_packet(file, packet)
        S140.append(path, {"iid": iid, "packet_sha256": sha, "tokens": packet["prompt_tokens"],
                           "order": orders[iid], "B_prompt_sha256": old_req["prompt_sha256"]})
    rr = S153.indexed(path)
    assert set(rr) == set(ids)
    pre = {"tasks": len(ids), "rows_sha256": S153.text_hash(path), "sample_sha256": S153.text_hash(out / "sample.json"),
           "prompt_tokens": {a: sum(r["tokens"][a] for r in rr.values()) for a in ARMS},
           "125_B_hits": sum(len(before[i]["125_B_hits"]) for i in ids),
           "176_hits": sum(len(before[i]["hits"]) for i in ids),
           "targets": sum(len(before[i]["targets"]) for i in ids)}
    S153.freeze_file(path.with_name("freeze.json"), pre)
    print(json.dumps(pre, indent=2), flush=True)


def run(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    inputs, pre = S162.frozen_stage(preflight, "preflight", ids)
    assert pre["sample_sha256"] == S153.text_hash(preflight / "sample.json")
    out.mkdir(parents=True, exist_ok=True)
    R.P.CAP = max(pre["prompt_tokens"].values()) + len(ids) * plan["request_config"]["max_tokens"]
    S153.freeze_file(out / "sample.json", {"ids": ids, "orders": plan["orders"], "request_config": plan["request_config"],
                     "max_requests": 2 * len(ids), "third_calls": 0, "preflight_rows_sha256": pre["rows_sha256"],
                     "reserved_tokens_per_arm": R.P.CAP, "max_workers": R.WORKERS})
    path = out / "responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    client = R.Client(out)
    started_file = out / "started.jsonl"
    starts = {(e["iid"], e["stage"]) for e in S153.jsonl(started_file)} if started_file.exists() else set()
    interrupted = starts - set(client.by_pair)
    started = time.monotonic()

    def one(iid):
        p = P.artifact(preflight, inputs, iid)
        arms = {}
        for a in inputs[iid]["order"]:
            if (iid, a) in interrupted:
                e = {"status": "outcome_unknown", "request_id": f"{iid}:{a}:1"}
            else:
                e = client.once(iid, a, p["prompts"][a], p["prompt_tokens"][a])
                if e["status"] == "ok":
                    assert e["prompt_tokens"] == p["prompt_tokens"][a]
            slots, errors, pick, decision = P.decode(e.get("text", ""), {"keys": p["keys"], "menu": p["menus"][a]})
            if e["status"] != "ok":
                errors, decision = {"request_error": 1}, "request_error"
            arms[a] = {"status": e["status"], "request_id": e["request_id"], "finish_reason": e.get("finish_reason"),
                       "prompt_tokens": e.get("prompt_tokens"), "completion_tokens": e.get("completion_tokens"),
                       "locations": slots, "functions": [p["keys"][s] if s else None for s in slots],
                       "errors": errors, "read_file": pick, "decision": decision}
        return {"iid": iid, "order": inputs[iid]["order"], "arms": arms}

    try:
        with ThreadPoolExecutor(max_workers=R.WORKERS) as pool:
            pending = [pool.submit(one, iid) for iid in ids if iid not in done]
            for n, future in enumerate(as_completed(pending), len(done) + 1):
                row = future.result()
                S140.append(path, row)
                S153.progress("menu-ablation", n, len(ids), row["iid"], started)
    finally:
        client.close()
    assert set(S153.indexed(path)) == set(ids)
    assert set(client.by_pair) | interrupted == {(i, a) for i in ids for a in ARMS}
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path),
                     "requests": len(client.by_pair) + len(interrupted), "preflight_rows_sha256": pre["rows_sha256"],
                     "requests_sha256": S153.text_hash(out / "requests.jsonl"), "interrupted": sorted(interrupted)})


def score(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    _, pre = S162.frozen_stage(preflight, "preflight", ids)
    replay, fr = S162.frozen_stage(out, "responses", ids)
    assert fr["preflight_rows_sha256"] == pre["rows_sha256"]
    assert fr["requests_sha256"] == S153.text_hash(out / "requests.jsonl")
    path_176 = RUN176 / "rows.jsonl"
    assert plan["176_score_sha256"] == S153.text_hash(path_176)
    fixed = S153.indexed(path_176)
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    rows = []
    for iid in ids:
        ref, result = fixed[iid], replay[iid]
        gold = P.keys(ref["targets"])
        original = P.keys(ref["125_B_hits"])
        old_menu = P.keys(ref["hits"])
        lost_old = original - old_menu
        result = {**result, "targets": sorted(gold), "125_B_hits": sorted(original), "176_hits": sorted(old_menu),
                  "176_lost_125": sorted(lost_old), "selection_group": "historical_down" if len(original) > len(old_menu) else "historical_up"}
        hits = {}
        for a in ARMS:
            arm = result["arms"][a]
            h = hits[a] = P.keys(k for k in arm["functions"] if k is not None) & gold
            arm.update(hits=sorted(h), recovered_125=sorted(h & lost_old), retained_125=sorted(h & original),
                       gains_125=sorted(h - original), losses_125=sorted(original - h))
        result["A_gains"] = sorted(hits["A"] - hits["B"])
        result["A_losses"] = sorted(hits["B"] - hits["A"])
        result["A_only_recovered_125"] = sorted((hits["A"] - hits["B"]) & lost_old)
        result["B_only_recovered_125"] = sorted((hits["B"] - hits["A"]) & lost_old)
        record = json.loads(json.dumps(result))
        if iid in done:
            assert done[iid] == record
        else:
            S140.append(path, record)
        rows.append(record)
    summary = {"tasks": len(ids), "requests": fr["requests"], "third_calls": 0, "issue_executions": 0,
               "rows_sha256": S153.text_hash(path), "groups": {}}
    for label in ("all", "historical_down", "historical_up"):
        rr = [r for r in rows if label == "all" or r["selection_group"] == label]
        values = {"tasks": len(rr), "arms": {}}
        for k in ("targets", "125_B_hits", "176_hits", "176_lost_125", "A_gains", "A_losses",
                  "A_only_recovered_125", "B_only_recovered_125"):
            values[k] = sum(len(r[k]) for r in rr)
        diff = [len(r["A_gains"]) - len(r["A_losses"]) for r in rr]
        values.update(A_ahead=sum(x > 0 for x in diff), B_ahead=sum(x < 0 for x in diff), tied=sum(x == 0 for x in diff))
        for a in ARMS:
            ar = [r["arms"][a] for r in rr]
            values["arms"][a] = {k: sum(len(r[k]) for r in ar) for k in
                                 ("hits", "recovered_125", "retained_125", "gains_125", "losses_125")}
            values["arms"][a].update(prompt_tokens=sum(r["prompt_tokens"] or 0 for r in ar),
                                     completion_tokens=sum(r["completion_tokens"] or 0 for r in ar),
                                     valid_ten=sum(not r["errors"] for r in ar),
                                     decisions=dict(Counter(r["decision"] for r in ar)),
                                     statuses=dict(Counter(r["status"] for r in ar)))
        summary["groups"][label] = values
    S153.freeze_file(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "run", "score"))
    parser.add_argument("--preflight", required=True, type=Path)
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--tokenizer", type=Path)
    args = parser.parse_args()
    S162.memguard.watch()
    if args.stage == "prepare":
        prepare(args.preflight, args.tokenizer)
    elif args.stage == "run":
        run(args.preflight, args.outdir)
        score(args.preflight, args.outdir)
    else:
        score(args.preflight, args.outdir)


if __name__ == "__main__":
    main()
