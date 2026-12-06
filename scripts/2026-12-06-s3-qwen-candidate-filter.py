"""Run Qwen screening and small-slate function localization on frozen evidence."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import random
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "budgeted_query", ROOT / "scripts/2026-12-06-s3-budgeted-query-plan.py"
)
S191 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S191)
S190, R189, S125, R165 = S191.S190, S191.R189, S191.S125, S191.R165
memguard = S191.memguard
EXPERIMENT = "195-s3-qwen-candidate-filter"
CHECKED = R189.RUNS / "194-s3-behavior-evidence-planning/20261206-bound-verified"
SEED = 20261206195
DEV_SIZE = 24
RESERVOIR = 48
SCREEN_WIDTH = 18
CONTEST_WIDTH = 16
MAX_OUTPUT = 384
RAM_MIB = 1200
ARMS = ("contest", "screen")
RATES = {"contest": 1, "screen": 2}
SCREEN_TEXT = (
    "Filter the Python function candidates for the reported issue. Select the eighteen "
    "most plausible locations requiring edits. Favor evidence that a function owns or "
    "directly changes the reported behavior. Keep competing explanations when appropriate. "
    "Use the given source and issue as evidence. Copy the candidate IDs. Return one JSON "
    "object with only a locations array of eighteen distinct candidate ID strings.\n"
)
FINAL_TEXT = (
    "Locate the ten Python functions most likely to require edits for the issue. Inspect "
    "the given source, including the code that determines the reported behavior. Copy "
    "candidate identifiers exactly. Return one JSON object with only a locations array "
    "of ten distinct candidate ID strings ranked by likelihood of needing an edit.\n"
)
CONTEST_TEXT = (
    "Review the current ten proposed edit locations for this Python issue against the "
    "challengers. All of the original ten can be reconsidered. Replace a current location "
    "only when a challenger has stronger direct evidence of needing an edit for the "
    "reported behavior. Keep the other locations. Every replacement must identify a "
    "source line in the challenger that supports the edit. Return one JSON object with "
    "only a replacements array. Each entry contains out (a current ID), in (a challenger "
    "ID), and line (the supporting source line number in the challenger). Return an "
    "empty array if the current list is preferable. Each ID can be used in at most one "
    "replacement.\n"
)


def cited_rows(row):
    return [[n, raw] for n, raw in enumerate(row["src"].splitlines(), row["start"]) if raw.strip()]


def block_rows(card):
    numbered = [line.partition(": ") for line in card["text"].splitlines()[1:] if line]
    rows = [[int(number), raw] for number, delim, raw in numbered if delim]
    assert [n for n, _ in rows] == card["source_lines"]
    return rows


def evidence(case, baseline, rank, checked, caps):
    original = {R189.key(row): row for row in reversed(baseline["cand"]["B"])}
    order = list(dict.fromkeys(R189.key(row) for row in baseline["cand"]["B"]))
    chosen = [tuple(key) for key in case["arms"]["B"]["final"]]
    assert len(chosen) == len(set(chosen)) == 10 and set(chosen) <= original.keys()
    by_key = {tuple(c["key"]): c for c in checked["library"][:len(checked["bound"])]}
    first = [o["id"] for o in checked["options"]][:3]
    actual = next((p["arms"]["behavior"] for p in checked["plans"] if p["options"] == first), None)
    behavior = {}
    if actual:
        for node in actual["cards"]:
            item = checked["library"][node]
            key = tuple(item["key"])
            if key not in original:
                behavior[key] = item
    tail = [tuple(item["key"][:2]) for item in rank["next"] if tuple(item["key"][:2]) in by_key]
    universe = list(dict.fromkeys([*order, *tail, *behavior]))[:RESERVOIR]
    assert set(chosen) <= set(universe) and len(universe) >= SCREEN_WIDTH
    outside = []
    for pool in ([k for k in order if k not in chosen], tail, list(behavior)):
        eligible = [k for k in pool if k not in chosen and k not in outside]
        outside.extend(eligible[:2])
    eligible = [k for k in universe if k not in chosen and k not in outside]
    outside.extend(eligible[:CONTEST_WIDTH - len(chosen) - len(outside)])
    assert len(outside) + len(chosen) == CONTEST_WIDTH
    universe = list(dict.fromkeys([*universe, *outside]))
    assert len(universe) <= RESERVOIR
    cards, ids = {}, {}
    for n, key in enumerate(universe, 1):
        label = "LOC_" + R189.letter_id(n)
        ids[key] = label
        if key in original:
            lines = cited_rows(original[key])
        else:
            lines = block_rows(behavior.get(key) or by_key[key])
        assert lines and all(line.strip() for _, line in lines)
        cards[label] = {"id": label, "path": key[0], "function": key[1], "source": lines}
    selected = [ids[k] for k in chosen]
    extras = [ids[k] for k in outside]
    return {
        "cards": cards, "prior": selected, "extras": extras,
        "universe": [ids[k] for k in universe],
        "contest_before": len(set(order) | set(outside)),
        "rule": [[*k] for k in order[:10]], "prior_hits_input": [list(key) for key in chosen],
        "prior_completion_slots": case["arms"]["B"]["filled"],
        "historical_s3_tokens": caps["prompt_tokens"] + caps["completion_tokens"],
    }


def display(card):
    return {"id": card["id"], "path": card["path"], "function": card["function"],
            "source": "\n".join(f"{n}: {line}" for n, line in card["source"])}


def render(packet, stage, allow=None):
    if stage == "contest":
        ids = [*packet["prior"], *packet["extras"]]
        buckets = {"current": packet["prior"], "challengers": packet["extras"]}
        prefix = CONTEST_TEXT
    elif stage == "filter":
        ids = list(packet["universe"])
        buckets = {}
        prefix = SCREEN_TEXT
    else:
        ids = list(allow)
        buckets = {}
        prefix = FINAL_TEXT
    random.Random(f"{SEED}-{packet['iid']}-{stage}").shuffle(ids)
    body = {"issue": packet["issue"], **buckets, "candidates": [display(packet["cards"][key]) for key in ids]}
    return prefix + R189.encode_json(body)


def prepare(out):
    base = R189.read_jsonl(R189.SOURCES["base"])
    old = R189.read_jsonl(R189.SOURCES["historic"])
    ranks = R189.read_jsonl(R189.SOURCES["rank"])
    verified = R189.read_jsonl(CHECKED / "rows.jsonl")
    with S190.HISTORY.open(encoding="utf-8") as stream:
        hist = {r["iid"]: r for line in stream if (r := json.loads(line))["stage"] == "B" and r["status"] == "ok"}
    ids = sorted(base)
    freeze194 = json.loads((CHECKED / "freeze.json").read_text(encoding="utf-8"))
    assert sha256((CHECKED / "rows.jsonl").read_bytes()).hexdigest() == freeze194["rows_sha256"]
    assert len(ids) == 299 and base.keys() == old.keys() == ranks.keys() == hist.keys() == verified.keys()
    dev = sorted(random.Random(SEED).sample(ids, DEV_SIZE))
    R189.freeze_json(out / "manifest.json", {
        "experiment": EXPERIMENT, "ids": ids, "dev": dev, "seed": SEED, "model": S125.MODEL,
        "widths": {"contest": CONTEST_WIDTH, "before_screen": RESERVOIR, "screen": SCREEN_WIDTH},
        "limit": MAX_OUTPUT, "source_freeze_sha256": freeze194["rows_sha256"],
        "prior_sha256": sha256(S190.HISTORY.read_bytes()).hexdigest(),
        "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "gold_used_for_selection": False, "issue_executions": 0,
    })
    destination = out / "inputs.jsonl"
    complete = R189.read_jsonl(destination)
    assert complete.keys() <= base.keys()
    for iid, row in complete.items():
        assert sha256((out / "packets" / f"{iid}.json.gz").read_bytes()).hexdigest() == row["packet_sha256"]
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    elapsed = time.monotonic()
    for n, iid in enumerate((i for i in ids if i not in complete), len(complete) + 1):
        local = R189.read_packet("local", iid)
        payload = (CHECKED / "packets" / f"{iid}.json.gz").read_bytes()
        assert sha256(payload).hexdigest() == verified[iid]["packet_sha256"]
        source = json.loads(gzip.decompress(payload))
        assert source["snapshot_id"] == local["snapshot_id"] == ranks[iid]["snapshot_id"]
        reference = S125.build_prompt(local["issue"], S125.present(base[iid]["cand"]["B"], iid))
        assert hist[iid]["prompt_sha256"] == R189.digest(reference), iid
        assert hist[iid]["prompt_tokens"] == meter.prompt(reference), iid
        packet = evidence(old[iid], base[iid], ranks[iid], source, hist[iid])
        packet.update(iid=iid, issue=local["issue"], snapshot_id=local["snapshot_id"])
        packfile = out / "packets" / f"{iid}.json.gz"
        R189.write_packet(packfile, packet)
        estimate = {stage: meter.prompt(render(packet, stage)) for stage in ("contest", "filter")}
        # Reserve a terminal upper estimate using the longest 18 candidate cards.
        sizes = {key: meter.count(R189.encode_json(display(card))) for key, card in packet["cards"].items()}
        upper = sorted(packet["universe"], key=lambda k: (-sizes[k], k))[:SCREEN_WIDTH]
        estimate["final"] = meter.prompt(render(packet, "final", upper)) + 128
        S125.append(destination, {
            "iid": iid, "packet_sha256": sha256(packfile.read_bytes()).hexdigest(), "estimates": estimate,
            "width": len(packet["universe"]), "rule": packet["rule"],
        })
        del packet, payload, source, local
        gc.collect()
        rss = memguard.check(RAM_MIB, iid)
        if n % 25 == 0 or n == len(ids):
            print(f"prepared {n}/{len(ids)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-elapsed:.1f}s", flush=True)
    assert R189.read_jsonl(destination).keys() == set(ids)
    R189.freeze_json(out / "input-freeze.json", {"rows_sha256": sha256(destination.read_bytes()).hexdigest()})


def checked_inputs(out):
    rows_file = out / "inputs.jsonl"
    freeze = json.loads((out / "input-freeze.json").read_text(encoding="utf-8"))
    assert sha256(rows_file.read_bytes()).hexdigest() == freeze["rows_sha256"]
    return R189.read_jsonl(rows_file)


def read_case(out, iid, rows):
    payload = (out / "packets" / f"{iid}.json.gz").read_bytes()
    assert sha256(payload).hexdigest() == rows[iid]["packet_sha256"]
    return json.loads(gzip.decompress(payload))


def load_response(event, field):
    if event["status"] != "ok":
        return []
    try:
        data = json.loads(event.get("text", ""))
    except (ValueError, TypeError):
        return []
    value = data.get(field) if isinstance(data, dict) else None
    return value if isinstance(value, list) else []


def choose(event, candidates, limit):
    reply = load_response(event, "locations")
    legal = set(candidates)
    valid = list(dict.fromkeys(k for k in reply[:limit] if isinstance(k, str) and k in legal))
    results = list(dict.fromkeys([*valid, *candidates]))[:limit]
    assert len(results) == limit
    return results, {"valid": len(valid), "returned": len(reply), "filled": limit - len(valid)}


def replacements(event, packet):
    old, new = set(packet["prior"]), set(packet["extras"])
    accepted, rejected = {}, 0
    seen = set()
    reply = load_response(event, "replacements")
    for move in reply:
        if not isinstance(move, dict):
            rejected += 1
            continue
        src, dest, line = move.get("out"), move.get("in"), move.get("line")
        if (not isinstance(src, str) or src not in old or src in accepted
                or not isinstance(dest, str) or dest not in new or dest in seen
                or type(line) is not int
                or line not in {n for n, _ in packet["cards"][dest]["source"]}):
            rejected += 1
            continue
        accepted[src] = (dest, line)
        seen.add(dest)
    final = [accepted[k][0] if k in accepted else k for k in packet["prior"]]
    assert len(final) == len(set(final)) == 10
    moves = [[src, dest, line] for src, (dest, line) in accepted.items()]
    return final, {"accepted": moves, "rejected": rejected, "proposed": len(reply)}


def evaluate(client, meter, rows, out, iid, arm):
    packet = read_case(out, iid, rows)
    events = []

    def request(name, allowed=None):
        prompt = render(packet, name, allowed)
        estimate = meter.prompt(prompt)
        bound = rows[iid]["estimates"][name]
        assert estimate <= bound if name == "final" else estimate == bound, (iid, name)
        event = client.once(iid, name, prompt, estimate)
        events.append(event)
        return event

    if arm == "contest":
        terminal = [*packet["prior"], *packet["extras"]]
        final, choices = replacements(request("contest"), packet)
        initial = packet["contest_before"]
    else:
        terminal, first = choose(request("filter"), packet["universe"], SCREEN_WIDTH)
        final, last = choose(request("final", terminal), terminal, 10)
        choices = {"screen": first, "final": last}
        initial = len(packet["universe"])
    identities = lambda labels: [[packet["cards"][k]["path"], packet["cards"][k]["function"]] for k in labels]
    record = {
        "iid": iid, "arm": arm, "before": initial, "terminal_width": len(terminal),
        "terminal": identities(terminal), "final": identities(final), "rule": packet["rule"],
        "prior_final": packet["prior_hits_input"], "historic_fill": packet["prior_completion_slots"],
        "votes": choices,
        "requests": [event["request_id"] for event in events],
        "status": [event["status"] for event in events],
        "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in events),
        "completion_tokens": sum(e.get("completion_tokens") or 0 for e in events),
        "terminal_prompt_tokens": events[-1].get("prompt_tokens"),
        "estimated_inputs": sum(e["estimated_prompt_tokens"] for e in events),
        "historical_tokens_reused": packet["historical_s3_tokens"] if arm == "contest" else 0,
        "full_calls": 3,
    }
    assert len(record["final"]) == len(set(map(tuple, record["final"]))) == 10
    assert record["terminal_width"] in (CONTEST_WIDTH, SCREEN_WIDTH)
    assert record["terminal_width"] < record["before"]
    return record


def run(out, phase, arm=None):
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    rows = checked_inputs(out)
    assert S125.MODEL == manifest["model"] == "Qwen/Qwen3-8B"
    if phase == "pilot":
        jobs = [(iid, mode) for n, iid in enumerate(manifest["dev"])
                for mode in (ARMS if n % 2 else ARMS[::-1])]
        mapping = {mode: manifest["dev"] for mode in ARMS}
    else:
        jobs = [(iid, arm) for iid in manifest["ids"]]
        mapping = {arm: manifest["ids"]}
    # Reserve the input bound and output allowance for every stage that can run.
    limits = []
    for mode, pool in mapping.items():
        for name in (("contest",) if mode == "contest" else ("filter", "final")):
            limits.append(sum(rows[iid]["estimates"][name] + MAX_OUTPUT for iid in pool))
    R165.P.SYSTEM, R165.P.MAX_OUTPUT, R165.P.CAP = S125.SYSTEM, MAX_OUTPUT, max(limits)
    for mode in mapping:
        (out / mode).mkdir(exist_ok=True)
    previous = {mode: R189.read_jsonl(out / mode / "rows.jsonl") for mode in mapping}
    jobs = [pair for pair in jobs if pair[0] not in previous[pair[1]]]
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    client = R165.Client(out)
    started = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=R165.WORKERS) as executor:
            futures = [executor.submit(evaluate, client, meter, rows, out, iid, mode) for iid, mode in jobs]
            for n, future in enumerate(as_completed(futures), 1):
                row = future.result()
                S125.append(out / row["arm"] / "rows.jsonl", row)
                if n % 8 == 0 or n == 1 or n == len(futures):
                    rss = memguard.check(RAM_MIB, row["iid"])
                    print(f"finished {n}/{len(futures)} {row['arm']} {row['status']} rss={rss:.0f} MiB "
                          f"cache={len(S125.P0.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    finally:
        client.close()
    assert all(R189.read_jsonl(out / mode / "rows.jsonl").keys() == set(pool) for mode, pool in mapping.items())


def score(out, phase, arm=None):
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    full = phase == "full-score"
    ids = set(manifest["ids"] if full else manifest["dev"])
    holdout = ids - set(manifest["dev"])
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    assert ids <= gold.keys() and len(gold) == 299
    summary = {"tasks": len(ids), "gold": sum(len(gold[iid]["targets"]) for iid in ids),
               "model": manifest["model"], "arms": {}, "issue_executions": 0}
    for mode in ((arm,) if full else ARMS):
        rows = R189.read_jsonl(out / mode / "rows.jsonl")
        assert ids <= rows.keys()
        count = Counter()
        records = []
        for iid in sorted(ids):
            row = rows[iid]
            y = set(map(tuple, gold[iid]["targets"]))
            hits = y & set(map(tuple, row["final"]))
            rule = y & set(map(tuple, row["rule"]))
            prior = y & set(map(tuple, row["prior_final"]))
            cover = y & set(map(tuple, row["terminal"]))
            assert hits <= cover
            count.update({"hits": len(hits), "rules": len(rule), "prior": len(prior), "coverage": len(cover),
                          "new_vs_prior": len(hits-prior), "lost_vs_prior": len(prior-hits),
                          "new_vs_rule": len(hits-rule), "lost_vs_rule": len(rule-hits),
                          "up_vs_rule": len(hits)>len(rule), "down_vs_rule": len(hits)<len(rule)})
            if iid in holdout:
                count.update({"holdout_hits": len(hits), "holdout_rules": len(rule), "holdout_gold": len(y)})
            records.append({"iid": iid, "targets": sorted(y), "hits": sorted(hits), "rule_hits": sorted(rule),
                            "prior_hits": sorted(prior), "covered": sorted(cover),
                            "width": row["terminal_width"], "before": row["before"]})
        selected = [rows[i] for i in ids]
        info = dict(count)
        info.update(
            recall=info["hits"] / summary["gold"],
            relative_gain=(info["hits"] / info["rules"] - 1) if info["rules"] else None,
            percentage_point_gain=100 * (info["hits"]-info["rules"]) / summary["gold"],
            target_hits=(11 * info["rules"] + 9) // 10,
            before_median=statistics.median(r["before"] for r in selected),
            terminal_median=statistics.median(r["terminal_width"] for r in selected),
            terminal_max=max(r["terminal_width"] for r in selected),
            new_requests=sum(len(r["requests"]) for r in selected),
            non_ok=sum(s != "ok" for r in selected for s in r["status"]),
            prompt_tokens=sum(r["prompt_tokens"] for r in selected),
            completion_tokens=sum(r["completion_tokens"] for r in selected),
            historical_tokens_reused=sum(r["historical_tokens_reused"] for r in selected),
            changed_cases=sum(r["prior_final"] != r["final"] for r in selected),
            changed_sets=sum(set(map(tuple,r["prior_final"])) != set(map(tuple,r["final"])) for r in selected),
            terminal_input_median=statistics.median(
                [r["terminal_prompt_tokens"] for r in selected if r["terminal_prompt_tokens"] is not None] or [0]
            ),
        )
        if full:
            info["holdout_relative_gain"] = info["holdout_hits"] / info["holdout_rules"] - 1
        summary["arms"][mode] = info
        R189.freeze_json(out / mode / f"{phase}.json", {"records": records, "summary": info})
    if not full:
        summary["selected"] = max(ARMS, key=lambda mode: (
            summary["arms"][mode]["hits"], -summary["arms"][mode]["terminal_max"], -RATES[mode],
        ))
    R189.freeze_json(out / (f"full-{arm}.json" if full else "pilot.json"), summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "pilot", "pilot-score", "full", "full-score"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--arm", choices=ARMS)
    args = parser.parse_args()
    memguard.watch(RAM_MIB)
    if args.stage == "prepare":
        prepare(args.out)
    elif args.stage == "pilot":
        run(args.out, args.stage)
    elif args.stage == "pilot-score":
        score(args.out, args.stage)
    else:
        selected = json.loads((args.out / "pilot.json").read_text(encoding="utf-8"))["selected"]
        if args.stage == "full":
            run(args.out, args.stage, args.arm or selected)
        else:
            score(args.out, args.stage, args.arm or selected)


if __name__ == "__main__":
    main()
