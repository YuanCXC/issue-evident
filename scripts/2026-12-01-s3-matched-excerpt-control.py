"""Pair rare and length-matched replacement excerpts on the frozen holdout sample."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import math
import random
import statistics
import time
import warnings
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S149 = load_script("s149", "2026-11-30-s3-scope-behavior-excerpts.py")
S146 = load_script("s146", "2026-11-30-s3-edit-obstruction.py")
S148, S144, S143, S142, S140 = S149.S148, S149.S144, S149.S143, S149.S142, S149.S140
memguard = S149.memguard
EXPERIMENT = "150-s3-matched-excerpt-control"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
HOLDOUT = S142.RUNS / "146-s3-edit-obstruction/20261130T155745-coverage"
HISTORICAL_127 = S142.RUNS / "127-conditional-outcome-facts/20261126-arms"
SEED = 20261201
N = 96
BATCH = 48
EXTRA = 2000
ARMS = ("B", "R")


def frozen_sample(out):
    dev, info, hashes = S146.cohort()
    origin = json.loads((HOLDOUT / "freeze.json").read_text(encoding="utf-8"))
    population = sorted(origin["holdout_ids"])
    assert len(population) == len(set(population)) == 150 and set(info) == set(population)
    assert origin["127_prompt_sha256"] == hashes and not (set(population) & set(dev))
    ids = random.Random(SEED).sample(population, N)
    dev_149 = set(S148.indexed_rows(
        S142.RUNS / "149-s3-scope-behavior-excerpts/20261130T221400-arms/rows.jsonl"))
    assert set(dev) == dev_149 and not (dev_149 & set(ids))
    first = {r["iid"]: {k: r[k] for k in ("prompt_sha256", "prompt_tokens", "completion_tokens", "request_id")}
             for r in S142.rows(HISTORICAL_127 / "requests.jsonl")
             if r["iid"] in ids and r["stage"] == "A" and r["status"] == "ok"}
    assert {iid: r["prompt_sha256"] for iid, r in first.items()} == {iid: hashes[iid] for iid in ids}
    manifest = {"experiment": EXPERIMENT, "seed": SEED, "population": population, "sample": ids,
                "model": S140.MODEL, "second_call_extra_source_tokens": EXTRA,
                "first": {iid: {**first[iid], "kept": info[iid]["kept"]} for iid in ids},
                "source_manifest_sha256": S148.text_hash(HOLDOUT / "freeze.json")}
    path = out / "sample.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == manifest
    else:
        S143.write_json(path, manifest)
    return manifest, info


def progress(stage, n, iid, started):
    rss = memguard.check(S140.S.RSS_LIMIT, iid)
    if n == 1 or n % 8 == 0 or n == N:
        print(f"{stage} {n}/{N} {iid} rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
              f"elapsed={time.monotonic() - started:.0f}s", flush=True)
    return rss


def choose(eligible, iid, vid):
    ref = eligible[0]
    b = min(eligible, key=lambda c: c["other_members"])
    if b["text"] == ref["text"]:
        return ref, b, b, 0
    options = {c["text"]: c for c in reversed(eligible) if c["text"] not in {ref["text"], b["text"]}}
    if not options:
        return ref, b, b, 0
    target_length = min((c["cost"] for c in options.values()), key=lambda c: (abs(c - b["cost"]), c))
    closest = sorted((c for c in options.values() if c["cost"] == target_length), key=lambda c: c["at"])
    rng = random.Random(f"{SEED}:{iid}:{vid}")
    return ref, b, rng.choice(closest), len(options)


def build_inputs(task, world, issue, kept):
    iid = task["iid"]
    order, headers, options = S149.catalog(task, world.content, kept)
    nav = S140.m.estimate(S140.S135.build_nav_prompt(issue, task["blocks"]))
    cap = nav + EXTRA
    base = S140.m.estimate(S149.prompt_for(issue, order, headers, {}))
    if not base <= cap <= S140.S.INPUT_CAP:
        raise ValueError(f"{iid}: directory estimate={base}, usable cap={cap}")
    fair = (cap - base) // len(order)
    while True:
        chosen = {arm: {} for arm in ARMS}
        switched, different = [], []
        for vid, clips in options.items():
            eligible = [c for c in clips if c["cost"] <= fair]
            if not eligible:
                continue
            a, b, r, alternatives = choose(eligible, iid, vid)
            chosen["B"][vid], chosen["R"][vid] = b, r
            if b["text"] != a["text"]:
                switched.append([vid, alternatives, list(a["at"]), a["cost"]])
            if b["text"] != r["text"]:
                different.append([vid, b["cost"], r["cost"]])
            assert (b["text"] != a["text"]) == (r["text"] != a["text"])
        prompts = {arm: S149.prompt_for(issue, order, headers, selected) for arm, selected in chosen.items()}
        estimates = {arm: S140.m.estimate(text) for arm, text in prompts.items()}
        over = max(estimates.values()) - cap
        if over <= 0:
            break
        fair = max(0, fair - max(1, math.ceil(over / len(order))))
    assert list(chosen["B"]) == list(chosen["R"])
    assert [x[0] for x in different] == [x[0] for x in switched if x[1]]
    arms = {arm: {"estimate": estimates[arm], "prompt_sha256": S144.digest(prompts[arm]),
                  "excerpts": [[vid, c["kind"], *c["at"], c["cost"], c["other_members"]]
                               for vid, c in chosen[arm].items()]}
            for arm in ARMS}
    return prompts, {"iid": iid, "snapshot_id": world.snapshot_id, "kept": kept,
                     "source_prompt_sha256": task["source_prompt_hash"], "nav_estimate": nav,
                     "input_cap": cap, "directory_estimate": base, "per_function_excerpt_cap": fair,
                     "candidate_ids": order, "switched": switched, "different": different, "arms": arms}


def prepare(sample, info, out, frozen_window):
    log = out / "preflight" / "rows.jsonl"
    previous, prepared = S148.indexed_rows(log), {}
    prior = {r["iid"]: {k: r[k] for k in ("s1_10", "extra")}
             for r in S142.rows(S146.S127.SOURCE) if r["iid"] in sample["first"]}
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, iid in enumerate(sample["sample"], 1):
        issue_terms, issue = S140.P0.issue_terms(iid)
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            first = sample["first"][iid]
            task = S146.task_for_holdout(iid, world, info[iid], first["prompt_sha256"], prior[iid], issue_terms, issue)
            keys = {str(m["id"]): [b["path"], m["qname"]] for b in task["blocks"] for m in b["members"]}
            old = frozen_window[iid]
            assert keys == old["keys"] and first["kept"] == old["kept"]
            assert old["source_prompt_hash"] == first["prompt_sha256"]
            task.update(n_func=len(keys), keys=[keys[str(v)] for v in range(1, len(keys) + 1)])
            prompts, row = build_inputs(task, world, issue, first["kept"])
            if iid in previous:
                assert row == previous[iid], f"Preflight inputs changed at {iid}"
            else:
                S140.append(log, row)
            prepared[iid] = (prompts, row)
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        peak = max(peak, progress("preflight", n, iid, started))
    assert set(prepared) == set(sample["sample"]) and set(previous) <= set(prepared)
    rows = [r for _, r in prepared.values()]
    gap = [abs(b - r) for row in rows for _, b, r in row["different"]]
    matched = sum(len(r["switched"]) for r in rows)
    paths = (Path(__file__).resolve(), DEFINITION,
             *(ROOT / "scripts" / path for path in ("2026-11-30-s3-scope-behavior-excerpts.py",
                  "2026-11-30-s3-edit-obstruction.py", "2026-11-30-s3-statement-navigation.py",
                  "2026-11-28-s3-scope-nav.py")))
    check = {"tasks": len(rows), "rules_sha256": {p.relative_to(ROOT).as_posix(): S148.text_hash(p) for p in paths},
             "rows_sha256": S148.text_hash(log), "sample_sha256": S148.text_hash(out / "sample.json"),
             "candidates": sum(len(r["candidate_ids"]) for r in rows),
             "shown_per_arm": sum(len(r["arms"]["B"]["excerpts"]) for r in rows),
             "matched_switches_per_arm": matched, "different": len(gap), "shared_replacement": matched - len(gap),
             "tasks_with_different_excerpts": sum(bool(r["different"]) for r in rows),
             "different_same_token_length": gap.count(0),
             "mean_abs_token_gap": statistics.mean(gap) if gap else None,
             "max_abs_token_gap": max(gap, default=0),
             "median_allowance": statistics.median(r["per_function_excerpt_cap"] for r in rows),
             "input_cap_total": sum(r["input_cap"] for r in rows),
             "estimated_input_by_arm": {arm: sum(r["arms"][arm]["estimate"] for r in rows) for arm in ARMS}}
    path = out / "preflight" / "freeze.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == check, "Preflight freeze changed"
    else:
        S143.write_json(path, check)
    print(S142.dump(check), flush=True)
    print(f"preflight elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)
    if not gap:
        raise RuntimeError("No distinct eligible B/R excerpts at the shared budget")
    return prepared, check


def score_keys(values, keys, targets):
    return {tuple(keys[str(vid)]) for vid in values} & targets


def run_arms(sample, prepared, out, frozen_window):
    ids = sample["sample"]
    gold = S140.S.E.load_gold(set(ids))
    assert set(gold) == set(ids)
    log = out / "rows.jsonl"
    done = S148.indexed_rows(log)
    assert set(done) <= set(ids)
    events = []
    started = time.monotonic()
    peak = memguard.rss_mb()
    gate = None
    for first in range(0, len(ids), BATCH):
        chunk = ids[first:first + BATCH]
        batch_dir = out / f"batch-{first // BATCH + 1}"
        batch_dir.mkdir(exist_ok=True)
        client = S148.SingleAttemptClient(batch_dir)
        if gate is not None:
            client.gate = gate
        gate = client.gate
        try:
            for n, iid in enumerate(chunk, first + 1):
                if iid in done:
                    continue
                prompts, pre = prepared[iid]
                keys = frozen_window[iid]["keys"]
                targets = set(gold[iid]["targets"])
                win_targets = targets & {tuple(k) for k in keys.values()}
                direct = score_keys(pre["kept"], keys, win_targets)
                missed = win_targets - direct
                diff = [v for v, _, _ in pre["different"]]
                order = ARMS if n % 2 else ARMS[::-1]
                print(f"{n}/{N} {iid} order={','.join(order)}", flush=True)
                row = {"iid": iid, "kept": pre["kept"], "targets_window": sorted(win_targets),
                       "targets_full": len(targets), "direct_hits": sorted(direct), "arm_order": order,
                       "missing_with_excerpt": sorted(score_keys([c[0] for c in pre["arms"]["B"]["excerpts"]], keys, missed)),
                       "missing_with_different_excerpt": sorted(score_keys(diff, keys, missed)), "arms": {}}
                for arm in order:
                    event = client.once(iid, arm, prompts[arm])
                    assert event["prompt_sha256"] == pre["arms"][arm]["prompt_sha256"]
                    result = S149.decode(event.get("text", ""), pre["candidate_ids"])
                    recovered = score_keys(result["picked"], keys, missed)
                    row["arms"][arm] = {**result, "final": pre["kept"] + result["picked"],
                                        "hits": sorted(direct | recovered), "recovered": sorted(recovered),
                                        "request_id": event["request_id"], "status": event["status"],
                                        "finish_reason": event.get("finish_reason")}
                b, r = (set(row["arms"][arm]["hits"]) for arm in ARMS)
                row.update(B_gained=sorted(b - r), B_lost=sorted(r - b))
                S140.append(log, row)
                done[iid] = row
                peak = max(peak, progress("arms", n, iid, started))
            events.extend(client.events)
        finally:
            client.close()
    assert set(done) == set(ids)
    assert len(events) == 2 * N and len({(r["iid"], r["stage"]) for r in events}) == 2 * N
    return [done[iid] for iid in ids], events, peak


def summarize(rows, events, sample, preflight, peak, out):
    def tokens(records, field):
        return sum(r.get(field) or 0 for r in records)

    direct = sum(len(r["direct_hits"]) for r in rows)
    window = sum(len(r["targets_window"]) for r in rows)
    full = sum(r["targets_full"] for r in rows)
    first = list(sample["first"].values())
    first_input, first_output = (tokens(first, f"{stem}_tokens") for stem in ("prompt", "completion"))
    arms = {}
    for arm in ARMS:
        group = [e for e in events if e["stage"] == arm]
        observed = [r["arms"][arm] for r in rows]
        hits = sum(len(r["hits"]) for r in observed)
        second_input, second_output = (tokens(group, f"{stem}_tokens") for stem in ("prompt", "completion"))
        arms[arm] = {"hits": hits, "recovered": hits - direct, "recall10_window": hits / window,
                     "recall10_all_targets": hits / full, "requests": len(group),
                     "ok": sum(e["status"] == "ok" for e in group),
                     "full_3": sum(len(r["picked"]) == 3 for r in observed),
                     "invalid": sum(r["invalid"] for r in observed),
                     "finish_length": sum(r["finish_reason"] == "length" for r in observed),
                     "second_input_tokens": second_input, "second_output_tokens": second_output,
                     "two_call_total_tokens": first_input + first_output + second_input + second_output}
    paired = S144.compare((list(map(tuple, r["arms"]["R"]["hits"])), list(map(tuple, r["arms"]["B"]["hits"])))
                          for r in rows)
    elapsed = (datetime.fromisoformat(events[-1]["finished_at"]) -
               datetime.fromisoformat(events[0]["sent_at"])).total_seconds()
    out_value = {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(rows), "new_requests": len(events),
                 "gold_window": window, "gold_full": full, "first_hits": direct,
                 "shared_first_input_tokens": first_input, "shared_first_output_tokens": first_output,
                 "missing_with_excerpt": sum(len(r["missing_with_excerpt"]) for r in rows),
                 "missing_with_different_excerpt": sum(len(r["missing_with_different_excerpt"]) for r in rows),
                 "B_vs_R": paired, "arms": arms, "preflight": preflight,
                 "request_span_s": round(elapsed, 1), "sampled_peak_rss_mib": round(peak, 1)}
    S143.write_json(out / "summary.json", out_value)
    print(S142.dump(out_value), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    sample, info = frozen_sample(out)
    with (HOLDOUT / "blind" / "rows.jsonl").open(encoding="utf-8") as stream:
        keys = {r["iid"]: {k: r[k] for k in ("keys", "kept", "source_prompt_hash")}
                for r in map(json.loads, stream) if r["iid"] in sample["first"]}
    assert set(keys) == set(sample["sample"])
    prepared, checks = prepare(sample, info, out, keys)
    if not args.preflight:
        rows, events, peak = run_arms(sample, prepared, out, keys)
        summarize(rows, events, sample, checks, peak, out)


if __name__ == "__main__":
    main()
