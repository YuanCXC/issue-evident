"""Score experiment 199 with the validated string-ID output interface."""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import statistics
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "s199", ROOT / "scripts/2026-12-07-s3-source-grounded-plan.py"
)
G = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(G)
X, P, F, R189, S125 = G.X, G.P, G.F, G.R189, G.S125
BASE = R189.RUNS / "199-s3-source-grounded-plan/20261207-skeleton-plan"
INTERFACE = R189.RUNS / "168-s3-string-ids/20261203T143256-pilot/interface.json"
PILOT_SIZE, SEED = 12, 20261207199
SLOTS = 10


def materials():
    manifest, _, _, source = G.checked(BASE)
    plans = X.frozen_rows(BASE, "plan")
    interface = P.read_json(INTERFACE)
    assert interface["required_distinct_ids"] == SLOTS
    assert interface["request_config"]["model"] == S125.MODEL == "Qwen/Qwen3-8B"
    assert interface["request_config"]["system"] == S125.SYSTEM
    return manifest["ids"], plans, source, interface


def render(iid, case, table, interface):
    local = R189.read_packet("local", iid)
    assert local["snapshot_id"] == case["snapshot_id"]
    candidates = []
    for n, index in enumerate(table, 1):
        card = case["library"][index]
        rows = F.block_rows(card)
        path, qname = card["key"]
        candidates.append({"id": "LOC_" + R189.letter_id(n), "path": path, "qname": qname,
                           "lines": [line for line, _ in rows], "source": "\n".join(text for _, text in rows)})
    allowed = {c["id"]: [c["path"], c["qname"]] for c in candidates}
    assert len(allowed) == len({tuple(k) for k in allowed.values()}) in (25, 26)
    random.Random("198-source-final-" + iid).shuffle(candidates)
    prompt = interface["instruction"] + R189.encode_json({"issue": local["issue"], "candidates": candidates})
    return prompt, allowed


def prepare(out):
    ids, plans, sources, interface = materials()
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    budget = {}
    cap = interface["request_config"]["max_tokens"]
    for iid in ids:
        case = P.source_case(iid, sources)
        prompt, choices = render(iid, case, plans[iid]["chosen"]["keep"], interface)
        budget[iid] = {"estimate": meter.prompt(prompt), "sha256": R189.digest(prompt), "width": len(choices)}
    costs = [row["estimate"] for row in budget.values()]
    assert max(costs) < 22000
    info = {"model": S125.MODEL, "ids": ids, "pilot_ids": sorted(random.Random(SEED).sample(ids, PILOT_SIZE)),
            "script_sha256": P.file_hash(Path(__file__)), "plan_sha256": P.file_hash(BASE / "plan.jsonl"),
            "interface_sha256": P.file_hash(INTERFACE), "output_cap": cap, "budget": budget,
            "reserve": sum(costs) + cap*len(ids), "prompt_median": statistics.median(costs),
            "prompt_max": max(costs), "issue_executions": 0}
    R189.freeze_json(out / "input-freeze.json", info)
    print(json.dumps({k: v for k, v in info.items() if k not in ("ids","budget")}, indent=2), flush=True)


def load_freeze(out):
    frozen = P.read_json(out / "input-freeze.json")
    assert frozen["script_sha256"] == P.file_hash(Path(__file__))
    assert frozen["plan_sha256"] == P.file_hash(BASE / "plan.jsonl")
    assert frozen["interface_sha256"] == P.file_hash(INTERFACE)
    assert frozen["model"] == S125.MODEL
    return frozen


def generate(out, pilot):
    ids, plans, sources, interface = materials()
    frozen = load_freeze(out)
    assert ids == frozen["ids"]
    pilot_ids = set(frozen["pilot_ids"])
    if pilot:
        selected = frozen["pilot_ids"]
        directory = out / "pilot"
    else:
        validation = P.read_json(out / "pilot" / "protocol.json")
        assert validation["complete"] >= 10
        pilot_rows = X.frozen_rows(out / "pilot", "final")
        assert pilot_rows.keys() == pilot_ids
        selected = [iid for iid in ids if iid not in pilot_ids]
        directory = out / "main"
    directory.mkdir(parents=True, exist_ok=True)
    cap = frozen["output_cap"]
    reserve = sum(frozen["budget"][iid]["estimate"] + cap for iid in selected)

    def evaluate(client, iid):
        case = P.source_case(iid, sources)
        prompt, allowed = render(iid, case, plans[iid]["chosen"]["keep"], interface)
        row = frozen["budget"][iid]
        assert R189.digest(prompt) == row["sha256"] and len(allowed) == row["width"]
        event = client.once(iid, "final", prompt, row["estimate"])
        result, submitted, errors = R189.S168.decode(event.get("text", ""), set(allowed))
        return {"iid": iid, "locations": [allowed.get(item) for item in result], "returned": submitted,
                "errors": errors, "valid": sum(item is not None for item in result),
                "request_id": event["request_id"], "status": event["status"],
                "tokens": (event.get("prompt_tokens") or 0)+(event.get("completion_tokens") or 0)}

    P.generate(directory, "final", cap, reserve*11//10, selected, evaluate)
    if pilot:
        rows = X.frozen_rows(directory, "final")
        health = {"tasks": len(rows), "complete": sum(row["status"]=="ok" and row["valid"]==10
                                                      for row in rows.values()),
                  "tokens": sum(row["tokens"] for row in rows.values()),
                  "errors": {iid:row["errors"] for iid,row in rows.items() if row["errors"]}}
        R189.freeze_json(directory / "protocol.json", health)
        print(json.dumps(health, indent=2), flush=True)


def score(out):
    frozen = load_freeze(out)
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    baseline = R189.read_jsonl(P.S196 / "rows.jsonl")
    pilot, main = (X.frozen_rows(out / stage, "final") for stage in ("pilot","main"))
    assert set(pilot).isdisjoint(main)
    rows = pilot | main
    assert set(frozen["ids"]) == rows.keys() == gold.keys() == baseline.keys()
    counts = Counter()
    details = []
    for iid, row in sorted(rows.items()):
        truth = set(map(tuple,gold[iid]["targets"]))
        hit = truth & {tuple(loc) for loc in row["locations"] if loc is not None}
        prior = truth & set(map(tuple,baseline[iid]["final"]))
        rules = truth & set(map(tuple,baseline[iid]["rules"]))
        counts.update(gold=len(truth), hits=len(hit), prior=len(prior), rules=len(rules),
                      complete=row["valid"]==10, valid_slots=row["valid"],
                      new_vs_prior=len(hit-prior), lost_vs_prior=len(prior-hit),
                      up_vs_rules=len(hit)>len(rules), down_vs_rules=len(hit)<len(rules),
                      final_tokens=row["tokens"], non_ok=row["status"]!="ok")
        details.append({"iid":iid,"hits":sorted(hit),"prior":sorted(prior),"rules":sorted(rules),
                        "new_vs_prior":sorted(hit-prior),"lost_vs_prior":sorted(prior-hit)})
    assert (counts["gold"],counts["prior"],counts["rules"])==(321,196,169)
    original_requests=R189.read_jsonl(BASE/"requests.jsonl","request_id")
    original_started=R189.read_jsonl(BASE/"started.jsonl","request_id")
    stopped=[row for row in original_requests.values() if row["stage"]=="final"]
    replans=X.frozen_rows(BASE,"plan")
    result=dict(counts)|{"tasks":len(rows), "relative_gain":counts["hits"]/169-1,
                          "plan_tokens":sum(r["tokens"] for r in replans.values()),
                          "recall_at_10":counts["hits"]/321,"full_calls_per_task":3,
                          "max_terminal_functions":26,"pilot_reused":len(pilot),
                          "model":S125.MODEL,"output_fills":0,"issue_executions":0,
                          "aborted_interface_responses":len(stopped),
                          "aborted_interface_length":sum(r.get("finish_reason")=="length" for r in stopped),
                          "aborted_interface_tokens":sum((r.get("prompt_tokens") or 0)+(r.get("completion_tokens") or 0) for r in stopped),
                          "aborted_interface_unknown":len(original_started.keys()-original_requests.keys())}
    R189.freeze_json(out / "summary.json",{"summary":result,"cases":details})
    print(json.dumps(result,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare","pilot","run","score"))
    parser.add_argument("--out", type=Path, required=True)
    args=parser.parse_args()
    F.memguard.watch(X.RAM_MIB)
    if args.stage=="prepare":
        prepare(args.out)
    elif args.stage in ("pilot","run"):
        generate(args.out, pilot=args.stage=="pilot")
    else:
        score(args.out)


if __name__=="__main__":
    main()
