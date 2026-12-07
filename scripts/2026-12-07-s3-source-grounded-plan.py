"""Add original candidate excerpts to the frozen open-plan input."""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "s198", ROOT / "scripts/2026-12-07-s3-model-source-plan.py"
)
X = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(X)
P, F, R189, S125 = X.P, X.F, X.R189, X.S125
BASE = R189.RUNS / "198-s3-model-source-plan/20261207-open-plan"
EXPERIMENT = "199-s3-source-grounded-plan"
SIGNATURE = re.compile(r"^\s*(?:async\s+)?def\s+")
BEHAVIOR = re.compile(r"^\s*(?:if|elif|while|return|raise|yield|assert)\b|^\s*[\w.\[\]]+\s*=(?!=)")
MAX_LINE_CHARS = 280


def skeletons(case, material, issue):
    by_key = defaultdict(list)
    for card in case["library"]:
        by_key[tuple(card["key"])].append(card)
    terms = set(X.TOKENIZE(issue))
    output = []
    for path, symbol in [*material["ranked_files"], *material["other_indexed_files"]]:
        if not symbol:
            continue
        variants = by_key[path, symbol]
        base = F.block_rows(variants[0])
        signature = next((line for line in base if SIGNATURE.search(line[1])), None)
        signature = signature if signature and len(signature[1]) <= MAX_LINE_CHARS else None
        choices = []
        for card in variants[1:]:
            lines = [line for line in F.block_rows(card) if line != signature and len(line[1]) <= MAX_LINE_CHARS][:2]
            if lines:
                overlap = terms & set(X.TOKENIZE(" ".join(line[1] for line in lines)))
                choices.append(((len(overlap), sum(bool(BEHAVIOR.search(line[1])) for line in lines)), lines))
        if choices:
            statements = max(choices, key=lambda item: item[0])[1]
        else:
            statements = [line for line in base if line != signature and len(line[1]) <= MAX_LINE_CHARS
                          and BEHAVIOR.search(line[1])][:2]
        output.append({"path": path, "symbol": symbol, "signature": signature,
                       "statements": statements})
    return output


def prepare(out):
    historical, _, inputs, source = X.checked(BASE)
    start = time.monotonic()
    manifest = {"experiment": EXPERIMENT, "ids": historical["ids"], "model": S125.MODEL,
                "baseline_inputs_sha256": P.file_hash(BASE / "inputs.jsonl"),
                "source_sha256": P.file_hash(P.SOURCE / "rows.jsonl"),
                "script_sha256": P.file_hash(Path(__file__)), "gold_used_for_selection": False,
                "plan_output": X.PLAN_OUTPUT, "final_output": X.FINAL_OUTPUT,
                "issue_executions": 0}
    R189.freeze_json(out / "manifest.json", manifest)
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    destination = out / "inputs.jsonl"
    done = R189.read_jsonl(destination)
    for iid, row in done.items():
        F.read_case(out, iid, done)
        assert row["reference_sha256"] == inputs[iid]["prompt_sha256"]
    for n, iid in enumerate((i for i in manifest["ids"] if i not in done), len(done)+1):
        base = F.read_case(BASE, iid, inputs)
        assert R189.digest(base["prompt"]) == inputs[iid]["prompt_sha256"]
        case = P.source_case(iid, source)
        material = base["inventory"]
        samples = skeletons(case, material, base["issue"])
        assert [(s["path"], s["symbol"]) for s in samples] == [
            (path, symbol) for rows in material.values() for path, symbol in rows if symbol
        ]
        prompt = X.PLAN + R189.encode_json({"issue": base["issue"], **material, "source_skeletons": samples})
        estimate = meter.prompt(prompt)
        assert estimate < 22000
        packet = out / "packets" / f"{iid}.json.gz"
        R189.write_packet(packet, {"iid": iid, "prompt": prompt, "skeletons": samples})
        S125.append(destination, {"iid": iid, "packet_sha256": P.file_hash(packet),
                                 "prompt_sha256": R189.digest(prompt), "estimate": estimate,
                                 "reference_sha256": inputs[iid]["prompt_sha256"],
                                 "n_skeletons": len(samples),
                                 "n_statements": sum(bool(item["statements"]) for item in samples),
                                 "n_signatures": sum(item["signature"] is not None for item in samples)})
        if n % 25 == 0 or n == len(inputs):
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"prepared {n}/{len(inputs)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    saved = R189.read_jsonl(destination)
    assert saved.keys() == source.keys()
    budget = {"tasks": len(saved), "rows_sha256": P.file_hash(destination),
              "reserved": sum(r["estimate"] + X.PLAN_OUTPUT for r in saved.values()),
              "prompt_median": statistics.median(r["estimate"] for r in saved.values()),
              "prompt_max": max(r["estimate"] for r in saved.values()),
              "skeletons_total": sum(r["n_skeletons"] for r in saved.values()),
              "skeletons_median": statistics.median(r["n_skeletons"] for r in saved.values()),
              "with_statements": sum(r["n_statements"] for r in saved.values()),
              "with_signatures": sum(r["n_signatures"] for r in saved.values())}
    R189.freeze_json(out / "input-freeze.json", budget)
    print(json.dumps(budget, indent=2), flush=True)


def checked(out):
    manifest = P.read_json(out / "manifest.json")
    budget = P.read_json(out / "input-freeze.json")
    inputs = R189.read_jsonl(out / "inputs.jsonl")
    source = R189.read_jsonl(P.SOURCE / "rows.jsonl")
    assert manifest["model"] == S125.MODEL == "Qwen/Qwen3-8B"
    assert P.file_hash(Path(__file__)) == manifest["script_sha256"]
    assert P.file_hash(BASE / "inputs.jsonl") == manifest["baseline_inputs_sha256"]
    assert P.file_hash(P.SOURCE / "rows.jsonl") == manifest["source_sha256"]
    assert P.file_hash(out / "inputs.jsonl") == budget["rows_sha256"]
    assert set(manifest["ids"]) == inputs.keys() == source.keys() and len(inputs) == 299
    return manifest, budget, inputs, source


def plan(out):
    manifest, budget, inputs, source = checked(out)

    def evaluate(client, iid):
        packet = F.read_case(out, iid, inputs)
        assert R189.digest(packet["prompt"]) == inputs[iid]["prompt_sha256"]
        case = P.source_case(iid, source)
        event = client.once(iid, "plan", packet["prompt"], inputs[iid]["estimate"])
        checks = X.parse_checks(event)
        search = X.Search(case)
        routed = [search.rank(item, coupled=True) for item in checks]
        tables = X.pack(case, [items for items, _ in routed])
        return {"iid": iid, "checks": checks, "lookup": [status for _, status in routed], "chosen": tables,
                "request_id": event["request_id"], "status": event["status"],
                "tokens": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}

    P.generate(out, "plan", X.PLAN_OUTPUT, budget["reserved"] * 11 // 10, manifest["ids"], evaluate)


def score_plan(out):
    _, _, _, source = checked(out)
    chosen = X.frozen_rows(out, "plan")
    base = X.frozen_rows(BASE, "plan")
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    totals = Counter()
    details = []
    for iid, row in chosen.items():
        case = P.source_case(iid, source)
        truth = set(map(tuple, gold[iid]["targets"]))
        old = P.visibility(case, case["fallback"])
        results = {}
        totals.update(gold=len(truth), original=len(truth & old), tokens=row["tokens"],
                      valid_plans=bool(row["checks"]), checks=len(row["checks"]),
                      changed_plan=row["checks"] != base[iid]["checks"],
                      scoped=sum(m["scope"] == "scoped" for m in row["lookup"]),
                      filled_from_index=X.EXTRAS-row["chosen"]["matched_new_cards"],
                      non_ok=row["status"] != "ok")
        for mode in ("rebuild", "keep"):
            a = truth & P.visibility(case, base[iid]["arms"]["model"][mode])
            b = truth & P.visibility(case, row["chosen"][mode])
            results[mode] = {"path_and_symbol": sorted(a), "source_skeletons": sorted(b)}
            totals.update({mode+"_A": len(a), mode+"_B": len(b), mode+"_new": len(b-a), mode+"_lost": len(a-b),
                           mode+"_B_new_vs_original": len(b-old), mode+"_B_lost_vs_original": len((truth&old)-b)})
        details.append({"iid": iid, "results": results})
    assert chosen.keys() == base.keys() == gold.keys()
    assert (totals["gold"], totals["original"]) == (321, 210)
    result = dict(totals) | {"tasks": len(chosen), "model": S125.MODEL, "issue_executions": 0}
    R189.freeze_json(out / "coverage.json", {"summary": result, "cases": details})
    print(json.dumps(result, indent=2), flush=True)


def final_preflight(out):
    manifest, _, _, source = checked(out)
    plans = X.frozen_rows(out, "plan")
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    inputs = {}
    for iid in manifest["ids"]:
        case = P.source_case(iid, source)
        text, _ = X.terminal_inputs(case, plans[iid]["chosen"]["keep"], iid)
        inputs[iid] = {"tokens": meter.prompt(text), "sha256": R189.digest(text)}
    counts = [v["tokens"] for v in inputs.values()]
    assert max(counts) < 22000
    freeze = {"tasks": len(inputs), "reserved": sum(counts) + len(counts)*X.FINAL_OUTPUT,
              "prompt_median": statistics.median(counts), "prompt_max": max(counts), "inputs": inputs}
    R189.freeze_json(out / "final-input-freeze.json", freeze)
    print(json.dumps({k:v for k,v in freeze.items() if k != "inputs"}, indent=2), flush=True)


def final(out):
    manifest, _, _, source = checked(out)
    plans = X.frozen_rows(out, "plan")
    frozen = P.read_json(out / "final-input-freeze.json")

    def evaluate(client, iid):
        case = P.source_case(iid, source)
        prompt, eligible = X.terminal_inputs(case, plans[iid]["chosen"]["keep"], iid)
        expected = frozen["inputs"][iid]
        assert R189.digest(prompt) == expected["sha256"]
        event = client.once(iid, "final", prompt, expected["tokens"])
        ids, counts = F.choose(event, list(eligible), 10)
        return {"iid": iid, "locations": [eligible[key] for key in ids], "decode": counts,
                "request_id": event["request_id"], "status": event["status"],
                "tokens": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}

    P.generate(out, "final", X.FINAL_OUTPUT, frozen["reserved"] * 11 // 10, manifest["ids"], evaluate)


def score(out):
    checked(out)
    final_rows, plans = X.frozen_rows(out, "final"), X.frozen_rows(out, "plan")
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    baseline = R189.read_jsonl(P.S196 / "rows.jsonl")
    counts = Counter()
    details = []
    assert final_rows.keys() == plans.keys() == gold.keys() == baseline.keys()
    for iid, row in sorted(final_rows.items()):
        truth = set(map(tuple, gold[iid]["targets"]))
        hit = truth & set(map(tuple, row["locations"]))
        ref = truth & set(map(tuple, baseline[iid]["final"]))
        rule = truth & set(map(tuple, baseline[iid]["rules"]))
        filled = row["decode"]["filled"]
        counts.update(targets=len(truth), hits=len(hit), history=len(ref), rule=len(rule),
                      newly_hit=len(hit-ref), lost=len(ref-hit), up_vs_rule=len(hit)>len(rule),
                      down_vs_rule=len(hit)<len(rule), filled=filled,
                      fill_hits=len(truth & set(map(tuple,row["locations"][10-filled:]))),
                      non_ok=row["status"] != "ok", final_tokens=row["tokens"],
                      plan_tokens=plans[iid]["tokens"])
        details.append({"iid": iid, "gold": sorted(truth), "hits": sorted(hit), "reference": sorted(ref),
                        "rules": sorted(rule)})
    assert (counts["targets"], counts["history"], counts["rule"]) == (321, 196, 169)
    result = dict(counts) | {"tasks": len(final_rows), "model": S125.MODEL, "full_calls_per_task": 3,
                             "relative_gain": counts["hits"]/169-1, "requests": len(final_rows)+len(plans),
                             "max_terminal_functions": 26, "issue_executions": 0}
    R189.freeze_json(out / "summary.json", {"summary": result, "cases": details})
    print(json.dumps(result, indent=2), flush=True)


def main():
    stages = {"prepare": prepare, "plan": plan, "coverage": score_plan,
              "final-preflight": final_preflight, "final": final, "score": score}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=tuple(stages))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    F.memguard.watch(X.RAM_MIB)
    stages[args.stage](args.out)


if __name__ == "__main__":
    main()
