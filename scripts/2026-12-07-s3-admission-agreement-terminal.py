"""Reuse matching terminal replies and evaluate the frozen agreement policy."""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path
import runpy


H = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-scope-backoff-terminal.py")))
X, P, F, R, S, T, PRIOR = (H[name] for name in ("X", "P", "F", "R", "S", "T", "PRIOR"))
REFERENCE = R.RUNS / "205-s3-scope-backoff-replay/20261207-paired-scope"
ARM = "no_conflict"


def originals():
    freeze_200, answers_200 = H["prior_outputs"]()
    old = REFERENCE / "terminal"
    freeze_205 = H["checked"](REFERENCE, old)
    answers_205 = X.frozen_rows(old, "final")
    requests = R.read_jsonl(old / "requests.jsonl", "request_id")
    gate = P.read_json(REFERENCE / "missing-evidence-sensitivity-freeze.json")
    assert gate["rows_sha256"] == P.file_hash(REFERENCE / "rows.jsonl")
    active = set(gate["ids_205"])
    assert active <= answers_205.keys()
    cached, baseline = {}, {}
    for iid, row in answers_200.items():
        key = freeze_200["inputs"][iid]["sha256"]
        cached[iid] = {key: row}
        baseline[iid] = row
    for iid, row in answers_205.items():
        event = requests[row["request_id"]]
        key = freeze_205["inputs"][iid]["sha256"]
        assert event["iid"] == iid and event["prompt_sha256"] == key and event["status"] == "ok"
        cached[iid][key] = row
        if iid in active:
            baseline[iid] = row
    return cached, baseline


def materials(out):
    return (X.frozen_rows(out, "rows"), X.frozen_rows(PRIOR, "execution"),
            R.read_jsonl(P.SOURCE / "rows.jsonl"), P.read_json(T.INTERFACE))


def render(iid, rows, previous, records, interface):
    case = P.source_case(iid, records)
    case["library"].extend(previous[iid]["extra"])
    return T.render(iid, case, rows[iid]["tables"][ARM], interface)


def prepare(out, dest):
    rows, previous, records, interface = materials(out)
    cached, _ = originals()
    config = interface["request_config"]
    assert config["model"] == S.MODEL == "Qwen/Qwen3-8B" and config["system"] == S.SYSTEM
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    inputs = {}
    for iid in sorted(rows):
        prompt, eligible = render(iid, rows, previous, records, interface)
        digest = R.digest(prompt)
        inputs[iid] = {"sha256": digest, "estimate": meter.prompt(prompt), "width": len(eligible),
                       "reuse": digest in cached[iid]}
    cap = config["max_tokens"]
    requests = [row for row in inputs.values() if not row["reuse"]]
    assert len(inputs) == 299 and max(row["estimate"] for row in inputs.values()) < 22000
    freeze = {"tasks": len(inputs), "arm": ARM, "model": S.MODEL, "output_cap": cap,
              "send": len(requests), "reuse": len(inputs)-len(requests), "inputs": inputs,
              "new_reserve": sum(row["estimate"]+cap for row in requests),
              "prompt_median": statistics.median(row["estimate"] for row in inputs.values()),
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "script_sha256": P.file_hash(Path(__file__)),
              "interface_sha256": P.file_hash(T.INTERFACE),
              "prior_freeze_sha256": P.file_hash(REFERENCE / "terminal/input-freeze.json"),
              "gate_sha256": P.file_hash(REFERENCE / "missing-evidence-sensitivity-freeze.json")}
    R.freeze_json(dest / "input-freeze.json", freeze)
    print(json.dumps({k:v for k,v in freeze.items() if k != "inputs"}, indent=2), flush=True)


def checked(out, dest):
    frozen = P.read_json(dest / "input-freeze.json")
    assert frozen["model"] == S.MODEL == "Qwen/Qwen3-8B" and frozen["arm"] == ARM
    for field, file in {"rows_sha256": out / "rows.jsonl", "script_sha256": Path(__file__),
                        "interface_sha256": T.INTERFACE,
                        "prior_freeze_sha256": REFERENCE / "terminal/input-freeze.json",
                        "gate_sha256": REFERENCE / "missing-evidence-sensitivity-freeze.json"}.items():
        assert frozen[field] == P.file_hash(file), file
    return frozen


def send(out, dest):
    frozen = checked(out, dest)
    rows, previous, records, interface = materials(out)
    ids = [iid for iid, row in frozen["inputs"].items() if not row["reuse"]]

    def evaluate(client, iid):
        prompt, eligible = render(iid, rows, previous, records, interface)
        expected = frozen["inputs"][iid]
        assert R.digest(prompt) == expected["sha256"] and len(eligible) == expected["width"]
        return H["decode"](iid, client.once(iid, "final", prompt, expected["estimate"]), eligible)

    if ids:
        P.generate(dest, "final", frozen["output_cap"], frozen["new_reserve"] * 11 // 10, ids, evaluate)
    else:
        (dest / "final.jsonl").touch()
        R.freeze_json(dest / "final-freeze.json", {"tasks": 0, "rows_sha256": P.file_hash(dest / "final.jsonl")})


def score(out, dest):
    frozen = checked(out, dest)
    cached, baseline = originals()
    rows, previous, records, interface = materials(out)
    fresh = X.frozen_rows(dest, "final")
    events = R.read_jsonl(dest / "requests.jsonl", "request_id")
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert set(fresh) == {iid for iid, item in frozen["inputs"].items() if not item["reuse"]}
    totals, cases = Counter(), []
    for iid, item in frozen["inputs"].items():
        prompt, allowed = render(iid, rows, previous, records, interface)
        assert R.digest(prompt) == item["sha256"] and len(allowed) == item["width"]
        truth = set(map(tuple, gold[iid]["targets"]))
        if item["reuse"]:
            result = cached[iid][item["sha256"]]
        else:
            result = fresh[iid]
            event = events[result["request_id"]]
            assert event["iid"] == iid and event["prompt_sha256"] == item["sha256"]
            assert H["decode"](iid, event, allowed) == result
        chosen = [tuple(loc) for loc in result["locations"] if loc is not None]
        assert len(chosen) == len(set(chosen)) == result["valid"] <= 10
        assert set(chosen) <= {tuple(loc) for loc in allowed.values()}
        hits = truth & set(chosen)
        old = truth & {tuple(loc) for loc in baseline[iid]["locations"] if loc is not None}
        totals.update(tasks=1, gold=len(truth), hit=len(hits), baseline=len(old), added=len(hits-old),
                      lost=len(old-hits), up=len(hits)>len(old), down=len(hits)<len(old),
                      complete=result["valid"]==10, valid_slots=result["valid"], terminal_tokens=result["tokens"],
                      failed=result["status"]!="ok")
        cases.append({"iid": iid, "hits": sorted(hits), "previous": sorted(old), "reused": item["reuse"]})
    assert (totals["gold"], totals["baseline"], totals["tasks"]) == (321, 205, 299)
    disagreement = totals["up"] + totals["down"]
    p = min(1, 2*sum(math.comb(disagreement, n) for n in range(min(totals["up"], totals["down"]) + 1)) / 2**disagreement)
    plan_tokens = sum(row["tokens"] for row in X.frozen_rows(PRIOR, "plan").values())
    report = dict(totals) | {"arm": ARM, "plan_tokens": plan_tokens, "s3_tokens": plan_tokens+totals["terminal_tokens"],
        "new_requests": len(events), "new_tokens": sum((event.get("prompt_tokens") or 0) +
        (event.get("completion_tokens") or 0) for event in events.values()), "reused": frozen["reuse"],
        "recall_at_10": totals["hit"]/321, "sign_test_two_sided": p, "ties": 299-disagreement,
        "calls_per_task": 3, "max_candidates": 26, "issue_executions": 0, "model": S.MODEL}
    R.freeze_json(dest / "summary.json", {"summary": report, "cases": cases})
    print(json.dumps(report, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "send", "score"))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    {"prepare": prepare, "send": send, "score": score}[args.stage](args.out, args.out / "terminal")


if __name__ == "__main__":
    main()
