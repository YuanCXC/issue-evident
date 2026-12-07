"""Run the unchanged terminal interface only on changed scope-backoff prompts."""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
import runpy


W = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-scope-backoff-replay.py")))
E, X, P, F, R, S, PRIOR = (W[key] for key in ("E", "X", "P", "F", "R", "S", "PRIOR"))
B = E["load"]("terminal200", "2026-12-07-s3-evidence-queries-terminal.py")
T = B.T
ANCHOR = PRIOR / "terminal-new_evidence"


def prior_outputs():
    freeze = B.checked(PRIOR, ANCHOR, "new_evidence")
    _, reused = B.reference_outputs()
    rows = {iid: reused[iid] for iid, item in freeze["inputs"].items() if item["reused"]}
    for phase in ("pilot", "main"):
        segment = X.frozen_rows(ANCHOR / phase, "final")
        requests = R.read_jsonl(ANCHOR / phase / "requests.jsonl", "request_id")
        assert rows.keys().isdisjoint(segment)
        for iid, row in segment.items():
            event = requests[row["request_id"]]
            assert event["iid"] == iid and event["prompt_sha256"] == freeze["inputs"][iid]["sha256"]
        rows.update(segment)
    assert rows.keys() == set(freeze["ids"])
    return freeze, rows


def materials(out):
    return (X.frozen_rows(out, "rows"), X.frozen_rows(PRIOR, "execution"),
            R.read_jsonl(P.SOURCE / "rows.jsonl"), P.read_json(T.INTERFACE))


def render(iid, rows, original, records, interface):
    case = P.source_case(iid, records)
    case["library"].extend(original[iid]["extra"])
    return T.render(iid, case, rows[iid]["tables"]["paired"], interface)


def prepare(out, destination):
    rows, original, records, interface = materials(out)
    old, _ = prior_outputs()
    configured = interface["request_config"]
    assert configured["model"] == S.MODEL == "Qwen/Qwen3-8B" and configured["system"] == S.SYSTEM
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    inputs = {}
    for iid in sorted(rows):
        prompt, eligible = render(iid, rows, original, records, interface)
        digest = R.digest(prompt)
        inputs[iid] = {"estimate": meter.prompt(prompt), "sha256": digest,
                       "width": len(eligible), "same": digest == old["inputs"][iid]["sha256"]}
    changed = [iid for iid, item in inputs.items() if not item["same"]]
    cap = configured["max_tokens"]
    assert len(inputs) == 299 and max(row["estimate"] for row in inputs.values()) < 22000
    freeze = {"tasks": len(inputs), "reuse": len(inputs) - len(changed), "send": len(changed),
              "model": S.MODEL, "new_reserve": sum(inputs[iid]["estimate"] + cap for iid in changed),
              "full_reserve": sum(row["estimate"] + cap for row in inputs.values()), "cap": cap,
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "script_sha256": P.file_hash(Path(__file__)),
              "interface_sha256": P.file_hash(T.INTERFACE),
              "prior_input_sha256": P.file_hash(ANCHOR / "input-freeze.json"), "inputs": inputs}
    R.freeze_json(destination / "input-freeze.json", freeze)
    print(json.dumps({k: v for k, v in freeze.items() if k != "inputs"}, indent=2), flush=True)


def checked(out, destination):
    frozen = P.read_json(destination / "input-freeze.json")
    assert frozen["model"] == S.MODEL == "Qwen/Qwen3-8B"
    for field, file in {"rows_sha256": out / "rows.jsonl", "script_sha256": Path(__file__),
                        "interface_sha256": T.INTERFACE, "prior_input_sha256": ANCHOR / "input-freeze.json"}.items():
        assert frozen[field] == P.file_hash(file), file
    return frozen


def decode(iid, event, eligible):
    decisions, returned, errors = R.S168.decode(event.get("text", ""), set(eligible))
    positions = [eligible.get(item) for item in decisions]
    return {"iid": iid, "locations": positions, "returned": returned, "errors": errors,
            "valid": sum(value is not None for value in positions), "request_id": event["request_id"],
            "status": event["status"], "tokens": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}


def terminal(out, destination):
    frozen = checked(out, destination)
    rows, original, records, interface = materials(out)
    ids = [iid for iid, row in frozen["inputs"].items() if not row["same"]]

    def evaluate(client, iid):
        prompt, eligible = render(iid, rows, original, records, interface)
        expected = frozen["inputs"][iid]
        assert R.digest(prompt) == expected["sha256"] and len(eligible) == expected["width"]
        event = client.once(iid, "final", prompt, expected["estimate"])
        return decode(iid, event, eligible)

    P.generate(destination, "final", frozen["cap"], frozen["new_reserve"] * 11 // 10, ids, evaluate)


def score(out, destination):
    frozen = checked(out, destination)
    old, previous = prior_outputs()
    rows, original, records, interface = materials(out)
    sent = X.frozen_rows(destination, "final")
    events = R.read_jsonl(destination / "requests.jsonl", "request_id")
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert set(sent) == {iid for iid, item in frozen["inputs"].items() if not item["same"]}
    counts, detail = Counter(), []
    for iid, item in frozen["inputs"].items():
        prompt, valid = render(iid, rows, original, records, interface)
        assert R.digest(prompt) == item["sha256"] and len(valid) == item["width"]
        if item["same"]:
            result = previous[iid]
            assert item["sha256"] == old["inputs"][iid]["sha256"]
        else:
            result = sent[iid]
            request = events[result["request_id"]]
            assert request["iid"] == iid and request["prompt_sha256"] == item["sha256"]
            assert decode(iid, request, valid) == result
        truth = {tuple(loc) for loc in gold[iid]["targets"]}
        selected = [tuple(key) for key in result["locations"] if key is not None]
        assert len(selected) == len(set(selected)) == result["valid"] <= 10
        assert set(selected) <= {tuple(key) for key in valid.values()}
        found = set(selected) & truth
        prior = truth & {tuple(loc) for loc in previous[iid]["locations"] if loc is not None}
        counts.update(tasks=1, gold=len(truth), hit=len(found), old_hit=len(prior), added=len(found-prior),
                      removed=len(prior-found), up=len(found)>len(prior), down=len(found)<len(prior),
                      full=result["valid"]==10, valid=result["valid"], tokens=result["tokens"], failures=result["status"]!="ok")
        detail.append({"iid": iid, "hits": sorted(found), "prior": sorted(prior), "reused": item["same"]})
    assert (counts["tasks"], counts["gold"], counts["old_hit"]) == (299, 321, 204)
    diff = counts["up"] + counts["down"]
    paired = min(1, 2 * sum(math.comb(diff, n) for n in range(min(counts["up"], counts["down"]) + 1)) / 2 ** diff)
    planning = sum(row["tokens"] for row in X.frozen_rows(PRIOR, "plan").values())
    meta = dict(counts) | {"plan_tokens": planning, "s3_tokens": planning + counts["tokens"],
                           "new_requests": len(events), "new_tokens": sum((e.get("prompt_tokens") or 0) +
                           (e.get("completion_tokens") or 0) for e in events.values()), "reused": frozen["reuse"],
                           "sign_test_two_sided": paired, "ties": 299-diff, "recall_at_10": counts["hit"] / 321,
                           "relative_to_169_rule": counts["hit"]/169-1, "calls_per_task": 3, "issue_executions": 0}
    R.freeze_json(destination / "summary.json", {"summary": meta, "cases": detail})
    print(json.dumps(meta, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "terminal", "score"))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    destination = args.out / "terminal"
    {"prepare": prepare, "terminal": terminal, "score": score}[args.stage](args.out, destination)


if __name__ == "__main__":
    main()
