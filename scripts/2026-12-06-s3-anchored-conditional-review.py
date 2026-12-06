"""Review model-shortlisted functions only where an explicit issue clue binds."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import re
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "candidate_filter", ROOT / "scripts/2026-12-06-s3-qwen-candidate-filter.py"
)
F = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(F)
R189, S125, R165 = F.R189, F.S125, F.R165
S195 = R189.RUNS / "195-s3-qwen-candidate-filter/20261206-filter"
EXPERIMENT = "196-s3-anchored-conditional-review"
MAX_EXTRA = 6
MAX_OUTPUT = 384
RAM = 1200
SYMBOL = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
FRAME = re.compile(r'^\s*File ["\']([^"\']+)["\'], line \d+, in (' + SYMBOL + r')\b', re.M)
TICK = re.compile(r"`(" + SYMBOL + r")(?:\([^\n`]*\))?`")
CALL = re.compile(r"(?<![\w.])(" + SYMBOL + r")\(")
MESSAGE = re.compile(r"^(?:[\w.]*?(?:Error|Exception)):\s*(.{12,140})$", re.M)
GENERIC = {"self", "None", "True", "False", "len", "print", "list", "dict", "str", "type", "range", "float"}
INSTRUCTION = (
    "Confirm which Python functions require edits for the issue. The current list was "
    "selected from source by a previous review. Each challenger is attached to a direct "
    "clue in the issue. Compare the concrete implementation responsibilities. A replacement "
    "needs two pieces of source evidence: a line showing why the current location "
    "belongs to an unrelated behavior or scope, and a line showing why the challenger "
    "directly owns the reported behavior. A named function or shared term alone is weak "
    "evidence. Keep the current location when its responsibility remains plausible. "
    "Any current ID can be replaced. Return only JSON with a replacements array. "
    "Each replacement contains out and in (candidate ID strings), old_line and new_line "
    "(shown source line numbers for these two IDs). The array can be empty.\n"
)


def clue_index(issue, entries):
    priorities = {}
    by_name = defaultdict(set)
    for key in entries:
        name = key[1]
        for i, part in enumerate(name.split(".")):
            by_name[".".join(name.split(".")[i:])].add(key)

    def add(keys, priority, kind, clue):
        if len(keys) != 1:
            return
        key = next(iter(keys))
        item = (priority, kind, clue)
        if key not in priorities or item < priorities[key]:
            priorities[key] = item

    for path, name in FRAME.findall(issue):
        if name.split(".")[-1] in GENERIC:
            continue
        norm = path.replace("\\", "/")
        keys = {key for key in by_name[name] if norm.endswith("/" + key[0]) or norm == key[0]}
        add(keys, 0, "frame", path + " in " + name)
    for names, offset, kind in ((TICK.findall(issue), 1, "quoted_symbol"), (CALL.findall(issue), 3, "call")):
        for name in names:
            if len(name.split(".")[-1]) < 4 or name.split(".")[-1] in GENERIC:
                continue
            priority = offset if "." in name else offset + 1
            add(by_name[name], priority, kind, name)
    for literal in dict.fromkeys(MESSAGE.findall(issue)):
        phrase = literal.strip()
        if len(phrase.split()) < 3:
            continue
        keys = {key for key, variants in entries.items() if any(phrase in card["text"] for card in variants)}
        add(keys, 2, "exception_text", phrase)
    return priorities


def prompt_packet(iid, raw):
    path = F.CHECKED / "packets" / f"{iid}.json.gz"
    payload = path.read_bytes()
    assert sha256(payload).hexdigest() == raw["packet_sha256"]
    return json.loads(gzip.decompress(payload))


def prepare_case(out, iid, inputs, raw, meter):
    case = F.read_case(S195, iid, inputs)
    wide = prompt_packet(iid, raw)
    assert wide["snapshot_id"] == case["snapshot_id"]
    entries = defaultdict(list)
    for card in wide["library"]:
        entries[tuple(card["key"])].append(card)
    bound = set(map(tuple, wide["bound"]))
    assert bound == entries.keys()
    prior = case["prior"]
    incumbent = {tuple(c) for c in case["prior_hits_input"]}
    clues = clue_index(case["issue"], entries)
    selected = sorted(((signal, key) for key, signal in clues.items() if key not in incumbent))[:MAX_EXTRA]
    cards = {key: case["cards"][key] for key in prior}
    choices = {}
    for i, ((_, kind, quote), key) in enumerate(selected, 1):
        label = "NEW_" + R189.letter_id(i)
        variants = entries[key]
        if kind == "exception_text":
            chosen = next(card for card in variants if quote in card["text"])
        else:
            # The first variant shows the actual definition and opening source.
            chosen = variants[0]
        cards[label] = {"id": label, "path": key[0], "function": key[1], "source": F.block_rows(chosen)}
        choices[label] = {"kind": kind, "clue": quote}
    text = ""
    if choices:
        text = INSTRUCTION + R189.encode_json({
            "issue": case["issue"], "current": [F.display(cards[key]) for key in prior],
            "challengers": [F.display(cards[key]) | choices[key] for key in choices],
        })
    record = {
        "iid": iid, "snapshot_id": case["snapshot_id"], "initial": prior, "cards": cards, "clues": choices,
        "prompt": text, "prompt_hash": R189.digest(text), "estimate": meter.prompt(text) if text else 0,
        "rule": case["rule"], "prior_final": case["prior_hits_input"],
        "historical_tokens": case["historical_s3_tokens"],
    }
    file = out / "packets" / f"{iid}.json.gz"
    R189.write_packet(file, record)
    return {"iid": iid, "packet_sha256": sha256(file.read_bytes()).hexdigest(),
            "estimate": record["estimate"], "challengers": len(choices)}


def prepare(out):
    inputs = F.checked_inputs(S195)
    raw = R189.read_jsonl(F.CHECKED / "rows.jsonl")
    ids = sorted(inputs)
    assert inputs.keys() == raw.keys() and len(ids) == 299
    R189.freeze_json(out / "manifest.json", {
        "experiment": EXPERIMENT, "ids": ids, "model": S125.MODEL, "max_extra": MAX_EXTRA,
        "max_output": MAX_OUTPUT, "gold_used_for_selection": False, "issue_executions": 0,
        "195_input_sha256": sha256((S195 / "inputs.jsonl").read_bytes()).hexdigest(),
        "194_binding_sha256": sha256((F.CHECKED / "rows.jsonl").read_bytes()).hexdigest(),
        "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
    })
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    rows_file = out / "inputs.jsonl"
    done = R189.read_jsonl(rows_file)
    for iid, row in done.items():
        assert sha256((out / "packets" / f"{iid}.json.gz").read_bytes()).hexdigest() == row["packet_sha256"]
    started = time.monotonic()
    for n, iid in enumerate((i for i in ids if i not in done), len(done) + 1):
        row = prepare_case(out, iid, inputs, raw[iid], meter)
        S125.append(rows_file, row)
        gc.collect()
        rss = F.memguard.check(RAM, iid)
        if n % 25 == 0 or n == len(ids):
            print(f"prepared {n}/{len(ids)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    rows = R189.read_jsonl(rows_file)
    assert rows.keys() == inputs.keys()
    frozen = {"tasks": len(ids), "triggered": sum(bool(r["challengers"]) for r in rows.values()),
              "token_reserve": sum(r["estimate"] + MAX_OUTPUT for r in rows.values() if r["estimate"]),
              "rows_sha256": sha256(rows_file.read_bytes()).hexdigest()}
    R189.freeze_json(out / "input-freeze.json", frozen)
    print(json.dumps(frozen, indent=2), flush=True)


def apply_moves(response, case):
    prior, choices = set(case["initial"]), set(case["clues"])
    moves, seen, rejected = {}, set(), 0
    for row in F.load_response(response, "replacements"):
        if not isinstance(row, dict):
            rejected += 1
            continue
        old, new = row.get("out"), row.get("in")
        first, last = row.get("old_line"), row.get("new_line")
        if (not isinstance(old, str) or not isinstance(new, str)
                or old not in prior or old in moves or new not in choices or new in seen
                or type(first) is not int or type(last) is not int
                or first not in {n for n, _ in case["cards"][old]["source"]}
                or last not in {n for n, _ in case["cards"][new]["source"]}):
            rejected += 1
            continue
        moves[old] = (new, first, last)
        seen.add(new)
    final = [moves[k][0] if k in moves else k for k in case["initial"]]
    return final, [[old, *v] for old, v in moves.items()], rejected


def run(out):
    inputs = R189.read_jsonl(out / "inputs.jsonl")
    frozen = json.loads((out / "input-freeze.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert len(inputs) == frozen["tasks"] == 299 and inputs.keys() == set(manifest["ids"])
    assert sha256((out / "inputs.jsonl").read_bytes()).hexdigest() == frozen["rows_sha256"]
    assert manifest["model"] == S125.MODEL == "Qwen/Qwen3-8B"
    R165.P.SYSTEM, R165.P.MAX_OUTPUT, R165.P.CAP = S125.SYSTEM, MAX_OUTPUT, frozen["token_reserve"]
    client = R165.Client(out)
    rows_file = out / "rows.jsonl"
    done = R189.read_jsonl(rows_file)

    def evaluate(iid):
        case = F.read_case(out, iid, inputs)
        ids = case["initial"]
        requests, moves, rejected, tokens, status = [], [], 0, 0, "not_triggered"
        prompt_tokens = None
        if case["clues"]:
            assert R189.digest(case["prompt"]) == case["prompt_hash"]
            event = client.once(iid, "review", case["prompt"], case["estimate"])
            requests = [event["request_id"]]
            tokens = (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)
            status = event["status"]
            prompt_tokens = event.get("prompt_tokens")
            ids, moves, rejected = apply_moves(event, case)
        locations = [[case["cards"][key]["path"], case["cards"][key]["function"]] for key in ids]
        assert len(locations) == len(set(map(tuple, locations))) == 10
        return {
            "iid": iid, "final": locations, "rules": case["rule"], "prior": case["prior_final"],
            "terminal_width": len(case["cards"]) if requests else 20,
            "after_screen": len(case["cards"]), "triggered": bool(requests), "status": status,
            "requests": requests, "moves": moves, "rejected": rejected, "new_tokens": tokens,
            "review_input_tokens": prompt_tokens, "reused_tokens": case["historical_tokens"],
            "calls": 2 + len(requests),
        }

    start = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=R165.WORKERS) as executor:
            jobs = [executor.submit(evaluate, iid) for iid in inputs if iid not in done]
            for n, job in enumerate(as_completed(jobs), len(done) + 1):
                row = job.result()
                S125.append(rows_file, row)
                if n % 25 == 0 or n == len(inputs):
                    rss = F.memguard.check(RAM, row["iid"])
                    print(f"evaluated {n}/299 rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                          f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    finally:
        client.close()
    assert R189.read_jsonl(rows_file).keys() == inputs.keys()
    assert set(client.by_pair) == {(iid, "review") for iid, r in inputs.items() if r["challengers"]}
    R189.freeze_json(out / "run-freeze.json", {
        "rows_sha256": sha256(rows_file.read_bytes()).hexdigest(), "requests": len(client.by_pair),
        "requests_sha256": sha256((out / "requests.jsonl").read_bytes()).hexdigest() if client.by_pair else None,
    })


def score(out):
    runfile = out / "rows.jsonl"
    frozen = json.loads((out / "run-freeze.json").read_text(encoding="utf-8"))
    assert sha256(runfile.read_bytes()).hexdigest() == frozen["rows_sha256"]
    rows = R189.read_jsonl(runfile)
    g = R189.read_jsonl(R189.SOURCES["gold"])
    assert rows.keys() == g.keys() and len(g) == 299
    summary = Counter()
    records = []
    for iid, row in sorted(rows.items()):
        gold = set(map(tuple, g[iid]["targets"]))
        chosen = gold & set(map(tuple, row["final"]))
        prior = gold & set(map(tuple, row["prior"]))
        rules = gold & set(map(tuple, row["rules"]))
        group = "triggered" if row["triggered"] else "direct"
        summary.update({"targets": len(gold), "hits": len(chosen), "rule_hits": len(rules),
                        "prior_hits": len(prior), "new": len(chosen-prior), "lost": len(prior-chosen),
                        "changed_cases": bool(row["moves"]), "applied_moves": len(row["moves"]),
                        group+"_tasks": 1, group+"_hits": len(chosen), group+"_prior": len(prior),
                        "up_vs_rule": len(chosen)>len(rules), "down_vs_rule": len(chosen)<len(rules)})
        records.append({"iid": iid, "hits": sorted(chosen), "gold": sorted(gold),
                        "rule_hits": sorted(rules), "prior_hits": sorted(prior), "group": group})
    all_rows = list(rows.values())
    reviewed = [row for row in all_rows if row["triggered"]]
    result = dict(summary)
    result.update(tasks=len(rows), model=S125.MODEL, requests=frozen["requests"], issue_executions=0,
                  relative_gain=result["hits"] / result["rule_hits"] - 1,
                  percentage_point_gain=100 * (result["hits"] - result["rule_hits"]) / result["targets"],
                  target_hits=(11 * result["rule_hits"] + 9) // 10,
                  candidate_median=statistics.median(row["after_screen"] for row in all_rows),
                  candidate_max=max(row["after_screen"] for row in all_rows),
                  actual_terminal_width_mean=statistics.mean(row["terminal_width"] for row in all_rows),
                  actual_terminal_width_max=max(row["terminal_width"] for row in all_rows),
                  review_width_median=statistics.median(row["terminal_width"] for row in reviewed) if reviewed else None,
                  full_calls_max=max(row["calls"] for row in all_rows),
                  review_tokens=sum(row["new_tokens"] for row in reviewed),
                  reused_s3_tokens=sum(row["reused_tokens"] for row in all_rows),
                  non_ok=sum(row["status"] != "ok" for row in reviewed))
    assert (result["targets"], result["rule_hits"], result["prior_hits"]) == (321, 169, 195)
    R189.freeze_json(out / "summary.json", result)
    R189.freeze_json(out / "scored.json", {"cases": records, "summary": result})
    print(json.dumps(result, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "run", "score"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    F.memguard.watch(RAM)
    {"prepare": prepare, "run": run, "score": score}[args.stage](args.out)


if __name__ == "__main__":
    main()
