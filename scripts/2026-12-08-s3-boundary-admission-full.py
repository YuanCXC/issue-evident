"""Extend the frozen 210 grounded call-site comparison to the 299-task corpus."""

from __future__ import annotations

import argparse
import gc
import json
import math
import runpy
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve()
GUIDED = HERE.with_name("2026-12-08-s3-grounded-boundaries.py")
G = runpy.run_path(str(GUIDED))
M, P, F, R, S, X = (G[name] for name in ("M", "P", "F", "R", "S", "X"))
H, T, REFERENCE = (M[name] for name in ("H", "T", "REFERENCE"))
PILOT = R.RUNS / "210-s3-boundary-admission/20261208-boundary-pilot"
EXPERIMENT = "211-s3-boundary-admission-full"
ARMS = ("A", "B")


def hashes():
    files = {
        "runner": HERE,
        "guided_runner": GUIDED,
        "reference_rows": REFERENCE / "rows.jsonl",
        "reference_terminal": REFERENCE / "terminal/input-freeze.json",
        "plans_used_by_reference": H["PRIOR"] / "execution.jsonl",
        "pilot_menu": PILOT / "grounded/catalogue.jsonl",
        "pilot_replayed_tables": PILOT / "name-replay/rows.jsonl",
        "pilot_plans": PILOT / "grounded/requests.jsonl",
        "pilot_terminal": PILOT / "grounded/terminal/requests.jsonl",
    }
    return {name: P.file_hash(path) for name, path in files.items()}


def reference_keys(iid, records, rows, execution):
    case = P.source_case(iid, records)
    case["library"].extend(execution[iid]["extra"])
    return [case["library"][n]["key"] for n in rows[iid]["tables"]["no_conflict"]]


def plan_packet(iid, sites, original):
    material, anchors = M["previous_material"](iid, original)
    symbols = {item["id"]: [item["path"], item["symbol"]] for item in material["source_skeletons"]}
    choices = {}
    for n, site in enumerate(sites, 1):
        caller, callee = f"C{100+2*n}", f"C{101+2*n}"
        symbols[caller], symbols[callee] = site["caller"], site["callee"]
        choices["EDGE_" + R.letter_id(n)] = {**site, "caller_id": caller, "callee_id": callee}
    material["source_boundaries"] = [
        {"site": key, **{name: value for name, value in site.items() if name not in ("caller_id", "callee_id")}}
        for key, site in choices.items()
    ]
    return {"prompt": G["PLAN"] + R.encode_json(material), "anchors": anchors, "sites": choices,
            "symbols": symbols, "issue": material["issue"]}


def prior_plans():
    guided = PILOT / "grounded"
    _, inputs = M["checked"](guided)
    plans = X.frozen_rows(guided, "plan")
    events = R.read_jsonl(guided / "requests.jsonl", "request_id")
    assert plans.keys() == inputs.keys()
    saved = {}
    for iid, row in plans.items():
        event = events[row["request_id"]]
        assert event["iid"] == iid and event["stage"] == "plan"
        assert event["prompt_sha256"] == inputs[iid]["prompt_sha256"]
        if event["status"] == "ok" and event.get("finish_reason") == "stop":
            saved[iid] = event
    return saved


def prepare(out):
    pilot, _ = M["checked"](PILOT)
    original, records = M["base_inputs"]()
    old_rows, execution, _, _ = H["materials"](REFERENCE)
    assert original.keys() == old_rows.keys() == execution.keys() == records.keys()
    assert len(original) == 299 and S.MODEL == "Qwen/Qwen3-8B"
    protocol = {"experiment": EXPERIMENT, "model": S.MODEL, "tasks": sorted(original),
                "pilot_tasks": pilot["ids"], "inputs_sha256": hashes(), "issue_executions": 0}
    R.freeze_json(out / "protocol.json", protocol)
    previous = X.frozen_rows(PILOT / "name-replay", "rows")
    pilot_menu = R.read_jsonl(PILOT / "grounded/catalogue.jsonl")
    pilot_guide = P.read_json(PILOT / "grounded/guide-freeze.json")
    assert P.file_hash(PILOT / "grounded/catalogue.jsonl") == pilot_guide["catalogue_sha256"]
    assert set(pilot["ids"]) == previous.keys() == pilot_menu.keys()

    path = out / "catalogue.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= original.keys()
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((i for i in protocol["tasks"] if i not in done), len(done) + 1):
            present = reference_keys(iid, records, old_rows, execution)
            reused = iid in previous and set(map(tuple, present)) == set(map(tuple, previous[iid]["base"]))
            if reused:
                sites, count = (pilot_menu[iid][key] for key in ("sites", "potential"))
            else:
                material, _ = M["previous_material"](iid, original)
                sites, count = G["catalogue"](db, iid, records, {"base": present}, material["issue"])
            S.append(path, {"iid": iid, "sites": sites, "potential": count, "reused_catalogue": reused})
            gc.collect()
            M["announce"]("catalogue", n, len(original), start, iid)

    loaded = R.read_jsonl(path)
    assert loaded.keys() == original.keys()
    ids = sorted(iid for iid, row in loaded.items() if row["sites"])
    R.freeze_json(out / "manifest.json", pilot | {"experiment": EXPERIMENT, "ids": ids, "cue_sample": None,
                                                "subrun": "full-grounded-call-sites"})
    input_path = out / "inputs.jsonl"
    input_path.touch(exist_ok=True)
    prepared = R.read_jsonl(input_path)
    assert prepared.keys() <= set(ids)
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    for iid in ids:
        if iid in prepared:
            assert R.digest(F.read_case(out, iid, prepared)["prompt"]) == prepared[iid]["prompt_sha256"]
            continue
        packet = plan_packet(iid, loaded[iid]["sites"], original)
        prompt = packet["prompt"]
        estimate = meter.prompt(prompt)
        assert estimate < 22000
        file = out / "packets" / f"{iid}.json.gz"
        R.write_packet(file, packet)
        S.append(input_path, {"iid": iid, "packet_sha256": P.file_hash(file),
                              "prompt_sha256": R.digest(prompt), "estimate": estimate})
    inputs = R.read_jsonl(input_path)
    assert inputs.keys() == set(ids)
    seed = prior_plans()
    reused = {iid: seed[iid]["request_id"] for iid in ids
              if iid in seed and seed[iid]["prompt_sha256"] == inputs[iid]["prompt_sha256"]}
    reserve = sum(inputs[iid]["estimate"] + M["PLAN_CAP"] for iid in ids if iid not in reused)
    R.freeze_json(out / "inputs-freeze.json", {"rows_sha256": P.file_hash(input_path), "tasks": len(ids)})
    result = {"catalogue_sha256": P.file_hash(path), "eligible": len(ids),
              "eligible_outside_pilot": len(set(ids) - set(pilot["ids"])),
              "potential": sum(row["potential"] for row in loaded.values()),
              "shown": sum(len(row["sites"]) for row in loaded.values()),
              "reused_catalogues": sum(row["reused_catalogue"] for row in loaded.values()),
              "planned_reuse": reused, "new_planning_calls": len(ids) - len(reused), "new_planning_reserve": reserve}
    R.freeze_json(out / "catalogue-freeze.json", result)
    print(json.dumps(result, indent=2), flush=True)


def checked(out):
    protocol = P.read_json(out / "protocol.json")
    assert protocol["experiment"] == EXPERIMENT and protocol["inputs_sha256"] == hashes()
    assert protocol["model"] == S.MODEL == "Qwen/Qwen3-8B"
    guide = P.read_json(out / "catalogue-freeze.json")
    assert guide["catalogue_sha256"] == P.file_hash(out / "catalogue.jsonl")
    manifest, inputs = M["checked"](out)
    assert manifest["experiment"] == EXPERIMENT and len(inputs) == guide["eligible"]
    return protocol, guide, inputs


def plan(out):
    _, guide, inputs = checked(out)
    previous = prior_plans()
    requests = R.read_jsonl(out / "requests.jsonl")
    plans = R.read_jsonl(out / "plan.jsonl")
    for iid, request_id in guide["planned_reuse"].items():
        event = previous[iid]
        assert event["request_id"] == request_id and event["prompt_sha256"] == inputs[iid]["prompt_sha256"]
        if iid in requests:
            assert requests[iid] == event
        else:
            S.append(out / "requests.jsonl", event)
        row = G["decode"](iid, event, F.read_case(out, iid, inputs))
        if iid in plans:
            assert row == plans[iid]
        else:
            S.append(out / "plan.jsonl", row)
    if inputs:
        M["plan"](out)
    else:
        path = out / "plan.jsonl"
        path.touch(exist_ok=True)
        R.freeze_json(out / "plan-freeze.json", {"rows_sha256": P.file_hash(path), "tasks": 0})


def reuse_terminals():
    cached, baseline = M["archived_terminal"]()
    source = PILOT / "grounded"
    rows = X.frozen_rows(source, "rows")
    replies = X.frozen_rows(source / "terminal", "final")
    events = R.read_jsonl(source / "terminal/requests.jsonl", "request_id")
    for key, row in replies.items():
        iid = key.rsplit(".", 1)[0]
        packet, entry = M["terminal_packet"](source, rows, key)
        event = events[row["request_id"]]
        assert event["iid"] == key and event["prompt_sha256"] == entry["sha256"]
        assert H["H"]["decode"](key, event, packet["eligible"]) == row
        if event["status"] == "ok" and event.get("finish_reason") == "stop":
            cached[iid].setdefault(entry["sha256"], row)
    return cached, baseline


def compile_tables(out):
    checked(out)
    (out / "rows.jsonl").touch(exist_ok=True)
    M["compile"].__globals__["archived_terminal"] = reuse_terminals
    M["compile"](out)


def terminal(out):
    checked(out)
    M["terminal"](out)


def final_for(iid, arm, out, rows, latest, events, cached):
    packet, entry = M["terminal_packet"](out, rows, f"{iid}.{arm}")
    if entry["reuse"]:
        return cached[iid][entry["sha256"]]
    source_arm = "A" if rows[iid]["arms"]["A"]["sha256"] == entry["sha256"] else arm
    key = f"{iid}.{source_arm}"
    row = latest[key]
    event = events[row["request_id"]]
    assert event["iid"] == key and event["prompt_sha256"] == entry["sha256"]
    assert H["H"]["decode"](key, event, packet["eligible"]) == row
    return row


def usage(events):
    inputs = sum(event.get("prompt_tokens") or 0 for event in events)
    outputs = sum(event.get("completion_tokens") or 0 for event in events)
    return {"requests": len(events), "input": inputs, "output": outputs, "total": inputs + outputs,
            "status": dict(sorted(Counter(event["status"] for event in events).items())),
            "finish": dict(sorted(Counter(event.get("finish_reason") or "none" for event in events).items()))}


def aggregate(cases):
    metrics = Counter(tasks=len(cases))
    for case in cases:
        metrics.update(gold=case["gold"], eligible=case["eligible"], changed_table=case["changed_table"])
        for arm in ("ref", *ARMS):
            row = case["arms"][arm]
            metrics.update({f"{arm}_coverage": len(row["covered"]), f"{arm}_hit": len(row["hits"]),
                            f"{arm}_complete": row["valid"] == 10, f"{arm}_tokens": row["s3_tokens"]})
        for first, second in (("B", "A"), ("B", "ref"), ("A", "ref")):
            for field in ("covered", "hits"):
                after = set(map(tuple, case["arms"][first][field]))
                before = set(map(tuple, case["arms"][second][field]))
                prefix = f"{first}_vs_{second}_{field}"
                metrics.update({prefix + "_added": len(after - before), prefix + "_lost": len(before - after),
                                prefix + "_up": len(after) > len(before), prefix + "_down": len(before) > len(after)})
    up, down = (metrics[f"B_vs_A_hits_{name}"] for name in ("up", "down"))
    p = min(1, 2 * sum(math.comb(up + down, i) for i in range(min(up, down) + 1)) / 2 ** (up + down))
    return dict(metrics) | {"B_vs_A_hits_tied": len(cases) - up - down, "B_vs_A_sign_p": p}


def score(out):
    protocol, preflight, inputs = checked(out)
    compiled = X.frozen_rows(out, "rows")
    plans = X.frozen_rows(out, "plan")
    plan_events = R.read_jsonl(out / "requests.jsonl")
    assert compiled.keys() == plans.keys() == inputs.keys() == plan_events.keys()
    frozen = P.read_json(out / "rows-freeze.json")
    assert frozen["plan_sha256"] == P.file_hash(out / "plan.jsonl")
    term = out / "terminal"
    latest = X.frozen_rows(term, "final") if frozen["requests"] else {}
    events = R.read_jsonl(term / "requests.jsonl", "request_id")
    assert latest.keys() == set(frozen["requests"]) and len(events) == len(latest)
    cached, baseline = reuse_terminals()
    old_rows, execution, records, _ = H["materials"](REFERENCE)
    old_plans = X.frozen_rows(H["PRIOR"], "plan")
    R.freeze_json(out / "scoring-freeze.json", {
        "catalogue": preflight["catalogue_sha256"], "compiled": frozen["rows_sha256"],
        "plans": frozen["plan_sha256"], "terminal": P.file_hash(term / "final.jsonl") if latest else None,
        "plan_requests": P.file_hash(out / "requests.jsonl") if plan_events else None,
        "terminal_requests": P.file_hash(term / "requests.jsonl") if events else None,
    })
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert gold.keys() == baseline.keys() == set(protocol["tasks"])
    assert sum(len(row["targets"]) for row in gold.values()) == 321
    path = out / "scored.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= gold.keys()

    def result(keys, reply, plan_tokens, targets):
        chosen = [tuple(key) for key in reply["locations"] if key is not None]
        scope = set(map(tuple, keys))
        assert len(scope) == len(keys) and set(chosen) <= scope
        assert len(chosen) == len(set(chosen)) == reply["valid"] <= 10
        return {"covered": sorted(scope & targets), "hits": sorted(set(chosen) & targets),
                "valid": reply["valid"], "status": reply["status"], "width": len(scope),
                "s3_tokens": plan_tokens + reply["tokens"], "terminal_request_id": reply["request_id"]}

    start = time.monotonic()
    for n, iid in enumerate((key for key in protocol["tasks"] if key not in done), len(done) + 1):
        targets = set(map(tuple, gold[iid]["targets"]))
        core = reference_keys(iid, records, old_rows, execution)
        ref = result(core, baseline[iid], old_plans[iid]["tokens"], targets)
        row = {"iid": iid, "gold": len(targets), "eligible": iid in compiled,
               "changed_table": False, "arms": {"ref": ref, "A": ref, "B": ref}}
        if iid in compiled:
            chosen = compiled[iid]["arms"]
            row["changed_table"] = chosen["A"]["keys"] != chosen["B"]["keys"]
            for arm in ARMS:
                reply = final_for(iid, arm, out, compiled, latest, events, cached)
                row["arms"][arm] = result(chosen[arm]["keys"], reply, plans[iid]["tokens"], targets)
        S.append(path, row)
        M["announce"]("score", n, len(gold), start, iid)
    cases = list(R.read_jsonl(path).values())
    earlier = set(protocol["pilot_tasks"])
    groups = {"full": cases, "outside_pilot": [row for row in cases if row["iid"] not in earlier],
              "eligible": [row for row in cases if row["eligible"]],
              "eligible_outside_pilot": [row for row in cases if row["eligible"] and row["iid"] not in earlier]}
    totals = {name: aggregate(items) for name, items in groups.items()}
    assert (totals["full"]["tasks"], totals["full"]["gold"], totals["full"]["ref_hit"]) == (299, 321, 206)
    assert totals["full"]["changed_table"] == frozen["changed_tables"]
    statuses = Counter(item["result"] for row in compiled.values() for item in row["findings"])
    placements = Counter(item["placement"] for row in compiled.values() for item in row["findings"] if "placement" in item)
    report = {"model": S.MODEL, "scores": totals, "static_checks": dict(sorted(statuses.items())),
              "placements": dict(sorted(placements.items())), "decisive_cases": frozen["decisive"],
              "site_choices": sum(row.get("site_choices", 0) for row in plans.values()),
              "valid_site_ids": sum(row.get("valid_site_ids", 0) for row in plans.values()),
              "accepted_checks": sum(len(row["boundaries"]) for row in plans.values()),
              "reused_plans": len(preflight["planned_reuse"]),
              "new_plans": usage([event for iid, event in plan_events.items() if iid not in preflight["planned_reuse"]]),
              "new_terminal": usage(list(events.values())), "scored_sha256": P.file_hash(path),
              "calls_per_arm": 3, "issue_executions": 0}
    R.freeze_json(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    stages = {"prepare": prepare, "plan": plan, "compile": compile_tables, "terminal": terminal, "score": score}
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=stages)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    M["plan"].__globals__["decode_plan"] = G["decode"]
    stages[args.stage](args.out)


if __name__ == "__main__":
    main()
