"""Test low-cost query planning for source cards outside the existing shortlist."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import random
import re
import sqlite3
import statistics
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "card_selection", ROOT / "scripts/2026-12-06-s3-source-card-selection.py"
)
S190 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S190)
R189, S125, memguard = S190.R189, S190.S125, S190.memguard
R165 = R189.R165
BOUND_RUN = R189.RUNS / "190-s3-source-card-selection/20261206-indexed-binding"
EXPERIMENT = "191-s3-budgeted-query-plan"
PILOT_SIZE = 48
SEED = 20261206
BRIEF_TOKENS = 144
PLAN_OUTPUT = 64
FINAL_OUTPUT = 128
MIN_SOURCE_BUDGET = 128
NEW_CARDS = 5
NEW_LINES = 6
MAX_SEARCHED = 24
RSS_MB = 1200
PLAN_SYSTEM = S125.SYSTEM
PLAN_REQUEST = (
    "Plan source lookup for this Python bug. Give two short searches for distinct "
    "implementation actions that could produce the behavior. Keep a report term and add "
    "code vocabulary. Use at most six words per search. Return JSON with a single queries "
    "array of strings. Report:\n"
)


def bug_brief(issue, meter):
    lines = [line.strip() for line in issue.splitlines() if line.strip()]
    title = lines[0] if lines else ""
    special = [line for line in lines[1:] if re.search(r"Error|Exception|Traceback|\bexpected\b|\bactual\b", line, re.I)]
    brief = "\n".join(dict.fromkeys([title, *special[:4], *lines[1:]]))
    tokens = meter.tokenizer.encode(brief, add_special_tokens=False).ids
    return title, meter.tokenizer.decode(tokens[:BRIEF_TOKENS], skip_special_tokens=False)


def original_cards(iid, row):
    listed = S125.present(row["cand"]["B"], iid)
    return [(c["path"], c["qname"], *c["lines"], c["source"]) for c in listed]


def terminal(issue, cards):
    files = list(dict.fromkeys(c[0] for c in cards))
    lookup = {path: i for i, path in enumerate(files, 1)}
    rows = [[i, lookup[path], name, first, last, source]
            for i, (path, name, first, last, source) in enumerate(cards, 1)]
    return S190.INSTRUCTION + R189.encode_json({"issue": issue, "files": files, "candidates": rows})


def prepare(out):
    base = R189.read_jsonl(R189.SOURCES["base"])
    with S190.HISTORY.open(encoding="utf-8") as stream:
        history = {r["iid"]: r for line in stream if (r := json.loads(line))["stage"] == "B" and r["status"] == "ok"}
    assert base.keys() == history.keys() and len(base) == 299
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], PLAN_SYSTEM)
    cases = {}
    for iid, row in sorted(base.items()):
        issue = R189.read_packet("local", iid)["issue"]
        title, brief = bug_brief(issue, meter)
        prompt = PLAN_REQUEST + brief
        plan_tokens = meter.prompt(prompt)
        hist = history[iid]
        baseline_prompt = S125.build_prompt(issue, S125.present(row["cand"]["B"], iid))
        assert R189.digest(baseline_prompt) == hist["prompt_sha256"], iid
        cap = hist["prompt_tokens"] + hist["completion_tokens"]
        orig = original_cards(iid, row)
        core_tokens = meter.prompt(terminal(issue, orig))
        shared_cap = cap - FINAL_OUTPUT - plan_tokens - PLAN_OUTPUT
        cases[iid] = {"iid": iid, "title": title, "brief": brief, "prompt": prompt,
                      "prompt_sha256": R189.digest(prompt), "plan_input": plan_tokens, "historical_total": cap,
                      "shared_terminal_limit": shared_cap, "core_input": core_tokens,
                      "spare": shared_cap - core_tokens}
    eligible = [iid for iid, case in cases.items() if case["spare"] >= MIN_SOURCE_BUDGET]
    sample = sorted(random.Random(SEED).sample(eligible, min(PILOT_SIZE, len(eligible))))
    assert sample
    records = {iid: cases[iid] for iid in sample}
    bound_manifest = BOUND_RUN / "freeze.json"
    prepared = {"experiment": EXPERIMENT, "sample": sample, "tasks": len(base), "eligible": len(eligible),
                "seed": SEED, "model": S125.MODEL, "plan_output_cap": PLAN_OUTPUT, "final_output_reserve": FINAL_OUTPUT,
                "plan_input_median_all": statistics.median(c["plan_input"] for c in cases.values()),
                "spare_median_all": statistics.median(c["spare"] for c in cases.values()),
                "plan_token_cap_sample": sum(c["plan_input"] + PLAN_OUTPUT for c in records.values()),
                "source_selection_sha256": sha256(bound_manifest.read_bytes()).hexdigest(), "cases": records}
    R189.freeze_json(out / "plan.json", prepared)
    print(json.dumps({k: v for k, v in prepared.items() if k not in {"sample", "cases"}}, indent=2), flush=True)


def plan_calls(out):
    prepared = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    assert prepared["model"] == S125.MODEL == "Qwen/Qwen3-8B" and prepared["plan_output_cap"] == PLAN_OUTPUT
    R165.P.SYSTEM = PLAN_SYSTEM
    R165.P.MAX_OUTPUT = PLAN_OUTPUT
    R165.P.CAP = prepared["plan_token_cap_sample"]
    client = R165.Client(out)

    def ask(iid):
        case = prepared["cases"][iid]
        assert R189.digest(case["prompt"]) == case["prompt_sha256"]
        return client.once(iid, "query_plan", case["prompt"], case["plan_input"])

    started = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=R165.WORKERS) as executor:
            events = list(executor.map(ask, prepared["sample"]))
    finally:
        client.close()
    assert [event["iid"] for event in events] == prepared["sample"]
    freeze = {"requests": len(events), "ok": sum(e["status"] == "ok" for e in events),
              "usage": sum(R165.charge(e) for e in events),
              "requests_sha256": sha256((out / "requests.jsonl").read_bytes()).hexdigest()}
    R189.freeze_json(out / "requests-freeze.json", freeze)
    print(json.dumps(freeze | {"elapsed_seconds": round(time.monotonic() - started, 1)}, indent=2), flush=True)


def decode_queries(event):
    if event["status"] != "ok":
        return []
    try:
        parsed = json.loads(event["text"])
    except (ValueError, TypeError):
        return []
    values = parsed.get("queries") if isinstance(parsed, dict) else None
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values[:2] if isinstance(v, str) and v.strip() and len(v) <= 160]


def query_terms(values, defaults, issue, index):
    tokenize = S125.P0.tokenize_text
    issue_terms = set(tokenize(issue))
    kept, novel = [], set()
    for text in values:
        terms = set(tokenize(text)) & index.idf.keys()
        outside = terms - issue_terms
        if not outside:
            continue
        extra = sorted(outside, key=lambda t: (-index.idf[t], t))[:4]
        overlap = sorted(terms & issue_terms, key=lambda t: (-index.idf[t], t))[:4]
        plan = " ".join(overlap + extra)
        if plan in kept:
            continue
        kept.append(plan)
        novel.update(extra)
        if len(kept) == 2:
            break
    return (kept + list(defaults))[:2], sorted(novel)


def ranked_candidates(issue, queries, keys, index):
    lists = []
    for query in (issue, *queries):
        scores = index.score_query(S125.P0.tokenize_text(query))
        order = sorted(range(len(keys)), key=lambda i: (-round(scores[i], 12), keys[i]))
        lists.append([keys[i] for i in order if scores[i] > 0][:S125.MQ.LIST_TOP])
    return S125.MQ.rrf_merge(lists, top=MAX_SEARCHED)


def source_windows(db, snapshot, rankings, cards, index):
    picked = {key for ranking, _ in rankings.values() for key in ranking}
    sources = R189.S163.sources_for(db, snapshot, sorted({path for path, _ in picked}))
    lines = {path: text.splitlines() for path, text in sources.items()}
    limits = {}
    for path, text in sources.items():
        for definitions in R189.definitions(text).values():
            for fn in definitions:
                limits[path, fn.name, fn.lineno] = fn.end_lineno
    result = {}
    for arm, (ranking, queries) in rankings.items():
        weights = {t: index.idf[t] for t in set(S125.P0.tokenize_text(" ".join(queries))) & index.idf.keys()}
        excerpts = []
        for path, name in ranking:
            first, _, _ = cards[path, name]
            last = limits[path, name.rsplit(".", 1)[-1], first]
            body = lines[path][first - 1:last]
            weighted = [(set(S125.P0.tokenize_text(line)) & weights.keys()) for line in body]
            starts = range(max(1, len(body) - NEW_LINES + 1))
            start = max(starts, key=lambda i: sum(weights[t] for t in sorted(set().union(*weighted[i:i + NEW_LINES]))))
            block = body[start:start + NEW_LINES]
            excerpts.append((path, name, first + start, first + start + len(block) - 1, "\n".join(block)))
        result[arm] = excerpts
    return result


def choose_cards(issue, core, options, meter, cap):
    chosen = []
    message = terminal(issue, core)
    usage = meter.prompt(message)
    assert usage <= cap
    for option in options:
        test = terminal(issue, [*core, *chosen, option])
        cost = meter.prompt(test)
        if cost <= cap:
            chosen.append(option)
            message, usage = test, cost
        if len(chosen) == NEW_CARDS:
            break
    return message, {"input_tokens": usage, "new_ranges": [c[:4] for c in chosen], "prompt_sha256": R189.digest(message)}


def pack(out):
    prepared = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    freeze = json.loads((out / "requests-freeze.json").read_text(encoding="utf-8"))
    events_path = out / "requests.jsonl"
    assert sha256(events_path.read_bytes()).hexdigest() == freeze["requests_sha256"]
    assert sha256((BOUND_RUN / "freeze.json").read_bytes()).hexdigest() == prepared["source_selection_sha256"]
    events = R189.read_jsonl(events_path)
    ids = prepared["sample"]
    assert events.keys() == set(ids)
    rows = R189.read_jsonl(BOUND_RUN / "rows.jsonl")
    baseline = R189.read_jsonl(R189.SOURCES["base"])
    rank = R189.read_jsonl(R189.SOURCES["rank"])
    routes = R189.read_jsonl(R189.SOURCES["routes"])
    prior = R189.load("r5_anchor", "2026-11-24-s3-r5-anchor.py").load_r5()
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], PLAN_SYSTEM)
    completed = R189.read_jsonl(out / "evidence.jsonl")
    assert completed.keys() <= set(ids)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    started = time.monotonic()
    with closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        pending = [iid for iid in ids if iid not in completed]
        for done, iid in enumerate(pending, len(completed) + 1):
            local = R189.read_packet("local", iid)
            issue = local["issue"]
            old = baseline[iid]["cand"]["B"]
            core = original_cards(iid, baseline[iid])
            identity, original, spans = R189.catalogue(iid, baseline[iid], rank[iid], routes[iid], local)
            cards, counts, recovered = S190.read_cards(db, local["snapshot_id"], identity, spans, old, "indexed")
            frozen_blob = (BOUND_RUN / "packets" / f"{iid}.json.gz").read_bytes()
            assert sha256(frozen_blob).hexdigest() == rows[iid]["packet_sha256"]
            assert sorted(cards) == list(map(tuple, json.loads(gzip.decompress(frozen_blob))["bound"]))
            keys, docs = zip(*[(key, count) for key, count in zip(cards, counts) if key not in original])
            assert len(recovered) == len(rows[iid]["binding_added"])
            index = S125.P0.BM25(docs, [sum(words.values()) for words in docs])
            case = prepared["cases"][iid]
            event = events[iid]
            defaults = (case["title"], case["brief"])
            r5_query, r5_novel = query_terms([reason for _, reason in prior.get(iid, ())], defaults, issue, index)
            model_query, model_novel = query_terms(decode_queries(event), defaults, issue, index)
            queries = {"issue": defaults, "r5": r5_query, "qwen": model_query}
            rankings = {name: (ranked_candidates(issue, q, keys, index), q) for name, q in queries.items()}
            options = source_windows(db, local["snapshot_id"], rankings, cards, index)
            actual_plan = R165.charge(event)
            reserved_plan = case["plan_input"] + PLAN_OUTPUT
            cap = case["historical_total"] - FINAL_OUTPUT
            shared = cap - max(reserved_plan, actual_plan)
            arms, prompts = {}, {}
            arm_limits = {"issue": shared, "r5": shared, "qwen": shared, "issue_full": cap, "r5_full": cap}
            for name, limit in arm_limits.items():
                prompts[name], arms[name] = choose_cards(issue, core, options[name.removesuffix("_full")], meter, limit)
            assert arms["qwen"]["input_tokens"] + actual_plan + FINAL_OUTPUT <= case["historical_total"]
            destination = out / "prompts" / f"{iid}.json.gz"
            R189.write_packet(destination, {"iid": iid, "prompts": prompts})
            S125.append(out / "evidence.jsonl", {"iid": iid, "snapshot_id": local["snapshot_id"],
                       "original_ranges": [c[:4] for c in core], "historical_total": case["historical_total"],
                       "paid_plan_tokens": actual_plan, "reserved_plan_tokens": reserved_plan,
                       "plan_status": event["status"], "qwen_novel": model_novel, "r5_novel": r5_novel,
                       "queries": queries, "menus": {name: ranking for name, (ranking, _) in rankings.items()},
                       "arms": arms, "packet_sha256": sha256(destination.read_bytes()).hexdigest()})
            del cards, counts, index, options, prompts, docs, frozen_blob, local
            gc.collect()
            rss = memguard.check(RSS_MB, iid)
            if done % 8 == 0 or done == len(ids):
                print(f"packed {done}/{len(ids)} rss={rss:.0f} MiB cache={len(S125.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    path = out / "evidence.jsonl"
    assert R189.read_jsonl(path).keys() == set(ids)
    R189.freeze_json(out / "evidence-freeze.json", {"tasks": len(ids), "sha256": sha256(path.read_bytes()).hexdigest()})


def score(out):
    evidence = out / "evidence.jsonl"
    freeze = json.loads((out / "evidence-freeze.json").read_text(encoding="utf-8"))
    assert sha256(evidence.read_bytes()).hexdigest() == freeze["sha256"]
    rows = R189.read_jsonl(evidence)
    assert len(rows) == freeze["tasks"]
    labels = R189.read_jsonl(R189.SOURCES["gold"])
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], PLAN_SYSTEM)
    scored = []
    for iid, row in rows.items():
        label = labels[iid]
        assert row["snapshot_id"] == label["snapshot_id"], iid
        gold = set(map(tuple, label["targets"]))
        edits = [(tuple(e["target"]), e["line"]) for file in label["files"] for e in file["edits"]
                 if e["side"] == "old" and e.get("target") and isinstance(e.get("line"), int)]
        original = {tuple(c[:2]) for c in row["original_ranges"]}
        original_hits = gold & original
        saved = (out / "prompts" / f"{iid}.json.gz").read_bytes()
        assert sha256(saved).hexdigest() == row["packet_sha256"]
        prompts = json.loads(gzip.decompress(saved))["prompts"]
        result = {}
        for name, arm in row["arms"].items():
            prompt = prompts[name]
            assert R189.digest(prompt) == arm["prompt_sha256"]
            assert meter.prompt(prompt) == arm["input_tokens"]
            rendered = json.loads(prompt[len(S190.INSTRUCTION):])
            spans = [[rendered["files"][fid-1], qname, first, last] for _,fid,qname,first,last,_ in rendered["candidates"]]
            assert spans == row["original_ranges"] + arm["new_ranges"]
            ranges = {tuple(c[:2]):c[2:] for c in arm["new_ranges"]}
            assert not ranges.keys() & original and len(ranges) == len(arm["new_ranges"]) <= NEW_CARDS
            new = gold & ranges.keys()
            old_lines = {key for key, line in edits if key in new and ranges[key][0] <= line <= ranges[key][1]}
            total = arm["input_tokens"] + FINAL_OUTPUT + (row["paid_plan_tokens"] if name == "qwen" else 0)
            assert total <= row["historical_total"]
            result[name] = {"new_gold": sorted(new), "new_old_line": sorted(old_lines), "cards": len(ranges),
                            "projected_tokens": total, "terminal_input": arm["input_tokens"]}
        menu_gold = {name: sorted(gold & set(map(tuple, menu))) for name, menu in row["menus"].items()}
        scored.append({"iid": iid, "gold": len(gold), "original_visible": len(original_hits), "menu_gold": menu_gold,
                       "historical_total": row["historical_total"], "plan_tokens": row["paid_plan_tokens"],
                       "qwen_novel": row["qwen_novel"], "r5_novel": row["r5_novel"], "arms": result})
    total = sum(r["original_visible"] for r in scored)
    summary = {"tasks": len(scored), "targets": sum(r["gold"] for r in scored), "original_visible": total,
               "historical_total": sum(r["historical_total"] for r in scored), "model_requests": len(scored),
               "plan_tokens": sum(r["plan_tokens"] for r in scored), "issue_executions": 0,
               "qwen_substantive_plans": sum(bool(r["qwen_novel"]) for r in scored),
               "r5_substantive_plans": sum(bool(r["r5_novel"]) for r in scored),
               "menu_gold": {name: sum(len(r["menu_gold"][name]) for r in scored) for name in scored[0]["menu_gold"]},
               "arms": {}}
    for name in scored[0]["arms"]:
        arms = [row["arms"][name] for row in scored]
        extra = sum(len(a["new_gold"]) for a in arms)
        summary["arms"][name] = {"visible": total + extra, "new_gold": extra,
                                  "new_old_line": sum(len(a["new_old_line"]) for a in arms),
                                  "extra_cards_median": statistics.median(a["cards"] for a in arms),
                                  "extra_cards_total": sum(a["cards"] for a in arms),
                                  "terminal_input_median": statistics.median(a["terminal_input"] for a in arms),
                                  "projected_tokens": sum(a["projected_tokens"] for a in arms)}
    with (out / "scored.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        stream.writelines(R189.encode_json(row) + "\n" for row in scored)
    R189.freeze_json(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "plan", "pack", "score"))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    memguard.watch(RSS_MB)
    {"prepare": prepare, "plan": plan_calls, "pack": pack, "score": score}[args.stage](args.out)


if __name__ == "__main__":
    main()
