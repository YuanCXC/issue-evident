"""Run frozen behavior lookup plans before selecting the function shortlist."""
from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from itertools import chain
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "candidate_filter", ROOT / "scripts/2026-12-06-s3-qwen-candidate-filter.py"
)
F = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(F)
R189, S125, R165 = F.R189, F.S125, F.R165
SOURCE = F.CHECKED
S196 = R189.RUNS / "196-s3-anchored-conditional-review/20261206-review"
EXPERIMENT = "197-s3-plan-before-candidate-cut"
WIDTHS = {"rebuild": 20, "keep": 26}
PLAN_OUTPUT, FINAL_OUTPUT = 64, 192
RAM_MIB = 1200


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_case(iid, records):
    return F.read_case(SOURCE, iid, records)


def card_tables(case, probe):
    original = case["fallback"]
    library = case["library"]
    original_keys = {tuple(library[index]["key"]) for index in original}
    assert len(original) == len(original_keys) and 19 <= len(original) <= 20
    # The packed plan contains at most one excerpt for each function. One of its
    # excerpts can be an alternate view of an original function.
    by_function = {}
    for index in chain(probe["cards"], original, range(len(case["bound"]))):
        by_function.setdefault(tuple(library[index]["key"]), index)
        if len(by_function) == WIDTHS["rebuild"]:
            break
    rebuild = list(by_function.values())

    extra = {}
    for index in chain(probe["cards"], range(len(case["bound"]))):
        identity = tuple(library[index]["key"])
        if identity not in original_keys:
            extra.setdefault(identity, index)
            if len(extra) == WIDTHS["keep"] - WIDTHS["rebuild"]:
                break
    keep = [*original, *extra.values()]
    assert len(rebuild) == WIDTHS["rebuild"] and len(extra) == 6
    return {"rebuild": rebuild, "keep": keep}


def prepare(out):
    indexed = R189.read_jsonl(SOURCE / "rows.jsonl")
    assert len(indexed) == 299 and S125.MODEL == "Qwen/Qwen3-8B"
    manifest = {
        "experiment": EXPERIMENT, "model": S125.MODEL, "ids": sorted(indexed),
        "source_sha256": file_hash(SOURCE / "rows.jsonl"), "script_sha256": file_hash(Path(__file__)),
        "widths": WIDTHS, "plan_output": PLAN_OUTPUT, "final_output": FINAL_OUTPUT,
        "output_size": 10, "gold_used_for_planning": False, "issue_executions": 0,
        "terminal_selection": "Prefer the highest coverage above 217 with improvement over its equal-width default; break ties by smaller width",
    }
    R189.freeze_json(out / "manifest.json", manifest)
    rows = []
    for iid in manifest["ids"]:
        case = source_case(iid, indexed)
        assert R189.digest(case["plan_prompt"]) == case["plan_sha256"]
        assert 4 <= len(case["options"]) <= 6
        default = [item["id"] for item in case["options"][:3]]
        default_plan = next(p for p in case["plans"] if p["options"] == default)
        tables = card_tables(case, default_plan["arms"]["behavior"])
        rows.append({"iid": iid, "options": len(case["options"]), "bound": len(case["bound"]),
                     "plan_input": case["plan_input"], "plan_sha256": case["plan_sha256"],
                     "widths": {mode: len(cards) for mode, cards in tables.items()}})
    freeze = {
        "tasks": len(rows), "plans": rows,
        "median_bound": statistics.median(row["bound"] for row in rows),
        "median_options": statistics.median(row["options"] for row in rows),
        "plan_reserve": sum(row["plan_input"] + PLAN_OUTPUT for row in rows),
    }
    R189.freeze_json(out / "input-freeze.json", freeze)
    print(json.dumps({k: v for k, v in freeze.items() if k != "plans"}, indent=2), flush=True)


def selected_plans(event, case):
    order = [item["id"] for item in case["options"]]
    legal = set(order)
    supplied = F.load_response(event, "options")
    picked = list(dict.fromkeys(item for item in supplied[:3] if isinstance(item, str) and item in legal))
    plans = {tuple(item["options"]): item["arms"]["behavior"] for item in case["plans"]}
    fallback = tuple(order[:3])
    planned = tuple(picked) if plans.get(tuple(picked)) is not None else fallback
    assert plans[fallback] is not None
    return planned, fallback, plans


def read_inputs(out):
    manifest = read_json(out / "manifest.json")
    assert manifest["source_sha256"] == file_hash(SOURCE / "rows.jsonl")
    assert manifest["script_sha256"] == file_hash(Path(__file__))
    assert manifest["model"] == S125.MODEL == "Qwen/Qwen3-8B"
    indexed = R189.read_jsonl(SOURCE / "rows.jsonl")
    assert set(manifest["ids"]) == indexed.keys()
    return manifest, indexed


def generate(out, arm, output_cap, cap, ids, evaluate):
    R165.P.SYSTEM, R165.P.MAX_OUTPUT, R165.P.CAP = S125.SYSTEM, output_cap, cap
    client = R165.Client(out)
    rows_path = out / (arm + ".jsonl")
    done = R189.read_jsonl(rows_path)
    assert set(done) <= set(ids)
    start = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=R165.WORKERS) as executor:
            jobs = [executor.submit(evaluate, client, iid) for iid in ids if iid not in done]
            for n, job in enumerate(as_completed(jobs), len(done) + 1):
                row = job.result()
                S125.append(rows_path, row)
                if n % 25 == 0 or n == len(ids):
                    rss = F.memguard.check(RAM_MIB, row["iid"])
                    print(f"{arm} {n}/{len(ids)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                          f"elapsed={time.monotonic() - start:.1f}s", flush=True)
    finally:
        client.close()
    assert R189.read_jsonl(rows_path).keys() == set(ids)
    assert {iid for iid, stage in client.by_pair if stage == arm} == set(ids)
    R189.freeze_json(out / (arm + "-freeze.json"), {"rows_sha256": file_hash(rows_path), "tasks": len(ids)})


def plan(out):
    manifest, indexed = read_inputs(out)
    frozen = read_json(out / "input-freeze.json")
    expected = {item["iid"]: item for item in frozen["plans"]}

    def evaluate(client, iid):
        case = source_case(iid, indexed)
        assert R189.digest(case["plan_prompt"]) == expected[iid]["plan_sha256"]
        event = client.once(iid, "plan", case["plan_prompt"], case["plan_input"])
        picked, default, plans = selected_plans(event, case)
        return {"iid": iid, "options": picked, "default_options": default,
                "chosen": card_tables(case, plans[picked]), "default": card_tables(case, plans[default]),
                "request_id": event["request_id"], "status": event["status"],
                "tokens": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}

    generate(out, "plan", PLAN_OUTPUT, frozen["plan_reserve"] * 11 // 10, manifest["ids"], evaluate)


def visibility(case, cards):
    return {tuple(case["library"][index]["key"]) for index in cards}


def score_plan(out):
    manifest, indexed = read_inputs(out)
    assert file_hash(out / "plan.jsonl") == read_json(out / "plan-freeze.json")["rows_sha256"]
    selected = R189.read_jsonl(out / "plan.jsonl")
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    budget196 = F.checked_inputs(S196)
    summary = Counter()
    output = []
    for iid in manifest["ids"]:
        case = source_case(iid, indexed)
        truth = set(map(tuple, gold[iid]["targets"]))
        original = visibility(case, case["fallback"])
        old_case = F.read_case(S196, iid, budget196)
        extra196 = {(old_case["cards"][key]["path"], old_case["cards"][key]["function"])
                    for key in old_case["clues"]}
        row = selected[iid]
        summary.update(gold=len(truth), original=len(truth & original),
                       any_196=len(truth & (original | extra196)), plan_tokens=row["tokens"],
                       changed_plan=row["options"] != row["default_options"], non_ok=row["status"] != "ok")
        record = {"iid": iid, "gold": sorted(truth), "arms": {}}
        for mode in WIDTHS:
            width = len(row["chosen"][mode])
            assert width == len(row["default"][mode])
            qwen = truth & visibility(case, row["chosen"][mode])
            default = truth & visibility(case, row["default"][mode])
            summary.update({mode: len(qwen), mode+"_default": len(default),
                            mode+"_new": len(qwen - original), mode+"_lost": len((truth & original) - qwen),
                            mode+"_vs_default_new": len(qwen - default), mode+"_vs_default_lost": len(default - qwen)})
            record["arms"][mode] = {"width": width, "shown": sorted(qwen), "default": sorted(default)}
        output.append(record)
    assert (summary["gold"], summary["original"], summary["any_196"]) == (321, 210, 217)
    eligible = [mode for mode in WIDTHS if summary[mode] > max(summary["any_196"], summary[mode+"_default"])]
    lead = max(eligible, key=lambda mode: (summary[mode], -WIDTHS[mode]), default=None)
    result = dict(summary) | {"tasks": len(selected), "lead": lead, "requests": len(selected), "widths": WIDTHS}
    R189.freeze_json(out / "coverage.json", {"summary": result, "cases": output})
    print(json.dumps(result, indent=2), flush=True)


def final(out):
    manifest, indexed = read_inputs(out)
    mode = read_json(out / "coverage.json")["summary"]["lead"]
    if mode is None:
        print("No shortlist exceeded both coverage comparisons.", flush=True)
        return
    assert file_hash(out / "plan.jsonl") == read_json(out / "plan-freeze.json")["rows_sha256"]
    plans = R189.read_jsonl(out / "plan.jsonl")
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)

    def inputs(iid):
        case = source_case(iid, indexed)
        cards = [case["library"][i] for i in plans[iid]["chosen"][mode]]
        prompt = case["terminal_prefix"] + "".join(card["text"] for card in cards)
        dictionary = {card["id"]: card["key"] for card in cards}
        assert len(dictionary) == len(cards) <= WIDTHS[mode]
        return prompt, dictionary

    estimates = {iid: meter.prompt(inputs(iid)[0]) for iid in manifest["ids"]}
    reserve = sum(estimates.values()) + len(estimates) * FINAL_OUTPUT
    R189.freeze_json(out / "final-input-freeze.json", {"mode": mode, "reserve": reserve, "estimates": estimates})

    def evaluate(client, iid):
        prompt, dictionary = inputs(iid)
        event = client.once(iid, "final", prompt, estimates[iid])
        ids, decode = F.choose(event, list(dictionary), 10)
        return {"iid": iid, "locations": [dictionary[key] for key in ids], "filled": decode["filled"],
                "status": event["status"], "request_id": event["request_id"],
                "tokens": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}

    generate(out, "final", FINAL_OUTPUT, reserve * 11 // 10, manifest["ids"], evaluate)
    rows = R189.read_jsonl(out / "final.jsonl")
    targets = R189.read_jsonl(R189.SOURCES["gold"])
    selected = sum(len(set(map(tuple, row["locations"])) & set(map(tuple, targets[iid]["targets"])))
                   for iid, row in rows.items())
    result = {"model": S125.MODEL, "mode": mode, "tasks": len(rows), "gold": 321,
              "hits": selected, "rule_hits": 169, "review_196_hits": 196,
              "relative_gain": selected / 169 - 1, "final_width": WIDTHS[mode],
              "filled": sum(row["filled"] for row in rows.values()),
              "plan_requests": len(plans), "final_requests": len(rows), "full_calls_per_task": 3,
              "plan_tokens": sum(row["tokens"] for row in plans.values()),
              "final_tokens": sum(row["tokens"] for row in rows.values())}
    R189.freeze_json(out / "summary.json", result)
    print(json.dumps(result, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = {"prepare": prepare, "plan": plan, "coverage": score_plan, "final": final}
    parser.add_argument("stage", choices=tuple(stages))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    F.memguard.watch(RAM_MIB)
    stages[args.stage](args.out)


if __name__ == "__main__":
    main()
