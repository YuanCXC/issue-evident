"""Freeze 175 and run the single-follow-up matched source allocation comparison."""
from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import statistics
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load("s173", "2026-12-03-s3-evidence-preserving-expansion.py")
R = load("r171", "2026-12-03-s3-issue-effect-excerpts-run.py")
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
E173 = S162.RUNS / "173-s3-evidence-preserving-expansion/20261203T215929-offline"
E174 = S162.RUNS / "174-s3-on-demand-receiver/20261204T111600-offline"
BASE = S162.REF125 / "rows.jsonl"
CAP = 3000
ARMS = ("A", "B")
EXP = "175-s3-followup-source-allocation"


def tuples(rows):
    return {tuple(r) for r in rows}


def tag(i):
    label = ""
    while i:
        i, offset = divmod(i - 1, 26)
        label = chr(65 + offset) + label
    return "LOC_" + label


def cohorts(opportunities, widths, eligible):
    from scipy.optimize import linear_sum_assignment

    by_repo = defaultdict(list)
    for iid in opportunities:
        by_repo[iid.split("__")[0]].append(iid)
    matches = []
    for repo, seeds in sorted(by_repo.items()):
        cases = sorted(seeds)
        controls = sorted(i for i in eligible - opportunities.keys() if i.split("__")[0] == repo)
        penalty = [[abs(widths[a] - widths[b]) for b in controls] for a in cases]
        ii, jj = linear_sum_assignment(penalty)
        assert len(ii) == len(cases)
        matches.extend({"evidence": cases[i], "matched": controls[j], "widths": [widths[cases[i]], widths[controls[j]]]}
                       for i, j in zip(ii, jj))
    return matches


def statement_options(content, functions, start, end, last):
    fn = functions.get((start, end))
    if fn is None or last >= end:
        return []
    lines = content.splitlines()
    nodes = P.S171.S147.lexical(fn.body, skip_comprehensions=True)
    starts = sorted({(n.lineno, n.end_lineno) for n in nodes
                     if P.relevant_node(n) and n.lineno > last and n.end_lineno - n.lineno < 45})
    if not starts:
        return []
    lo, first_end = starts[0]
    stop = min(end, lo + 119)
    # Every option starts with an unseen executable statement and uses raw source lines.
    return ["\n".join(lines[lo - 1:hi]) for hi in range(first_end, stop + 1) if lines[hi - 1].strip()]


def render(iface, issue, cards, previous, supplement):
    body = {"issue": issue, "previous_locations": previous, "candidates": cards, "additional_source": supplement}
    return (iface["instruction"] + "\n原排序供参考，请根据 issue 和源码重新判断全部 10 席。"
            "候选条目依次是 ID、文件、限定名、原有源码。追加源码按 ID 对照。\n" + P.compact(body))


def distribute(costs, target):
    """Use a round-robin first pass, then match the remaining source token allowance."""
    chosen = {}
    spent = 0
    for key, values in costs.items():
        options = [v for v in values if v[0] <= min(130, target - spent)]
        if options:
            chosen[key] = max(options, key=lambda v: v[0])
            spent += chosen[key][0]
    for key, values in costs.items():
        old = chosen.get(key, (0, ""))[0]
        options = [v for v in values if old < v[0] <= target - spent + old]
        if options:
            chosen[key] = max(options, key=lambda v: v[0])
            spent += chosen[key][0] - old
    return [[key, v[1]] for key, v in chosen.items() if v[1]]


def fine_match(shared, costs, options, target, base_tokens, meter):
    best = min(options, key=lambda row: row[0])
    for _ in range(3):
        if best[0] == 0:
            break
        original = best
        previous = dict(best[3])
        error = target - best[2]
        moves = []
        for key, menu in costs.items():
            current = previous.get(key, "")
            current_cost = next((cost for cost, src in menu if src == current), 0)
            ranked = sorted(((abs(cost - current_cost - error), source) for cost, source in [(0, ""), *menu]
                             if source != current), key=lambda row: row[0])
            moves.extend((gap, key, source) for gap, source in ranked[:3])
        for _, key, source in sorted(moves)[:28]:
            proposed = {**previous, key: source}
            supplement = [[label, proposed[label]] for label in costs if proposed.get(label)]
            prompt = render(*shared, supplement)
            tokens = meter.prompt(prompt)
            if tokens - base_tokens <= CAP and abs(tokens - target) < best[0]:
                best = abs(tokens - target), prompt, tokens, supplement
            if best[0] == 0:
                break
        if best is original:
            break
    return best


def build(iid, issue, old, packet, graph, sources, iface, meter):
    keys = {}
    cards = []
    orig_menus = {}
    related = {}
    old_records = {}
    parsed = {path: P.S171.find_functions(content) for path, content in sources.items()}
    for c in P.S125.present(old, iid):
        key = c["path"], c["qname"]
        if key in keys:
            continue
        original = next(row for row in old if (row["path"], row["qname"], row["start"]) == (*key, c["lines"][0]))
        label = keys[key] = tag(len(cards) + 1)
        cards.append([label, *key, c["source"]])
        old_records[label] = original
        orig_menus[label] = statement_options(sources[key[0]], parsed[key[0]], original["start"], original["end"], original["use_end"])
    signature_base = not any(orig_menus.values())
    if signature_base:
        for card in cards:
            label, path = card[:2]
            original = old_records[label]
            lo, hi = original["start"], original["end"]
            fn = parsed[path].get((lo, hi))
            if fn is not None:
                card[3] = P.signature(fn, card[3])
                orig_menus[label] = statement_options(sources[path], parsed[path], lo, hi, lo)
    original_keys = set(keys)
    for c, selected in zip(packet["cards"][20:], packet["options"]["B"][20:]):
        key = tuple(c["key"][:2])
        assert selected["statements"] > 0
        related[key] = [selected["text"]]
    for c in graph["arms"]["A"]["shown"]:
        key = tuple(c["key"])
        if key in original_keys or key[0] not in graph["window"]:
            continue
        text = c["implementation"]["source"]
        if text not in related.setdefault(key, []):
            related[key].append(text)
    for key in related:
        if key not in keys:
            label = keys[key] = tag(len(cards) + 1)
            cards.append([label, *key, ""])
    previous = [keys[tuple(k)] for k in graph["anchors"]]
    shared = (iface, issue, cards, previous)
    base_tokens = meter.prompt(render(*shared, []))
    costs = {key: [(meter.count(P.compact([key, text])) + 1, text) for text in values]
             for key, values in orig_menus.items()}
    max_a = sum(max((cost for cost, _ in menu), default=0) for menu in costs.values())
    supplement_b = []
    for key, fragments in related.items():
        entry = [keys[key], "\n\n".join(fragments)]
        candidate = [*supplement_b, entry]
        if meter.prompt(render(*shared, candidate)) - base_tokens <= min(CAP, max_a):
            supplement_b = candidate
    prompt_b = render(*shared, supplement_b)
    tokens_b = meter.prompt(prompt_b)
    extra = tokens_b - base_tokens
    # Match actual Qwen prompt token counts, including JSON serialization boundaries.
    options = []
    adjustments = [0]
    tried = set()
    while adjustments and len(tried) < 35:
        offset = adjustments.pop(0)
        if offset in tried:
            continue
        tried.add(offset)
        supplement_a = distribute(costs, extra + offset)
        prompt_a = render(*shared, supplement_a)
        tokens_a = meter.prompt(prompt_a)
        error = tokens_b - tokens_a
        if not adjustments:
            adjustments.extend(offset + error + d for d in (0, 1, -1, 2, -2, 4, -4, 8, -8)
                               if offset + error + d not in tried and abs(offset + error + d) <= 150)
        if tokens_a - base_tokens > CAP:
            continue
        options.append((abs(tokens_a - tokens_b), prompt_a, tokens_a, supplement_a))
        if tokens_a == tokens_b:
            break
    delta, prompt_a, tokens_a, supplement_a = fine_match(shared, costs, options, tokens_b, base_tokens, meter)
    mapping = {label: list(key) for key, label in keys.items()}
    return {"iid": iid, "candidate_order": list(mapping), "keys": mapping, "width": len(mapping),
            "changed": prompt_a != prompt_b, "prompts": {"A": prompt_a, "B": prompt_b},
            "prompt_tokens": {"A": tokens_a, "B": tokens_b}, "baseline_prompt_tokens": base_tokens,
            "delta": delta, "old_keys": sorted(original_keys), "signature_base": signature_base,
            "supplement": {"A": supplement_a, "B": supplement_b}}


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    ids = S162.jload(E174 / "sample.json")["ids"]
    graph, gmeta = S162.frozen_stage(E174, "evidence", ids)
    gscore_file = E174 / "score/rows.jsonl"
    gscore = S153.indexed(gscore_file)
    gsmeta = S162.jload(gscore_file.with_name("freeze.json"))
    assert set(gscore) == set(ids) and gsmeta["rows_sha256"] == S153.text_hash(gscore_file)
    exp, emeta = S162.frozen_stage(E173, "preflight", ids)
    escore, esmeta = S162.frozen_stage(E173, "score", ids)
    assert gsmeta["evidence_sha256"] == gmeta["rows_sha256"]
    assert esmeta["preflight_rows_sha256"] == emeta["rows_sha256"]
    history = S153.indexed(BASE)
    old = S153.indexed(P.ORDINARY)
    opportunities, widths = {}, {}
    eligible = {i for i in ids if not gscore[i]["development"]}
    for i in sorted(eligible):
        union = tuples(escore[i]["new_evidence_targets"]) | tuples(gscore[i]["categories"]["window_out_of_table"]["A_shown"])
        if union:
            opportunities[i] = union
        widths[i] = len(tuples(history[i]["arms"]["B"]["cand"]) | {tuple(c["key"]) for c in escore[i]["admitted_ranks"]}
                        | {tuple(c["key"]) for c in graph[i]["arms"]["A"]["shown"] if c["key"][0] in graph[i]["window"]})
    assert len(opportunities) == 26 and sum(map(len, opportunities.values())) == 28
    pairs = cohorts(opportunities, widths, eligible)
    selected = sorted(i for p in pairs for i in (p["evidence"], p["matched"]))
    assert len(set(selected)) == len(selected) == 52
    iface = S162.jload(P.INTERFACE)
    config = iface["request_config"]
    meter = P.S171.Meter(tokenizer, config["system"])
    plan = {"experiment": EXP, "ids": selected, "matches": pairs, "interface_sha256": S153.text_hash(P.INTERFACE),
            "request_config": config, "runner_sha256": S153.text_hash(Path(__file__)),
            "173_evidence": emeta["rows_sha256"], "174_evidence": gmeta["rows_sha256"],
            "173_score": esmeta["rows_sha256"], "174_score": gsmeta["rows_sha256"], "supplement_cap": CAP}
    S153.freeze_file(out / "sample.json", plan)
    window = S153.load_issues(selected)
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, selected)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, i in enumerate(selected, 1):
            target = S163.artifact(out, "preflight", i)
            if i in done:
                assert S155.digest(target) == done[i]["packet_sha256"]
                continue
            archive = S163.artifact(E173, "preflight", i)
            assert S155.digest(archive) == exp[i]["packet_sha256"]
            packet = S163.load_packet(archive)
            assert packet["snapshot_id"] == graph[i]["snapshot_id"]
            assert graph[i]["anchors"] == history[i]["arms"]["B"]["final"]
            cards = old[i]["cand"]["B"]
            sources = S163.sources_for(db, packet["snapshot_id"], sorted({c["path"] for c in cards}))
            built = build(i, window[i], cards, packet, graph[i], sources, iface, meter)
            assert built["width"] == widths[i]
            sha = S163.write_packet(target, built)
            S140.append(path, {"iid": i, "packet_sha256": sha, "changed": built["changed"], "width": built["width"],
                               "tokens": built["prompt_tokens"], "delta": built["delta"], "signature_base": built["signature_base"],
                               "extra_tokens": {a: built["prompt_tokens"][a] - built["baseline_prompt_tokens"] for a in ARMS}})
            S153.progress("pack", n, len(selected), i, started)
    rows = S153.indexed(path)
    assert set(rows) == set(selected)
    freeze = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "sample_sha256": S153.text_hash(out / "sample.json"),
              "prompt_tokens": {a: sum(r["tokens"][a] for r in rows.values()) for a in ARMS},
              "max_pair_delta": max(r["delta"] for r in rows.values()),
              "median_pair_delta": statistics.median(r["delta"] for r in rows.values()),
              "paired_width_difference": sum(abs(a - b) for a, b in [p["widths"] for p in pairs])}
    S153.freeze_file(path.with_name("freeze.json"), freeze)
    gold = S162.R159.frozen_gold(S162.REF159)
    score = out / "score/rows.jsonl"
    score.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(score, selected)
    for i in selected:
        packet = S163.load_packet(S163.artifact(out, "preflight", i))
        targets = {k for k in tuples(gold[i]["targets"]) if k[0] in graph[i]["window"]}
        candidates = tuples(packet["keys"].values())
        old_hits = targets & tuples(graph[i]["anchors"])
        shown = {tuple(packet["keys"][k]) for k, _ in packet["supplement"]["B"]}
        value = {"iid": i, "targets": sorted(targets), "candidate_targets": sorted(targets & candidates),
                 "125_B_hits": sorted(old_hits), "new_evidence_targets": sorted(shown & targets),
                 "opportunities": sorted(opportunities.get(i, ())), "changed": rows[i]["changed"],
                 "cohort": "evidence" if i in opportunities else "matched"}
        if i not in done:
            S140.append(score, value)
    scored = S153.indexed(score)
    results = {k: sum(len(r[k]) for r in scored.values()) for k in
               ("targets", "candidate_targets", "125_B_hits", "new_evidence_targets", "opportunities")}
    S153.freeze_file(score.with_name("freeze.json"), {**results, "tasks": len(scored), "model_requests": 0,
                     "rows_sha256": S153.text_hash(score), "preflight_rows_sha256": freeze["rows_sha256"],
                     "gold_sha256": S153.text_hash(S162.REF159 / "gold/rows.jsonl")})
    print(json.dumps({**freeze, **results}, indent=2), flush=True)


def report(preflight, out):
    scores = S153.indexed(preflight / "score/rows.jsonl")
    outcomes = S153.indexed(out / "rows.jsonl")
    totals = {}
    for name in ("all", "evidence", "matched"):
        ids = [i for i, r in scores.items() if name in ("all", r["cohort"])]
        values = [outcomes[i] for i in ids]
        arms = {}
        for arm in ARMS:
            rr = [r["arms"][arm] for r in values]
            gains = sum(len(r["gains_125"]) for r in rr)
            losses = sum(len(r["losses_125"]) for r in rr)
            arms[arm] = {"hits": sum(len(r["hits"]) for r in rr), "gains": gains, "losses": losses,
                         "net": gains - losses, "new_evidence_hits": sum(len(tuples(outcomes[i]["arms"][arm]["hits"])
                                                                            & tuples(scores[i]["new_evidence_targets"])) for i in ids),
                         "tokens": sum((r["prompt_tokens"] or 0) + (r["completion_tokens"] or 0) for r in rr),
                         "valid_ten": sum(r["complete"] for r in rr)}
        gains = sum(len(r["B_gains"]) for r in values)
        losses = sum(len(r["B_losses"]) for r in values)
        deltas = [len(r["B_gains"]) - len(r["B_losses"]) for r in values]
        totals[name] = {"tasks": len(values), "targets": sum(r["targets"] for r in values),
                        "125_B_hits": sum(r["125_B_hits"] for r in values), "arms": arms,
                        "B_gains": gains, "B_losses": losses, "B_net": gains - losses,
                        "B_up": sum(d > 0 for d in deltas), "B_down": sum(d < 0 for d in deltas), "B_tied": sum(d == 0 for d in deltas)}
    S153.freeze_file(out / "groups.json", {"groups": totals, "rows_sha256": S153.text_hash(out / "rows.jsonl")})
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "run", "score"))
    parser.add_argument("--preflight", required=True, type=Path)
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--tokenizer", type=Path)
    args = parser.parse_args()
    S162.memguard.watch()
    if args.stage == "prepare":
        prepare(args.preflight, args.tokenizer)
    elif args.stage == "run":
        R.run(args.preflight, args.outdir)
        R.score(args.preflight, args.outdir)
        report(args.preflight, args.outdir)
    else:
        R.score(args.preflight, args.outdir)
        report(args.preflight, args.outdir)


if __name__ == "__main__":
    main()
