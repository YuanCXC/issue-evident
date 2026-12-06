"""Compare ranked and model-chosen source cards on a short frozen menu."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import random
import sqlite3
import statistics
import time
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "query_plan", ROOT / "scripts/2026-12-06-s3-budgeted-query-plan.py"
)
S191 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S191)
R189, S190, S125 = S191.R189, S191.S190, S191.S125
SOURCE = R189.RUNS / "191-s3-budgeted-query-plan/20261206-pilot48"
EXPERIMENT = "192-s3-short-menu-screen"
SCREEN_OUTPUT = 40
EXTRA_RESERVE = 112
BRIEF_TOKENS = 80
MAX_MENU = 24
INSTRUCTION = (
    "Select up to five Python functions worth reading to explain this bug. "
    "The menu is shuffled. Use its 1-based indices. Return one JSON object with an ids array.\n"
)


def screen_prompt(iid, brief, pool, meter):
    shown = list(pool)
    random.Random(int(R189.digest(iid)[:16], 16)).shuffle(shown)
    occurrences = Counter(row[1] for row in shown)
    names = [name if occurrences[name] == 1 else f"{PurePosixPath(path).stem}::{name}"
             for path, name, *_ in shown]
    prompt = INSTRUCTION + R189.encode_json({"report": brief, "names": names})
    return prompt, shown, meter.prompt(prompt)


def prepare(out):
    previous = json.loads((SOURCE / "plan.json").read_text(encoding="utf-8"))
    previous_freeze = json.loads((SOURCE / "evidence-freeze.json").read_text(encoding="utf-8"))
    evidence = SOURCE / "evidence.jsonl"
    assert sha256(evidence.read_bytes()).hexdigest() == previous_freeze["sha256"]
    incident = R189.read_jsonl(evidence)
    baseline = R189.read_jsonl(R189.SOURCES["base"])
    rank = R189.read_jsonl(R189.SOURCES["rank"])
    routes = R189.read_jsonl(R189.SOURCES["routes"])
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S191.PLAN_SYSTEM)
    completed = R189.read_jsonl(out / "preflight.jsonl")
    ids = previous["sample"]
    assert completed.keys() <= set(ids) == incident.keys()
    started = time.monotonic()
    with closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        pending = [iid for iid in ids if iid not in completed]
        for n, iid in enumerate(pending, 1 + len(completed)):
            case = previous["cases"][iid]
            local = R189.read_packet("local", iid)
            issue = local["issue"]
            snapshot = local["snapshot_id"]
            core = S191.original_cards(iid, baseline[iid])
            core_input = meter.prompt(S191.terminal(issue, core))
            assert core_input == case["core_input"]
            _wide, _orig, hints = R189.catalogue(iid, baseline[iid], rank[iid], routes[iid], local)
            menus = incident[iid]["menus"]
            menu = list(dict.fromkeys(map(tuple, [*menus["issue"][:1], *menus["r5"]])))[:MAX_MENU]
            cards, docs, _ = S190.read_cards(db, snapshot, menu, hints, (), "indexed")
            assert list(cards) == menu, iid
            index = S125.P0.BM25(docs, [sum(counts.values()) for counts in docs])
            options = S191.source_windows(db, snapshot, {"menu": (menu, incident[iid]["queries"]["r5"])}, cards, index)["menu"]
            token_ids = meter.tokenizer.encode(case["brief"], add_special_tokens=False).ids
            brief = meter.tokenizer.decode(token_ids[:BRIEF_TOKENS], skip_special_tokens=False)
            total = case["historical_total"]
            max_input = total - S191.FINAL_OUTPUT - SCREEN_OUTPUT - core_input - EXTRA_RESERVE
            for width in range(len(options), 0, -1):
                candidate = options[:width]
                prompt, shown, usage = screen_prompt(iid, brief, candidate, meter)
                if usage <= max_input:
                    break
            else:
                raise ValueError(f"Cannot fit a candidate screen for {iid}")
            terminal_cap = total - S191.FINAL_OUTPUT - SCREEN_OUTPUT - usage
            candidate = [c for c in candidate if meter.prompt(S191.terminal(issue, [*core, c])) <= terminal_cap]
            assert candidate
            prompt, shown, usage = screen_prompt(iid, brief, candidate, meter)
            assert usage <= max_input
            packet = out / "preflight" / f"{iid}.json.gz"
            R189.write_packet(packet, {"iid": iid, "issue": issue, "snapshot_id": snapshot,
                                       "core": core, "order": candidate, "shown": shown})
            S125.append(out / "preflight.jsonl", {"iid": iid, "prompt": prompt,
                       "prompt_sha256": R189.digest(prompt), "plan_input": usage, "historical_total": total,
                       "width": len(shown), "packet_sha256": sha256(packet.read_bytes()).hexdigest()})
            del local, cards, docs, options, index
            gc.collect()
            rss = S191.memguard.check(S191.RSS_MB, iid)
            if n % 8 == 0 or n == len(ids):
                print(f"prepared {n}/{len(ids)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    records = R189.read_jsonl(out / "preflight.jsonl")
    assert records.keys() == set(ids)
    prepared = {"experiment": EXPERIMENT, "sample": ids, "model": S125.MODEL,
                "plan_output_cap": SCREEN_OUTPUT, "final_output_reserve": S191.FINAL_OUTPUT,
                "plan_token_cap_sample": sum(r["plan_input"] + SCREEN_OUTPUT for r in records.values()),
                "width_median": statistics.median(r["width"] for r in records.values()), "cases": records}
    R189.freeze_json(out / "plan.json", prepared)
    print(json.dumps({key: value for key, value in prepared.items() if key not in {"sample", "cases"}}, indent=2), flush=True)


def packet_for(out, row):
    raw = (out / "preflight" / f"{row['iid']}.json.gz").read_bytes()
    assert sha256(raw).hexdigest() == row["packet_sha256"]
    return json.loads(gzip.decompress(raw))


def preflight_score(out):
    prepared = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    labels = R189.read_jsonl(R189.SOURCES["gold"])
    coverage = 0
    for iid in prepared["sample"]:
        packet = packet_for(out, prepared["cases"][iid])
        gold = {tuple(k) for k in labels[iid]["targets"]}
        coverage += len(gold & {tuple(row[:2]) for row in packet["shown"]})
    freeze = {"tasks": len(prepared["sample"]), "menu_gold": coverage,
              "plan_sha256": sha256((out / "plan.json").read_bytes()).hexdigest()}
    R189.freeze_json(out / "preflight-score.json", freeze)
    print(json.dumps(freeze, indent=2), flush=True)


def decode(event, width):
    if event["status"] != "ok":
        return []
    try:
        record = json.loads(event["text"])
    except (ValueError, TypeError):
        return []
    ids = record.get("ids") if isinstance(record, dict) else None
    if not isinstance(ids, list):
        return []
    return list(dict.fromkeys(i for i in ids[:S191.NEW_CARDS] if type(i) is int and 1 <= i <= width))


def pack(out):
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    freeze = json.loads((out / "requests-freeze.json").read_text(encoding="utf-8"))
    assert sha256((out / "requests.jsonl").read_bytes()).hexdigest() == freeze["requests_sha256"]
    replies = R189.read_jsonl(out / "requests.jsonl")
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S191.PLAN_SYSTEM)
    path = out / "packed.jsonl"
    completed = R189.read_jsonl(path)
    assert replies.keys() == prepared_ids(plan) and completed.keys() <= replies.keys()
    for iid in plan["sample"]:
        if iid in completed:
            continue
        row = plan["cases"][iid]
        packet = packet_for(out, row)
        order, shown, core = (packet[name] for name in ("order", "shown", "core"))
        reply = replies[iid]
        picks = decode(reply, len(shown))
        used = R189.R165.charge(reply)
        cap = row["historical_total"] - S191.FINAL_OUTPUT - max(row["plan_input"] + SCREEN_OUTPUT, used)
        choices = [shown[i-1] for i in picks] if picks else order
        arms, prompts = {}, {}
        for name, selected in {"rank": order, "screen": choices}.items():
            prompts[name], arms[name] = S191.choose_cards(packet["issue"], core, selected, meter, cap)
        dest = out / "prompts" / f"{iid}.json.gz"
        R189.write_packet(dest, {"iid": iid, "prompts": prompts})
        S125.append(path, {"iid": iid, "snapshot_id": packet["snapshot_id"],
                          "menu": [c[:2] for c in shown], "original": [c[:2] for c in core],
                          "picks": [shown[i-1][:2] for i in picks], "plan_tokens": used,
                          "historical_total": row["historical_total"], "status": reply["status"],
                          "packet_sha256": sha256(dest.read_bytes()).hexdigest(), "arms": arms})
    assert R189.read_jsonl(path).keys() == prepared_ids(plan)
    R189.freeze_json(out / "packed-freeze.json", {"sha256": sha256(path.read_bytes()).hexdigest()})


def prepared_ids(plan):
    return set(plan["sample"])


def compact_cards(issue, core, options, cues, meter, cap):
    tokenize = S125.P0.tokenize_text
    frequencies = Counter(term for row in options for term in set(tokenize(row[4])))
    weights = {term: 1 / frequencies[term] for term in cues & frequencies.keys()}

    def render(selections):
        records = []
        for original, lo, hi in selections:
            path, name, start, _, source = original
            records.append((path, name, start + lo, start + hi, "\n".join(source.split("\n")[lo:hi+1])))
        prompt = S191.terminal(issue, [*core, *records])
        return prompt, meter.prompt(prompt), [row[:4] for row in records]

    selected = []
    for original in options:
        lines = original[4].split("\n")
        nonempty = [i for i, line in enumerate(lines) if line.strip()]
        anchor = max(nonempty, key=lambda i: sum(weights.get(t, 0) for t in sorted(set(tokenize(lines[i])))))
        trial = [*selected, (original, anchor, anchor)]
        if render(trial)[1] <= cap:
            selected = trial
        if len(selected) == S191.NEW_CARDS:
            break

    while True:
        extended = False
        for i, (original, lo, hi) in enumerate(selected):
            last = original[4].count("\n")
            for first, end in ((lo-1, hi), (lo, hi+1)):
                if first < 0 or end > last:
                    continue
                trial = selected.copy()
                trial[i] = (original, first, end)
                if render(trial)[1] <= cap:
                    selected = trial
                    extended = True
                    break
        if not extended:
            break
    prompt, tokens, ranges = render(selected)
    assert tokens <= cap
    return prompt, {"input_tokens": tokens, "new_ranges": ranges, "prompt_sha256": R189.digest(prompt)}


def compact_replay(out):
    replay = out / "compact-replay"
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    source = out / "packed.jsonl"
    original_freeze = json.loads((out / "packed-freeze.json").read_text(encoding="utf-8"))
    assert sha256(source.read_bytes()).hexdigest() == original_freeze["sha256"]
    original = R189.read_jsonl(source)
    evidence = R189.read_jsonl(SOURCE / "evidence.jsonl")
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S191.PLAN_SYSTEM)
    path = replay / "packed.jsonl"
    done = R189.read_jsonl(path)
    for iid, row in original.items():
        if iid in done:
            continue
        case = plan["cases"][iid]
        packet = packet_for(out, case)
        core, order = packet["core"], packet["order"]
        lookup = {tuple(c[:2]): c for c in order}
        choices = [lookup[tuple(key)] for key in row["picks"]] if row["picks"] else order
        cap = row["historical_total"] - S191.FINAL_OUTPUT
        shared = cap - max(case["plan_input"] + SCREEN_OUTPUT, row["plan_tokens"])
        cues = set(S125.P0.tokenize_text(packet["issue"] + "\n" + " ".join(evidence[iid]["queries"]["r5"])))
        arms, prompts = {}, {}
        for name, options, limit in (("rank", order, shared), ("screen", choices, shared), ("rank_full", order, cap)):
            prompts[name], arms[name] = compact_cards(packet["issue"], core, options, cues, meter, limit)
        dest = replay / "prompts" / f"{iid}.json.gz"
        R189.write_packet(dest, {"iid": iid, "prompts": prompts})
        S125.append(path, row | {"arms": arms, "packet_sha256": sha256(dest.read_bytes()).hexdigest()})
    assert R189.read_jsonl(path).keys() == original.keys()
    R189.freeze_json(replay / "packed-freeze.json", {"sha256": sha256(path.read_bytes()).hexdigest()})
    score(replay, reused=True)


def score(out, reused=False, no_model=False):
    path = out / "packed.jsonl"
    freeze = json.loads((out / "packed-freeze.json").read_text(encoding="utf-8"))
    assert sha256(path.read_bytes()).hexdigest() == freeze["sha256"]
    rows = R189.read_jsonl(path)
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S191.PLAN_SYSTEM)
    scored = []
    for iid, row in rows.items():
        label = gold[iid]
        assert row["snapshot_id"] == label["snapshot_id"]
        targets = set(map(tuple, label["targets"]))
        edited = [(tuple(e["target"]), e["line"]) for file in label["files"] for e in file["edits"]
                  if e["side"] == "old" and e.get("target") and isinstance(e.get("line"), int)]
        matches = targets & set(map(tuple, row["menu"]))
        original = set(map(tuple, row["original"]))
        assert not original & set(map(tuple, row["menu"]))
        raw = (out / "prompts" / f"{iid}.json.gz").read_bytes()
        assert sha256(raw).hexdigest() == row["packet_sha256"]
        prompts = json.loads(gzip.decompress(raw))["prompts"]
        arms = {}
        for name, arm in row["arms"].items():
            prompt = prompts[name]
            assert R189.digest(prompt) == arm["prompt_sha256"] and meter.prompt(prompt) == arm["input_tokens"]
            new = targets & {tuple(c[:2]) for c in arm["new_ranges"]}
            assert new <= matches
            intervals = {tuple(c[:2]): c[2:] for c in arm["new_ranges"]}
            old_lines = {key for key, line in edited if key in new and intervals[key][0] <= line <= intervals[key][1]}
            tokens = arm["input_tokens"] + S191.FINAL_OUTPUT + (row["plan_tokens"] if name == "screen" else 0)
            assert tokens <= row["historical_total"]
            arms[name] = {"new_gold": sorted(new), "new_old_line": sorted(old_lines),
                          "cards": len(arm["new_ranges"]), "projected_tokens": tokens}
        scored.append({"iid": iid, "gold": len(targets), "original_visible": len(targets & original),
                       "menu_gold": sorted(matches), "picked_gold": sorted(targets & set(map(tuple, row["picks"]))),
                       "valid_indices": len(row["picks"]), "plan_tokens": row["plan_tokens"], "arms": arms})
    original = sum(r["original_visible"] for r in scored)
    summary = {"tasks": len(scored), "targets": sum(r["gold"] for r in scored), "original_visible": original,
               "menu_gold": sum(len(r["menu_gold"]) for r in scored), "picked_gold": sum(len(r["picked_gold"]) for r in scored),
               "model_requests": len(rows), "valid_responses": sum(bool(r["valid_indices"]) for r in scored),
               "model_tokens": sum(r["plan_tokens"] for r in scored), "issue_executions": 0, "arms": {}}
    if reused:
        summary["reused_screen_responses"] = len(rows)
    if reused or no_model:
        summary["model_requests"] = 0
    for name in scored[0]["arms"]:
        selected = [r["arms"][name] for r in scored]
        extra = sum(len(a["new_gold"]) for a in selected)
        summary["arms"][name] = {"new_gold": extra, "visible": original + extra,
                                 "new_old_line": sum(len(a["new_old_line"]) for a in selected),
                                 "median_extra_cards": statistics.median(a["cards"] for a in selected),
                                 "projected_tokens": sum(a["projected_tokens"] for a in selected)}
    with (out / "scored.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        stream.writelines(R189.encode_json(row) + "\n" for row in scored)
    R189.freeze_json(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def model(out):
    check = json.loads((out / "preflight-score.json").read_text(encoding="utf-8"))
    assert check["plan_sha256"] == sha256((out / "plan.json").read_bytes()).hexdigest()
    S191.PLAN_OUTPUT = SCREEN_OUTPUT
    S191.plan_calls(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    steps = {"prepare": prepare, "preflight-score": preflight_score, "model": model,
             "pack": pack, "score": score, "compact-replay": compact_replay}
    parser.add_argument("stage", choices=steps)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    S191.memguard.watch(S191.RSS_MB)
    steps[args.stage](args.out)


if __name__ == "__main__":
    main()
