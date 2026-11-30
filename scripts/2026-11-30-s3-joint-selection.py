"""Measure the first-stage reach of the minimal two-call S3 on the frozen 140 cohort."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import time
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s142_runner", ROOT / "scripts/2026-11-29-s3-paired-blocks.py")
S142 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S142)

import memguard  # noqa: E402

S140 = S142.S140
EXPERIMENT = "143-s3-joint-selection"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
REFERENCE = S142.RUNS / "140-holdout-s3/20261129T1550-arms/rows.jsonl"
PAIRED = S142.RUNS / "142-s3-paired-blocks/20261129T220713-arms"
KEEP, FILL, N_OUT = S140.S.KEEP, S140.S.FILL, S140.S.N_OUT
BLOCK_LIMIT = S140.S.PICK_BLOCKS
ADD_BLOCKS = (
    ' In the same object, also return "blocks", an ordered array of up to four integer block IDs '
    'whose source should be read to find additional edit locations. The extra input '
    '"block_ids_by_function_id" maps each function to its source block: the first entry is for '
    'function ID 1, the second for ID 2, and so on. Return only IDs, without source or explanations.\n'
)


def first_prompt(task):
    original = task["prompts"]["A"]
    prefix = S140.S.TEXT_A
    assert original.startswith(prefix) and original.endswith("}")
    mapping = [task["id_to_block"][str(i)] for i in range(1, task["n_func"] + 1)]
    return (prefix.rstrip() + ADD_BLOCKS + original[len(prefix):-1]
            + ',"block_ids_by_function_id":' + json.dumps(mapping, separators=(",", ":")) + "}")


def recover_array_prefix(text):
    decoder = json.JSONDecoder()
    values = []
    text = text[1:].lstrip()
    while text and not text.startswith("]"):
        try:
            value, end = decoder.raw_decode(text)
        except json.JSONDecodeError:
            break
        text = text[end:].lstrip()
        if not text.startswith((",", "]")):
            break
        values.append(value)
        if text.startswith("]"):
            break
        text = text[1:].lstrip()
    return values


def parse_reply(text):
    try:
        parsed = json.loads(text)
        return (parsed if isinstance(parsed, dict) else {}), None
    except json.JSONDecodeError:
        pass

    parsed = S142.recover_json_object(text)
    decoder = json.JSONDecoder()
    rest = text.lstrip()
    if not rest.startswith("{"):
        return parsed, None
    rest = rest[1:].lstrip()
    while rest.startswith('"'):
        try:
            key, end = decoder.raw_decode(rest)
        except json.JSONDecodeError:
            break
        rest = rest[end:].lstrip()
        if not rest.startswith(":"):
            break
        rest = rest[1:].lstrip()
        try:
            _, end = decoder.raw_decode(rest)
        except json.JSONDecodeError:
            if key in ("functions", "blocks") and rest.startswith("["):
                parsed[key] = recover_array_prefix(rest)
                return parsed, key
            break
        rest = rest[end:].lstrip()
        if not rest.startswith(","):
            break
        rest = rest[1:].lstrip()
    return parsed, None


def block_ids(reply, task):
    values = reply.get("blocks")
    if isinstance(values, list):
        values = [S142.normalize_reference(v, task["id_to_block"], block=True) for v in values]
    return S140.decode_blocks({"blocks": values}, len(task["blocks"]), BLOCK_LIMIT)


def decode(reply, task):
    values = reply.get("functions")
    if isinstance(values, list):
        values = [S142.normalize_reference(v, task["id_to_block"]) for v in values]
    functions, function_checks = S140.decode_fill({"functions": values}, task["n_func"], N_OUT)
    blocks, block_checks = block_ids(reply, task)
    return functions, blocks, {"functions": function_checks, "blocks": block_checks}


def nominal_pool(task, blocks, kept):
    members = {b["block"]: b["start_ids"] for b in task["blocks"]}
    return set().union(*(members[bid] for bid in blocks)) - set(kept)


def projected_pool(task, blocks, kept):
    if not blocks:
        return [], [], [], {"mode": "few_blocks", "repl": None, "old4": None}

    members = {mm["id"]: (b["path"], mm) for b in task["blocks"] for mm in b["members"]}
    world = render = None
    try:
        world = S140.P1.P1World(task["iid"], query_mode="single")

        @lru_cache(maxsize=None)
        def render(vid, content=world.content):
            path, member = members[vid]
            _, info = S140.S137.render_exec(content[path], member["start"],
                                           member["end"], task["per_func_tok"])
            return info["tok"], info["code_lines"]

        effective, how = S140.blocks_138(task, blocks, kept, render)
        pool = sorted(nominal_pool(task, effective, kept))
        readable = [vid for vid in pool if render(vid)[1] > 0]
        return effective, pool, readable, how
    finally:
        if world is not None:
            world.close()
        del world, render
        gc.collect()


def audit_inputs(tasks, reference):
    cohort, _ = S140.S.load_sample()
    assert [t["iid"] for t in tasks] == cohort
    assert len(tasks) == 48 and sum(len(t["targets_window"]) for t in tasks) == 68
    assert set(reference) == set(cohort)
    estimates = []
    for task in tasks:
        raw = json.loads(task["prompts"]["A"][len(S140.S.TEXT_A):])
        prompt = first_prompt(task)
        augmented = json.loads(prompt[prompt.index("\n") + 1:])
        mapping = augmented.pop("block_ids_by_function_id")
        assert augmented == raw and len(mapping) == task["n_func"]
        baseline = reference[task["iid"]]
        assert nominal_pool(task, baseline["picked_138"], baseline["kept"]).intersection(
            t["win_rank"] for t in task["targets_window"]) == set(baseline["pool_targets"])
        estimates.append(S140.m.estimate(prompt))
    print(f"frozen={len(tasks)} target_window=68 first_prompt_max={max(estimates)} "
          f"cap={S140.S.INPUT_CAP}", flush=True)
    if max(estimates) > S140.S.INPUT_CAP:
        raise RuntimeError("First-round input exceeds the estimated input limit")


def replay_142(tasks):
    tasks = {task["iid"]: task for task in tasks}
    rows = {row["iid"]: row for row in S142.rows(PAIRED / "rows.jsonl")}
    events = [event for event in S142.rows(PAIRED / "requests.jsonl")
              if event["stage"] == "first" and event.get("finish_reason") == "length"]
    detail = []
    for event in events:
        iid = event["iid"]
        old = rows[iid]
        parsed, field = parse_reply(event["text"])
        blocks, _ = block_ids(parsed, tasks[iid])
        targets = set(old["targets"]) - set(old["kept"])
        original = targets.intersection(old["arms"]["A"]["pool"])
        recovered = targets.intersection(nominal_pool(tasks[iid], blocks, old["kept"]))
        detail.append({"iid": iid, "request_id": event["request_id"], "partial_field": field,
                       "blocks": blocks, "old_reachable": sorted(original),
                       "replayed_reachable": sorted(recovered),
                       "added_reachable": sorted(recovered - original)})
    direct = sum(len(set(r["targets"]).intersection(r["kept"])) for r in rows.values())
    old_pool = sum(len(set(r["targets"]).intersection(r["arms"]["A"]["pool"]))
                   for r in rows.values())
    new_pool = old_pool + sum(len(d["replayed_reachable"]) - len(d["old_reachable"]) for d in detail)
    return {"truncated_first": len(events), "four_blocks_recovered": sum(
                len(d["blocks"]) == BLOCK_LIMIT for d in detail),
            "block_fields_recovered": sum(d["partial_field"] == "blocks" for d in detail),
            "direct_hits": direct, "old_pool_targets": old_pool, "new_pool_targets": new_pool,
            "old_candidate_upper": direct + old_pool, "new_candidate_upper": direct + new_pool,
            "rows": detail}


def score_task(task, event, baseline):
    parsed, partial = parse_reply(event["text"])
    functions, blocks, checks = decode(parsed, task)
    kept = functions[:KEEP]
    targets = {item["win_rank"] for item in task["targets_window"]}
    picked, pool, readable, rule = projected_pool(task, blocks, kept)
    direct = targets.intersection(kept)
    reachable = targets.intersection(pool)
    return {"iid": task["iid"], "targets": sorted(targets), "function_picks": functions,
            "top10_hits": sorted(targets.intersection(functions)), "kept": kept,
            "direct_hits": sorted(direct), "raw_blocks": blocks, "picked_138": picked,
            "block_rule": rule, "raw_pool_targets": sorted(targets.intersection(
                nominal_pool(task, blocks, kept))), "pool": pool, "pool_targets": sorted(reachable),
            "readable_pool_targets": sorted(targets.intersection(readable)),
            "candidate_upper": len(direct) + len(reachable),
            "three_slot_upper": len(direct) + min(FILL, len(reachable)),
            "baseline_direct_hits": sorted(targets.intersection(baseline["kept"])),
            "baseline_pool_targets": baseline["pool_targets"],
            "baseline_final_hits": baseline["b_hit"],
            "request_id": event["request_id"], "prompt_sha256": event["prompt_sha256"],
            "finish_reason": event.get("finish_reason"), "partial_field": partial, "checks": checks}


def summary(records, requests, elapsed, rss):
    def total(field):
        return sum(len(r[field]) for r in records)

    def paired(before, after):
        diffs = [len(r[after]) - len(r[before]) for r in records]
        return {"up": sum(d > 0 for d in diffs), "down": sum(d < 0 for d in diffs),
                "same": diffs.count(0), "gained": sum(len(set(r[after]) - set(r[before])) for r in records),
                "lost": sum(len(set(r[before]) - set(r[after])) for r in records)}

    def baseline_upper(cap):
        return sum(len(r["baseline_direct_hits"]) + min(cap, len(r["baseline_pool_targets"]))
                   for r in records)

    ok = [r for r in requests if r["status"] == "ok"]
    return {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(records),
            "targets_window": total("targets"), "direct_top7": total("direct_hits"),
            "direct_top10": total("top10_hits"), "raw_pool_targets": total("raw_pool_targets"),
            "pool_targets": total("pool_targets"), "readable_pool_targets": total("readable_pool_targets"),
            "candidate_upper": sum(r["candidate_upper"] for r in records),
            "three_slot_upper": sum(r["three_slot_upper"] for r in records),
            "baseline_140": {"direct_top7": total("baseline_direct_hits"),
                             "pool_targets": total("baseline_pool_targets"),
                             "candidate_upper": total("baseline_direct_hits") + total("baseline_pool_targets"),
                             "three_slot_upper": baseline_upper(FILL), "final_hits": total("baseline_final_hits")},
            "paired_direct": paired("baseline_direct_hits", "direct_hits"),
            "paired_pool": paired("baseline_pool_targets", "pool_targets"),
            "output": {"short_direct": sum(len(r["kept"]) < KEEP for r in records),
                       "short_top10": sum(len(r["function_picks"]) < N_OUT for r in records),
                       "empty_blocks": sum(not r["raw_blocks"] for r in records),
                       "full_four_blocks": sum(len(r["raw_blocks"]) == BLOCK_LIMIT for r in records),
                       "blocks_138_replaced": sum(r["block_rule"]["mode"] == "replaced" for r in records),
                       "finish_length": sum(r["finish_reason"] == "length" for r in records),
                       "partial_blocks": sum(r["partial_field"] == "blocks" for r in records)},
            "requests": {"attempts": len(requests), "ok": len(ok), "fill": 0,
                         "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in ok),
                         "completion_tokens": sum(e.get("completion_tokens") or 0 for e in ok)},
            "elapsed_s_this_invocation": round(elapsed, 1), "sampled_peak_rss_mib": round(rss, 1)}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--check-inputs", action="store_true")
    args = parser.parse_args()
    memguard.watch(S140.S.RSS_LIMIT)
    tasks = S140.load_precheck(S142.PRECHECK)
    reference = {row["iid"]: row for row in S142.rows(REFERENCE)}
    audit_inputs(tasks, reference)
    replay = replay_142(tasks)
    print(json.dumps({k: v for k, v in replay.items() if k != "rows"}), flush=True)
    if args.check_inputs:
        return

    out = args.outdir or RUNS / f"{S140.ts()}-first"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "replay_142.json", replay)
    row_file = out / "rows.jsonl"
    records = S142.rows(row_file)
    done = {r["iid"] for r in records}
    assert len(done) == len(records) and done <= set(reference)
    start = time.monotonic()
    peak = memguard.rss_mb()
    client = S140.Client(out)
    print(f"out={out} done={len(done)}/{len(tasks)} model={S140.MODEL}", flush=True)
    try:
        for task in tasks:
            iid = task["iid"]
            if iid in done:
                continue
            prompt = first_prompt(task)
            print(f"first {len(records) + 1}/{len(tasks)} {iid}", flush=True)
            client.request(iid, "joint", prompt)
            event = next(e for e in reversed(client.events) if e["iid"] == iid
                         and e["stage"] == "joint" and e["status"] == "ok")
            assert event["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
            row = score_task(task, event, reference[iid])
            S140.append(row_file, row)
            records.append(row)
            rss = memguard.check(S140.S.RSS_LIMIT, iid)
            peak = max(peak, rss)
            print(f"  done={len(records)}/{len(tasks)} direct={len(row['direct_hits'])} "
                  f"pool_targets={len(row['pool_targets'])} rss={rss:.0f}MiB "
                  f"pool_cache={len(S140.P0.Pool._cache)} elapsed={time.monotonic()-start:.0f}s", flush=True)
    finally:
        client.close()
        result = summary(records, S142.rows(out / "requests.jsonl"), time.monotonic() - start, peak)
        write_json(out / "summary.json", result)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
