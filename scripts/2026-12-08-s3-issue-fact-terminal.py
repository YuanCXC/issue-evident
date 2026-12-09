"""Evaluate the frozen issue-fact admission policy with the existing Qwen interface."""

from __future__ import annotations

import argparse
import json
import math
import runpy
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve()
REPLAY = runpy.run_path(str(HERE.with_name("2026-12-08-s3-issue-fact-priority.py")))
P, F, R, S, X, H, T, M = (REPLAY[name] for name in ("P", "F", "R", "S", "X", "H", "T", "M"))
FULL = REPLAY["OLD"]["FULL"]
EARLIER = R.RUNS / "211-s3-boundary-admission-full/20261208-full-corpus"


def cached_responses():
    cache, baseline = FULL["reuse_terminals"]()
    rows = X.frozen_rows(EARLIER, "rows")
    directory = EARLIER / "terminal"
    replies = X.frozen_rows(directory, "final")
    events = R.read_jsonl(directory / "requests.jsonl", "request_id")
    for key, answer in replies.items():
        iid, _ = key.rsplit(".", 1)
        packet, entry = M["terminal_packet"](EARLIER, rows, key)
        event = events[answer["request_id"]]
        assert event["iid"] == key and event["prompt_sha256"] == entry["sha256"]
        assert H["H"]["decode"](key, event, packet["eligible"]) == answer
        if answer["status"] == "ok" and event["finish_reason"] == "stop":
            cache[iid].setdefault(entry["sha256"], answer)
    return cache, baseline


def inputs(out):
    manifest = P.read_json(out / "manifest.json")
    decision = P.read_json(out / "summary.json")
    assert manifest["experiment"] == REPLAY["EXP"] and manifest["sha256"] == REPLAY["hashes"]()
    assert decision["ending_gate"] and decision["rows_sha256"] == P.file_hash(out / "rows.jsonl")
    assert decision["scores_sha256"] == P.file_hash(out / "scored.jsonl")
    _, previous, records, interface, plans, terminal, _ = REPLAY["materials"]()
    rows = X.frozen_rows(out, "rows")
    assert rows.keys() == records.keys() == set(manifest["ids"])
    return rows, previous, records, interface, plans, terminal


def render(iid, rows, previous, records, interface):
    case = P.source_case(iid, records)
    case["library"].extend(previous[iid]["extra"])
    return T.render(iid, case, rows[iid]["arms"]["D"]["table"], interface)


def appearance(out):
    paths = {"runner": HERE, "decision": out / "summary.json", "rows": out / "rows.jsonl", "interface": T.INTERFACE}
    return {name: P.file_hash(file) for name, file in paths.items()}


def prepare(out):
    rows, previous, records, interface, _, terminal = inputs(out)
    cache, _ = cached_responses()
    config = interface["request_config"]
    assert config["model"] == S.MODEL == "Qwen/Qwen3-8B" and config["system"] == S.SYSTEM
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    items = {}
    for iid in sorted(rows):
        prompt, visible = render(iid, rows, previous, records, interface)
        expected = rows[iid]["arms"]["D"]
        digest, estimate = R.digest(prompt), meter.prompt(prompt)
        assert digest == expected["sha256"] and estimate == expected["estimate"] <= terminal[iid]["estimate"]
        assert len(visible) == terminal[iid]["width"] in (25, 26)
        items[iid] = {"sha256": digest, "estimate": estimate, "cached": digest in cache[iid], "width": len(visible)}
    pending = [iid for iid, item in items.items() if not item["cached"]]
    frozen = {"sha256": appearance(out), "items": items, "ids": pending, "model": config["model"],
              "output_cap": config["max_tokens"], "new_requests": len(pending), "reused": len(items)-len(pending),
              "reserve": sum(items[iid]["estimate"] + config["max_tokens"] for iid in pending), "issue_executions": 0}
    R.freeze_json(out / "terminal/input-freeze.json", frozen)
    print(json.dumps({key: value for key, value in frozen.items() if key not in ("items", "ids")}, indent=2), flush=True)


def checked(out):
    frozen = P.read_json(out / "terminal/input-freeze.json")
    assert frozen["sha256"] == appearance(out) and frozen["model"] == S.MODEL == "Qwen/Qwen3-8B"
    assert len(frozen["items"]) == 299 and len(frozen["ids"]) == frozen["new_requests"]
    assert set(frozen["ids"]) == {iid for iid, row in frozen["items"].items() if not row["cached"]}
    return frozen


def send(out):
    frozen = checked(out)
    rows, previous, records, interface, _, _ = inputs(out)
    directory = out / "terminal"

    def evaluate(client, iid):
        prompt, visible = render(iid, rows, previous, records, interface)
        item = frozen["items"][iid]
        assert R.digest(prompt) == item["sha256"] and len(visible) == item["width"]
        reply = client.once(iid, "final", prompt, item["estimate"])
        return H["H"]["decode"](iid, reply, visible)

    if frozen["ids"]:
        P.generate(directory, "final", frozen["output_cap"], frozen["reserve"] * 11 // 10, frozen["ids"], evaluate)


def score(out):
    frozen = checked(out)
    rows, previous, records, interface, plans, _ = inputs(out)
    cache, baseline = cached_responses()
    directory = out / "terminal"
    replies = X.frozen_rows(directory, "final") if frozen["ids"] else {}
    events = R.read_jsonl(directory / "requests.jsonl", "request_id")
    assert replies.keys() == set(frozen["ids"]) and len(events) == len(replies)
    gold = R.read_jsonl(R.SOURCES["gold"])
    path = directory / "scored.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= rows.keys() == gold.keys()
    totals = Counter()
    for iid, item in frozen["items"].items():
        prompt, allowed = render(iid, rows, previous, records, interface)
        assert R.digest(prompt) == item["sha256"] and len(allowed) == item["width"]
        target = set(map(tuple, gold[iid]["targets"]))
        reference = {tuple(key) for key in baseline[iid]["locations"] if key is not None} & target
        if item["cached"]:
            result = cache[iid][item["sha256"]]
        else:
            result = replies[iid]
            event = events[result["request_id"]]
            assert event["iid"] == iid and event["prompt_sha256"] == item["sha256"]
            assert H["H"]["decode"](iid, event, allowed) == result
        chosen = [tuple(key) for key in result["locations"] if key is not None]
        assert len(chosen) == len(set(chosen)) == result["valid"] <= 10
        scope = set(map(tuple, allowed.values()))
        assert set(chosen) <= scope
        hits = set(chosen) & target
        totals.update(tasks=1, gold=len(target), original=len(reference), hits=len(hits), covered=len(scope & target),
                      added=len(hits-reference), lost=len(reference-hits), up=len(hits)>len(reference),
                      down=len(hits)<len(reference), full_output=result["valid"]==10, terminal_tokens=result["tokens"],
                      original_terminal_tokens=baseline[iid]["tokens"], invalid_requests=result["status"]!="ok")
        scored = {"iid": iid, "gold": len(target), "reference": sorted(reference), "selected": chosen, "hits": sorted(hits),
                  "added": sorted(hits-reference), "lost": sorted(reference-hits), "cached": item["cached"],
                  "request_id": result["request_id"], "valid": result["valid"]}
        if iid in done:
            assert json.loads(json.dumps(scored)) == done[iid]
        else:
            S.append(path, scored)
    assert (totals["tasks"], totals["gold"], totals["original"], totals["covered"]) == (299, 321, 206, 236)
    changed = totals["up"] + totals["down"]
    p = min(1, 2*sum(math.comb(changed, k) for k in range(min(totals["up"], totals["down"])+1)) / 2**changed)
    plan_tokens = sum(row["tokens"] for row in plans.values())
    report = dict(totals) | {"model": S.MODEL, "score_sha256": P.file_hash(path), "plan_tokens": plan_tokens,
        "s3_total_tokens": totals["terminal_tokens"]+plan_tokens, "reference_s3_tokens": totals["original_terminal_tokens"]+plan_tokens,
        "new": FULL["usage"](list(events.values())), "reused": frozen["reused"], "issue_executions": 0,
        "calls_including_s1": 3, "exact_paired_sign_p": p}
    R.freeze_json(directory / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "send", "score"))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    {"prepare": prepare, "send": send, "score": score}[args.stage](args.out)


if __name__ == "__main__":
    main()
