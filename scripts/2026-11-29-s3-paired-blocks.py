"""Run the 142 paired block-selection comparison on the frozen 140 tasks."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import re
import time
from hashlib import sha256
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s140_runner", ROOT / "scripts/2026-11-29-s3-holdout-run.py")
S140 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S140)

import memguard  # noqa: E402

EXPERIMENT = "142-s3-paired-blocks"
RUNS = ROOT / "runs/s3-function-locator"
PRECHECK = RUNS / "140-holdout-s3/20261129T1546-precheck"
BLOCK_LIMIT = 4
SHORTLIST_LIMIT = 12
PAIR_LIMIT = 4
BATCH_SIZE = 8
KEEP = S140.S.KEEP
FILL = S140.S.FILL

FIRST = """Locate Python functions to edit for this issue. In each source header, the number inside
square brackets is the function ID, and the number following B is the source block ID.
Read the data below and return one JSON object with exactly these keys:
- functions: exactly seven distinct function IDs, highest direct confidence first.
- blocks: up to twelve distinct block IDs in the order you would inspect them, including all pair blocks.
- pairs: up to four arrays, each containing five values in this order:
  [left block ID, right block ID, shared symptom, specific left behavior, specific right behavior].
Each pair gives two competing explanations of the same unresolved symptom in different blocks.
Use integer IDs from the input and concise strings for the other three pair values.
Copy only the ID numbers, leaving all source text and signatures in the input.

"""
SECOND = """Localize up to three additional Python functions to edit for this issue.
Use the source to compare the two explanations for each question where both blocks are shown.
When both sides have code that needs to be edited, you may select functions on both sides.
Some questions may refer to blocks without available source. Use the evidence actually present.
The direct functions are already selected and cannot be selected again. Return distinct IDs only from shown functions not in that list.
Return one JSON object with the key "functions" and an array of selected integer IDs.

"""


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def rows(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def first_input(task):
    payload = json.loads(task["prompts"]["A"][len(S140.S.TEXT_A):])
    entries = payload["functions"]
    mapping = task["id_to_block"]
    assert len(entries) == len(mapping) == task["n_func"]
    for pos, entry in enumerate(entries, 1):
        prefix = f"[{pos}]"
        assert entry.startswith(prefix), (task["iid"], pos)
        entries[pos - 1] = f"{prefix}B{mapping[str(pos)]}" + entry[len(prefix):]
    issue = payload["issue"]
    prompt = FIRST + dump({"source_window": entries, "issue": issue})
    prompt += "\n\nReturn the JSON object now. Each pairs entry must include both block IDs and all three strings."
    return prompt, issue


def recover_json_object(raw):
    decoder = json.JSONDecoder()
    rest = raw.strip()
    if not rest.startswith("{"):
        return {}
    result = {}
    rest = rest[1:].lstrip()
    while rest.startswith('"'):
        try:
            key, end = decoder.raw_decode(rest)
            rest = rest[end:].lstrip()
            if not rest.startswith(":"):
                break
            rest = rest[1:].lstrip()
            value, end = decoder.raw_decode(rest)
        except json.JSONDecodeError:
            break
        result[key] = value
        rest = rest[end:].lstrip()
        if not rest.startswith(","):
            break
        rest = rest[1:].lstrip()
    return result


def request_json(client, iid, stage, prompt, max_tokens):
    reply = client.request(iid, stage, prompt, max_tokens=max_tokens)
    event = next(e for e in reversed(client.events)
                 if e["iid"] == iid and e["stage"] == stage and e["status"] == "ok")
    if event.get("salvaged") or event.get("degenerate"):
        return recover_json_object(event["text"])
    return reply


def normalize_reference(value, mapping, block=False):
    if not isinstance(value, str):
        return value
    value = value.strip()
    if block:
        label = re.match(r"(?:block\s+|B)(\d+)\b", value, re.IGNORECASE)
        if label:
            return int(label[1])
    header = re.match(r"\[(\d+)\](?:\s*B(\d+)|\s+\(block (\d+)\))?", value, re.IGNORECASE)
    if header and header[1] in mapping:
        bid = mapping[header[1]]
        tagged = header[2] or header[3]
        if tagged is None or int(tagged) == bid:
            return bid if block and tagged else int(header[1])
    return int(value) if value.isdecimal() else value


def decode_first(reply, task):
    reply = reply if isinstance(reply, dict) else {}
    mapping = task["id_to_block"]
    function_ids = reply.get("functions")
    if isinstance(function_ids, list):
        function_ids = [normalize_reference(v, mapping) for v in function_ids]
    block_ids = reply.get("blocks")
    if isinstance(block_ids, list):
        block_ids = [normalize_reference(v, mapping, block=True) for v in block_ids]
    kept, kept_checks = S140.decode_fill(
        {"functions": function_ids}, task["n_func"], KEEP)
    n_blocks = len(task["blocks"])
    shortlist, block_checks = S140.decode_blocks(
        {"blocks": block_ids}, n_blocks, SHORTLIST_LIMIT)
    raw_pairs = reply.get("pairs")
    raw_pairs = raw_pairs if isinstance(raw_pairs, list) else []
    pairs, seen = [], set()
    for raw in raw_pairs[:PAIR_LIMIT]:
        if not isinstance(raw, list) or len(raw) != 5:
            continue
        left, right = (normalize_reference(v, mapping, block=True) for v in raw[:2])
        details = raw[2:]
        if (type(left) is not int or type(right) is not int or left == right
                or not (1 <= left <= n_blocks and 1 <= right <= n_blocks)):
            continue
        fields = ("question", "left_behavior", "right_behavior")
        if not all(isinstance(value, str) and value.strip() for value in details):
            continue
        pair = {key: S140.S.clip(value, 220) for key, value in zip(fields, details)}
        identity = (pair["question"].casefold(), min(left, right), max(left, right))
        if identity in seen:
            continue
        seen.add(identity)
        pairs.append({**pair, "left_block": left, "right_block": right})
    return kept, shortlist, pairs, {
        "functions": kept_checks, "blocks": block_checks, "pairs_returned": len(raw_pairs),
        "pairs_kept": len(pairs),
        "pairs_outside_shortlist": sum(
            p["left_block"] not in shortlist or p["right_block"] not in shortlist for p in pairs),
    }


def render_blocks(task, shortlist, world):
    blocks = {b["block"]: b for b in task["blocks"]}
    budget = task["per_func_tok"]
    rendered = {}
    for bid in shortlist:
        block = blocks[bid]
        path = block["path"]
        source = world.content[path]
        members = []
        for member in block["members"]:
            start, end = member["start"], member["end"]
            body, info = S140.S137.render_exec(source, start, end, budget)
            signature = S140.S.clip(world.read_lines(path, start, start), S140.S.SIG_CHARS)
            head = f"[{member['id']}] {path}:{start}-{end} {member['qname']} :: {signature}"
            assert info["tok"] <= budget
            members.append({"id": member["id"], "text": "\n".join([head, *body]),
                            "tokens": info["tok"], "code_lines": info["code_lines"]})
        rendered[bid] = members
    return rendered


def select_blocks(shortlist, pairs, rendered):
    costs = {bid: sum(member["tokens"] for member in group) for bid, group in rendered.items()}
    readable = {bid for bid, group in rendered.items() if any(m["code_lines"] for m in group)}
    edges = [(p["left_block"], p["right_block"]) for p in pairs]

    def covered(blocks):
        visible = set(blocks) & readable
        return [i for i, (left, right) in enumerate(edges, 1)
                if left in visible and right in visible]

    a = tuple(shortlist[:BLOCK_LIMIT])
    budget = sum(costs[bid] for bid in a)
    b = a
    best = (len(covered(a)), len(a))
    for size in range(2, min(BLOCK_LIMIT, len(rendered)) + 1):
        for selected in combinations(rendered, size):
            if sum(costs[bid] for bid in selected) > budget:
                continue
            score = (len(covered(selected)), size)
            if score > best:
                b, best = selected, score
    return budget, {arm: {"blocks": selected, "readable_blocks": sorted(set(selected) & readable),
                          "complete_pairs": covered(selected),
                          "source_tokens": sum(costs[bid] for bid in selected)}
                    for arm, selected in (("A", a), ("B", b))}


def fill_input(issue, kept, pairs, picked, rendered):
    source = [{"block": bid, "functions": [member["text"] for member in rendered[bid]]}
              for bid in picked]
    pool = [member["id"] for bid in picked for member in rendered[bid] if member["id"] not in kept]
    prompt = SECOND + dump({"issue": issue, "direct_functions": kept,
                            "comparisons": pairs, "source_blocks": source})
    return prompt, pool


def decode_second(reply, pool, task):
    reply = reply if isinstance(reply, dict) else {}
    function_ids = reply.get("functions")
    if isinstance(function_ids, list):
        function_ids = [normalize_reference(v, task["id_to_block"]) for v in function_ids]
    picks, checks = S140.decode_fill(
        {"functions": function_ids}, task["n_func"], task["n_func"])
    eligible = set(pool)
    valid = [vid for vid in picks if vid in eligible]
    return valid[:FILL], {**checks, "out_of_pool": len(picks) - len(valid),
                          "over_fill": max(0, len(valid) - FILL)}


def audit_inputs(tasks):
    frozen, _ = S140.S.load_sample()
    assert [t["iid"] for t in tasks] == frozen
    assert len(tasks) == 48 and sum(len(t["targets_window"]) for t in tasks) == 68
    estimates = [S140.m.estimate(first_input(t)[0]) for t in tasks]
    print(f"frozen={len(tasks)} first_prompt_max={max(estimates)} cap={S140.S.INPUT_CAP}", flush=True)
    if max(estimates) > S140.S.INPUT_CAP:
        raise RuntimeError("First-round input exceeds the frozen input limit")


def prepare(task, shortlist, pairs):
    paired_ids = [p[side] for p in pairs for side in ("left_block", "right_block")]
    candidates = list(dict.fromkeys(shortlist + paired_ids))
    world = None
    try:
        world = S140.P1.P1World(task["iid"], query_mode="single")
        rendered = render_blocks(task, candidates, world)
    finally:
        if world is not None:
            world.close()
        del world
        gc.collect()
    budget, arms = select_blocks(shortlist, pairs, rendered)
    return rendered, budget, arms


def run_task(task, index, client, issue, reply):
    iid = task["iid"]
    kept, shortlist, pairs, first_checks = decode_first(reply, task)
    rendered, budget, arms = prepare(task, shortlist, pairs)
    targets = {item["win_rank"] for item in task["targets_window"]}
    order = ("A", "B") if index % 2 == 0 else ("B", "A")
    prompt_replies = {}
    for arm in order:
        record = arms[arm]
        prompt, pool = fill_input(issue, kept, pairs, record["blocks"], rendered)
        if S140.m.estimate(prompt) > S140.S.INPUT_CAP:
            raise RuntimeError(f"Fill input exceeds the frozen input limit: {iid} {arm}")
        reused = prompt in prompt_replies
        if not reused:
            prompt_replies[prompt] = request_json(client, iid, f"fill_{arm}", prompt, max_tokens=512)
        filled, checks = decode_second(prompt_replies[prompt], pool, task)
        record.update(pool=pool, filled=filled, final=kept + filled, checks=checks,
                      hits=sorted(targets.intersection(kept + filled)),
                      recovered=sorted(targets.intersection(filled)),
                      prompt_sha256=sha256(prompt.encode()).hexdigest(), reused=reused)
    assert arms["B"]["source_tokens"] <= budget == arms["A"]["source_tokens"]
    assert len(arms["B"]["complete_pairs"]) >= len(arms["A"]["complete_pairs"])
    return {"iid": iid, "targets": sorted(targets), "kept": kept, "shortlist": shortlist,
            "pairs": pairs, "source_budget": budget, "first_checks": first_checks,
            "call_order": order, "arms": arms}


def summarise(out, records, requests, elapsed, peak_rss):
    cohort = rows(RUNS / "140-holdout-s3/20261129T1550-arms/rows.jsonl")
    history = {r["iid"]: r for r in cohort}
    arms = {}
    totals = sum(len(r["targets"]) for r in records)
    for arm in ("A", "B"):
        observed = [r["arms"][arm] for r in records]
        hits = sum(len(x["hits"]) for x in observed)
        arms[arm] = {"complete_pairs": sum(len(x["complete_pairs"]) for x in observed),
                     "tasks_with_complete_pair": sum(bool(x["complete_pairs"]) for x in observed),
                     "recovered": sum(len(x["recovered"]) for x in observed),
                     "recall10_hits": hits, "recall10": hits / totals if totals else None,
                     "source_tokens": sum(x["source_tokens"] for x in observed),
                     "full10": sum(len(x["final"]) == KEEP + FILL for x in observed)}
    diffs = [len(r["arms"]["B"]["hits"]) - len(r["arms"]["A"]["hits"]) for r in records]
    up, down = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    ok = [req for req in requests if req["status"] == "ok"]
    result = {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(records),
              "targets_window": totals, "history_140_recall10_hits": sum(
                  len(history[r["iid"]]["b_hit"]) for r in records), "arms": arms,
              "valid_pairs": sum(len(r["pairs"]) for r in records),
              "short_direct_lists": sum(len(r["kept"]) < KEEP for r in records),
              "changed_blocks": sum(r["arms"]["A"]["blocks"] != r["arms"]["B"]["blocks"]
                                    for r in records),
              "up_coverage": sum(len(r["arms"]["B"]["complete_pairs"]) >
                                 len(r["arms"]["A"]["complete_pairs"]) for r in records),
              "gained": sum(len(set(r["arms"]["B"]["hits"]) - set(r["arms"]["A"]["hits"]))
                            for r in records),
              "lost": sum(len(set(r["arms"]["A"]["hits"]) - set(r["arms"]["B"]["hits"]))
                          for r in records),
              "paired_recall10": {"up": up, "down": down, "same": len(diffs) - up - down,
                                  "sign_p": S140._sign_test(up, down)},
              "requests": {"attempts": len(requests), "ok": len(ok),
                           "by_stage": {stage: sum(r["stage"] == stage for r in ok)
                                        for stage in ("first", "fill_A", "fill_B")},
                           "identical_fill_reused": sum(r["arms"]["A"]["prompt_sha256"] ==
                                                        r["arms"]["B"]["prompt_sha256"]
                                                        for r in records),
                           "finish_length": sum(r.get("finish_reason") == "length" for r in ok),
                           "prompt_tokens": sum(r.get("prompt_tokens") or 0 for r in ok),
                           "completion_tokens": sum(r.get("completion_tokens") or 0 for r in ok)},
              "elapsed_s_this_invocation": round(elapsed, 1), "sampled_peak_rss_mib": peak_rss}
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(dump(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--check-inputs", action="store_true")
    args = parser.parse_args()
    memguard.watch(S140.S.RSS_LIMIT)
    tasks = S140.load_precheck(PRECHECK)
    audit_inputs(tasks)
    if args.check_inputs:
        return

    out = args.outdir or RUNS / EXPERIMENT / f"{S140.ts()}-arms"
    out.mkdir(parents=True, exist_ok=True)
    row_file = out / "rows.jsonl"
    records = rows(row_file)
    done = {r["iid"] for r in records}
    assert len(done) == len(records) and done <= {t["iid"] for t in tasks}
    print(f"out={out} done={len(done)}/{len(tasks)} model={S140.MODEL}", flush=True)
    begin = time.monotonic()
    peak = memguard.rss_mb()
    client = S140.Client(out)
    try:
        todo = [(index, task) for index, task in enumerate(tasks) if task["iid"] not in done]
        for start in range(0, len(todo), BATCH_SIZE):
            batch = []
            for index, task in todo[start:start + BATCH_SIZE]:
                print(f"first {index + 1}/{len(tasks)} {task['iid']}", flush=True)
                prompt, issue = first_input(task)
                reply = request_json(client, task["iid"], "first", prompt, max_tokens=1800)
                batch.append((index, task, issue, reply))
            for index, task, issue, reply in batch:
                row = run_task(task, index, client, issue, reply)
                S140.append(row_file, row)
                records.append(row)
                rss = memguard.check(S140.S.RSS_LIMIT, task["iid"])
                peak = max(peak, rss)
                counts = [len(row["arms"][arm]["complete_pairs"]) for arm in ("A", "B")]
                hits = [len(row["arms"][arm]["hits"]) for arm in ("A", "B")]
                print(f"  done={len(records)}/{len(tasks)} pairs={counts} hits={hits} "
                      f"rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
                      f"elapsed={time.monotonic() - begin:.0f}s", flush=True)
    finally:
        client.close()
        summarise(out, records, rows(out / "requests.jsonl"), time.monotonic() - begin, round(peak, 1))


if __name__ == "__main__":
    main()
