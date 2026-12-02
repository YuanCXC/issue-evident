"""Run a paired responsibility instruction comparison on identical frozen source."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import statistics
import time
import warnings
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S150 = load("s150", "2026-12-01-s3-matched-excerpt-control.py")
R159 = load("r159", "2026-12-02-s3-gold-replay.py")
S149, S148, S142, S140 = S150.S149, S150.S148, S150.S142, S150.S140
S153, S146, S127 = R159.S153, R159.S146, R159.S127
memguard = S150.memguard
EXPERIMENT = "160-s3-behavior-ownership"
PREVIOUS = S142.RUNS / "150-s3-matched-excerpt-control/20261201T001000-arms"
GOLD = S142.RUNS / "159-s3-gold-audit/20261202T111112-offline"
ARMS = ("A", "B")
STRONG_HITS = 58
STRONG_TARGETS = 74
PREFIX = {
    "A": S149.TEXT,
    "B": (
        "Find up to 3 additional Python functions whose implementation needs to change. "
        "First state the concrete behavior the issue asks to change. One reported observation is sufficient. "
        "Check which of the seven already selected functions own the implementation of each required behavior, even when the current implementation is wrong. "
        "The function that passes parameters and the function that observes the result may be relevant, "
        "but choose the function responsible for producing the required behavior. "
        "Use the source evidence and add candidates responsible for required behavior whose implementation is not already covered "
        "by the selected functions. Do not reselect an already selected function. "
        "An omitted source excerpt does not exclude that function. Return one short JSON object. "
        "Put at most three concrete behavior checks and the IDs of any already selected owners first, "
        "then choose up to three IDs from Candidates. For example "
        '{"behavior_owners":[{"behavior":"brief behavior","selected_ids":[27]}],"functions":[12,37,69]}.\n\n'
    ),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def packet_path(out, iid):
    return out / "preflight" / f"{iid}.json.gz"


def read_packet(out, iid):
    with gzip.open(packet_path(out, iid), "rt", encoding="utf-8") as stream:
        return json.load(stream)


def snapshot_excerpt(lines, span):
    lo, col, hi, end = span
    if lo == hi:
        return lines[lo - 1][col:end]
    return "\n".join([lines[lo - 1][col:], *lines[lo:hi-1], lines[hi-1][:end]])


def anchor_block(meta, source, first, allowance):
    rows = ["Already selected (in order)\n"]
    for vid in first:
        member = meta[vid-1]
        path, qname = member["path"], member["qname"]
        body = S127._raw_lines(meta, vid-1, source, allowance)[0] if allowance else []
        first_line = source.read_lines(path, member["start"], member["start"]).strip()
        rows.append(f"[{vid}] {path}:{member['start']}-{member['end']} {qname} :: {S127.clip(first_line, S127.SIG_CHARS)}\n")
        if body:
            rows.append("\n".join(body) + "\n")
    return "".join(rows)


def pack(iid, world, issue, terms, first, prior, original):
    files = prior["files"]
    meta = R159.fast_window(world, set(files), terms)
    source = R159.WindowSource(world, files)
    keys = [(m["path"], m["qname"]) for m in meta]
    assert S146.sha(json.dumps(keys, ensure_ascii=False)) == prior["window_order_sha256"], iid
    assert world.snapshot_id == prior["snapshot_id"] == original["snapshot_id"], iid
    kept = first["kept"]
    assert len(kept) == len(set(kept)) == 7 and kept == original["kept"]
    assert [keys[i-1] for i in kept] == [tuple(k) for k in prior["picks"]["A"][:7]], iid
    assert first["prompt_sha256"] == prior["prompt_sha256"]["A"] == original["source_prompt_sha256"], iid
    order = original["candidate_ids"]
    assert set(order) == set(range(1, len(keys)+1)) - set(kept) and len(order) == len(set(order))
    headers = {i: (keys[i-1][0], S140.S135.scope_key(*keys[i-1])[1], keys[i-1][1].rsplit(".", 1)[-1]) for i in order}
    excerpts = {}
    for i, _kind, lo, col, hi, end, cost, _other in original["arms"]["B"]["excerpts"]:
        text = snapshot_excerpt(source.lines[keys[i-1][0]], (lo, col, hi, end))
        assert len(S140.m.ENCODING.encode_ordinary(" | " + text)) == cost, (iid, i)
        excerpts[i] = {"text": text}
    previous = S149.prompt_for(issue, order, headers, excerpts)
    assert S146.sha(previous) == original["arms"]["B"]["prompt_sha256"], iid
    assert previous.startswith(S149.TEXT)
    body = previous.removeprefix(S149.TEXT)
    cap = original["input_cap"]
    allowance = S150.EXTRA // len(kept)
    allowance = min(allowance, original["per_function_excerpt_cap"] + 48)
    while True:
        anchors = anchor_block(meta, source, kept, allowance)
        # Anchors are in a separate section and the historical issue and candidate text are byte-identical.
        common = anchors + "\n" + body
        prompts = {arm: PREFIX[arm] + common for arm in ARMS}
        estimates = {arm: S140.m.estimate(prompt) for arm, prompt in prompts.items()}
        if max(estimates.values()) <= cap:
            break
        if not allowance:
            raise ValueError(f"Frozen inputs do not fit {iid}: {estimates} > {cap}")
        allowance = max(0, allowance - max(1, (max(estimates.values()) - cap + 6)//7))
    metadata = {"iid": iid, "snapshot_id": world.snapshot_id, "keys": keys, "kept": kept, "candidates": order,
                "candidate_excerpt_count": len(excerpts), "anchor_source_allowance": allowance, "input_cap": cap,
                "estimate": estimates, "historical_source_sha256": S146.sha(previous), "shared_sha256": S146.sha(common),
                "prompt_sha256": {arm: S146.sha(prompt) for arm, prompt in prompts.items()}}
    return {"inputs": common, **metadata}


def prepare(out, sample):
    ids = sample["sample"]
    old = S153.indexed(PREVIOUS / "preflight/rows.jsonl")
    replay_file = GOLD / "replay/rows.jsonl"
    replay = S153.indexed(replay_file)
    assert read_json(replay_file.with_name("freeze.json"))["rows_sha256"] == S153.text_hash(replay_file)
    issues = S153.load_issues(ids)
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            item = read_packet(out, iid)
            assert done[iid]["shared_sha256"] == S146.sha(item["inputs"])
            continue
        world = None
        try:
            issue = issues[iid]
            world = S140.P1.P1World(iid, query_mode="single")
            packet = pack(iid, world, issue, S140.P0.tokenize_text(issue), sample["first"][iid], replay[iid], old[iid])
            target = packet_path(out, iid)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(json.dumps(packet, ensure_ascii=False).encode("utf-8"), mtime=0))
            tmp.replace(target)
            S140.append(path, {k: v for k, v in packet.items() if k not in ("inputs", "keys", "candidates")})
        finally:
            if world is not None:
                world.close()
            del world
            if memguard.rss_mb() > 1000:
                R159.file_functions.cache_clear()
            gc.collect()
        S150.progress("preflight", n, iid, started)
    prepared = S153.clean_stage(path, ids)
    assert set(prepared) == set(ids)
    stats = {"tasks": len(prepared), "rows_sha256": S153.text_hash(path), "max_input_cap": max(r["input_cap"] for r in prepared.values()),
             "identical_shared_input": len(prepared), "historic_150_B_hashes_verified": len(prepared),
             "estimate_total": {arm: sum(r["estimate"][arm] for r in prepared.values()) for arm in ARMS},
             "candidate_excerpts": sum(r["candidate_excerpt_count"] for r in prepared.values())}
    S153.freeze_file(path.with_name("freeze.json"), stats)
    print(json.dumps(stats), flush=True)


def owner_checks(text, kept):
    try:
        response = json.loads(text)
    except ValueError:
        return []
    if not isinstance(response, dict) or not isinstance(response.get("behavior_owners"), list):
        return []
    result = []
    for item in response["behavior_owners"][:3]:
        if not isinstance(item, dict) or not isinstance(item.get("behavior"), str) or not isinstance(item.get("selected_ids"), list):
            continue
        result.append({"behavior": item["behavior"], "selected_ids": [v for v in item["selected_ids"] if type(v) is int and v in kept]})
    return result


def run(out, sample):
    prepared = out / "preflight/rows.jsonl"
    assert read_json(prepared.with_name("freeze.json"))["rows_sha256"] == S153.text_hash(prepared)
    metadata = S153.indexed(prepared)
    ids = sample["sample"]
    assert set(metadata) == set(ids)
    log = out / "responses/rows.jsonl"
    done = S153.clean_stage(log, ids)
    gate = None
    started = time.monotonic()
    events = []
    for offset in range(0, len(ids), S150.BATCH):
        batch = out / f"batch-{offset // S150.BATCH + 1}"
        batch.mkdir(exist_ok=True)
        client = S148.SingleAttemptClient(batch)
        if gate is not None:
            client.gate = gate
        gate = client.gate
        try:
            for n, iid in enumerate(ids[offset:offset+S150.BATCH], offset+1):
                if iid in done:
                    continue
                packet = read_packet(out, iid)
                assert S146.sha(packet["inputs"]) == metadata[iid]["shared_sha256"]
                order = ARMS if n % 2 else ARMS[::-1]
                row = {"iid": iid, "kept": packet["kept"], "arm_order": order, "arms": {}}
                print(f"pair {n}/{len(ids)} {iid} order={','.join(order)}", flush=True)
                for arm in order:
                    prompt = PREFIX[arm] + packet["inputs"]
                    assert S146.sha(prompt) == metadata[iid]["prompt_sha256"][arm]
                    event = client.once(iid, arm, prompt)
                    result = S149.decode(event.get("text", ""), packet["candidates"])
                    row["arms"][arm] = {**result, "request_id": event["request_id"], "status": event["status"],
                                        "finish_reason": event.get("finish_reason"), "final": row["kept"] + result["picked"]}
                    if arm == "B":
                        row["arms"][arm]["behavior_owners"] = owner_checks(event.get("text", ""), row["kept"])
                S140.append(log, row)
                S150.progress("requests", n, iid, started)
            events.extend(client.events)
        finally:
            client.close()
    assert len(events) == 2*len(ids) and len({(e["iid"], e["stage"]) for e in events}) == len(events)
    S153.freeze_file(log.with_name("freeze.json"), {"tasks": len(ids), "calls": len(events), "rows_sha256": S153.text_hash(log)})


def score(out, sample):
    gold = R159.frozen_gold(GOLD)
    ids = sample["sample"]
    path = out / "responses/rows.jsonl"
    assert read_json(path.with_name("freeze.json"))["rows_sha256"] == S153.text_hash(path)
    previous = S153.clean_stage(path, ids)
    assert set(previous) == set(ids)
    done = S153.clean_stage(out / "rows.jsonl", ids)
    for iid in ids:
        if iid in done:
            continue
        r = previous[iid]
        packet = read_packet(out, iid)
        targets = {tuple(k) for k in gold[iid]["targets"]}
        keys = [tuple(k) for k in packet["keys"]]
        direct = {keys[i-1] for i in r["kept"]} & targets
        hits = {}
        for arm in ARMS:
            picked = r["arms"][arm]["picked"]
            assert len(picked) <= 3 and set(picked) <= set(packet["candidates"])
            final = [keys[i-1] for i in r["arms"][arm]["final"]]
            hits[arm] = targets & set(final)
            r["arms"][arm].update(final_keys=final, hits=sorted(hits[arm]), recovered=sorted(hits[arm]-direct))
        S140.append(out / "rows.jsonl", {**r, "targets_window": sorted(targets & set(keys)), "targets_full": len(targets),
                      "direct_hits": sorted(direct), "B_gained": sorted(hits["B"]-hits["A"]), "B_lost": sorted(hits["A"]-hits["B"])})
    rows = list(S153.jsonl(out / "rows.jsonl"))
    events = [r for i in range(1, 3) for r in S153.jsonl(out / f"batch-{i}/requests.jsonl")]
    assert len(rows) == len(ids) and len(events) == 2*len(ids)
    first_input = sum(v["prompt_tokens"] for v in sample["first"].values())
    first_output = sum(v["completion_tokens"] for v in sample["first"].values())
    window = sum(len(r["targets_window"]) for r in rows)
    full = sum(r["targets_full"] for r in rows)
    assert window == STRONG_TARGETS
    gained = sum(len(r["B_gained"]) for r in rows)
    lost = sum(len(r["B_lost"]) for r in rows)
    contrasts = [len(r["B_gained"]) - len(r["B_lost"]) for r in rows]
    arms = {}
    for arm in ARMS:
        counts = [r["arms"][arm] for r in rows]
        event = [e for e in events if e["stage"] == arm]
        hit = sum(len(r["hits"]) for r in counts)
        input_tokens, output_tokens = (sum(e.get(f"{stem}_tokens") or 0 for e in event) for stem in ("prompt", "completion"))
        arms[arm] = {"hits": hit, "window_recall_at_10": hit/window, "full_recall_at_10": hit/full, "requests": len(event),
                     "recovered": sum(len(r["recovered"]) for r in counts), "status": dict(Counter(e["status"] for e in event)),
                     "responses_3_ids": sum(len(r["picked"]) == 3 for r in counts), "finish_length": sum(e.get("finish_reason") == "length" for e in event),
                     "second_input_tokens": input_tokens, "second_output_tokens": output_tokens,
                     "two_call_total_tokens": first_input+first_output+input_tokens+output_tokens}
    result = {"tasks": len(rows), "model": S140.MODEL, "new_requests": len(events), "issue_executions": 0,
              "gold_window": window, "gold_full": full, "first_hits": sum(len(r["direct_hits"]) for r in rows),
              "shared_first_input_tokens": first_input, "shared_first_output_tokens": first_output, "arms": arms,
              "B_vs_A": {"gained": gained, "lost": lost, "net": gained-lost,
                         "up": sum(x>0 for x in contrasts), "down": sum(x<0 for x in contrasts), "same": contrasts.count(0)},
              "B_behavior_checks": sum(bool(r["arms"]["B"]["behavior_owners"]) for r in rows),
              "strong_reference": {"hits": STRONG_HITS, "window": STRONG_TARGETS},
              "gates": {"B_vs_A_positive": gained > lost, "B_beats_strong_reference": arms["B"]["hits"] > STRONG_HITS},
              "sample_median_second_latency_s": statistics.median(e["latency_s"] for e in events)}
    S153.freeze_file(out / "summary.json", result)
    print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "run", "score"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    args.outdir.mkdir(parents=True, exist_ok=True)
    sample = read_json(PREVIOUS / "sample.json")
    assert len(sample["sample"]) == len(set(sample["sample"])) == 96
    previous_freeze = read_json(PREVIOUS / "preflight/freeze.json")
    assert S153.text_hash(PREVIOUS / "preflight/rows.jsonl") == previous_freeze["rows_sha256"]
    S153.freeze_file(args.outdir / "sample.json", {"ids": sample["sample"], "first": sample["first"],
                     "inputs": {p.relative_to(ROOT).as_posix(): S153.text_hash(p) for p in
                                (PREVIOUS / "sample.json", PREVIOUS / "preflight/rows.jsonl", GOLD / "gold/freeze.json",
                                 GOLD / "replay/freeze.json", Path(__file__).resolve())}})
    {"prepare": prepare, "run": run, "score": score}[args.phase](args.outdir, sample)


if __name__ == "__main__":
    main()
