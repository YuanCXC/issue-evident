"""Freeze same-budget five-card graph and rank additions, then score visibility."""
from __future__ import annotations

import argparse
import gc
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


S174 = load("s174", "2026-12-04-s3-on-demand-receiver.py")
P = load("s173", "2026-12-03-s3-evidence-preserving-expansion.py")
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
E173 = S162.RUNS / "173-s3-evidence-preserving-expansion/20261203T215929-offline"
E174 = S162.RUNS / "174-s3-on-demand-receiver/20261204T111600-offline"
EXPERIMENT = "179-s3-call-graph-fill"
ARMS = ("A", "B")
SOURCE_CAP = 400
SLOTS = 5


def keyset(values):
    return {tuple(k) for k in values}


def forward(graph, roots, window):
    calls = {}
    best = {}
    root_keys = set(roots)

    def successors(key):
        if key not in calls:
            calls[key] = sorted(S174.current_edges(graph, key, window))
        return calls[key]

    def note(hops, rank, path):
        key = path[-1]
        if key not in root_keys:
            record = (hops, rank, path)
            best[key] = min(best.get(key, record), record)

    for rank, root in enumerate(roots, 1):
        for one in successors(root):
            note(1, rank, (root, one))
            for two in successors(one):
                note(2, rank, (root, one, two))
    return [{"key": k, "hops": h, "root_rank": r, "call_path": path}
            for k, (h, r, path) in sorted(best.items(), key=lambda item: (*item[1][:2], item[0]))]


def token_count(cards, meter):
    return meter.count("\n\n".join(c["source"] for c in cards))


def candidates(index, ranked, meter, originals):
    kept, menus = [], []
    seen = set(originals)
    skips = Counter()
    for item in ranked:
        key = tuple(item["key"][:2])
        if key in seen:
            skips["already_listed"] += 1
            continue
        fn = index.definition(key, item.get("span"))
        if fn is None:
            skips["definition_unbound"] += 1
            continue
        path = key[0]
        span = fn.lineno, fn.end_lineno
        _, options, _ = P.excerpts(fn, index.sources[path], (*key, *span), None, meter)
        if not options:
            skips["no_executable_excerpt"] += 1
            continue
        base = {**item, "key": key, "span": span}
        first = min(options, key=lambda x: (meter.count(x["text"]), -x["statements"]))
        card = {**base, "source": first["text"], "complete_statements": first["statements"]}
        if token_count([*kept, card], meter) > SOURCE_CAP:
            skips["source_budget"] += 1
            continue
        kept.append(card)
        menus.append(options)
        seen.add(key)
        if len(kept) == SLOTS:
            break
    for i, options in enumerate(menus):
        current = token_count(kept, meter)
        cap = current + (SOURCE_CAP - current) // (len(kept) - i)
        card = kept[i]
        for opt in sorted(options, key=lambda x: (x["statements"], x["cost"]), reverse=True):
            if opt["statements"] < card["complete_statements"]:
                break
            enlarged = {**card, "source": opt["text"], "complete_statements": opt["statements"]}
            if token_count([*kept[:i], enlarged, *kept[i + 1:]], meter) <= cap:
                kept[i] = enlarged
                break
    return {"cards": kept, "source_tokens": token_count(kept, meter), "skips": dict(skips)}


def old_visible(index, original):
    displayed = set()
    for card in original:
        key = card["path"], card["qname"]
        fn = index.definition(key, (card["start"], card["end"]))
        if fn is None:
            continue
        nodes = P.S171.S147.lexical(fn.body, skip_comprehensions=True)
        if any(P.relevant_node(n) and n.end_lineno <= card["use_end"] for n in nodes):
            displayed.add(key)
    return sorted(displayed)


def one(world, original, rank, window, meter):
    assert world.snapshot_id == rank["snapshot_id"]
    roots = [(row["path"], row["qname"]) for row in original]
    assert [[*key, row["start"], row["end"]] for key, row in zip(roots, original)] == rank["original20"]
    graph = S174.GRAPH.StructGraph(world)
    sources = {p: world.content[p] for p in window if p in world.content}
    assert all(p in sources for p, _ in roots)
    index = S174.SourceIndex(sources, world.units_by_path)
    try:
        reachable = forward(graph, roots, sources)
        ranked = [{"key": row["key"][:2], "span": tuple(row["key"][2:]), "rank": row["rank"]} for row in rank["next"]]
        valid = {"A": candidates(index, ranked, meter, roots), "B": candidates(index, reachable, meter, roots)}
        return {"snapshot_id": world.snapshot_id, "window": window, "original": P.S125.present(original, world.iid),
                "original_visible": old_visible(index, original), "reachable": reachable, "arms": valid}
    finally:
        index.close()
        S174.GRAPH._load_snapshot_payload.cache_clear()
        S174.GRAPH._load_class_units.cache_clear()


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    ids = S162.jload(E173 / "cohort.json")["ids"]
    ranked, rank_freeze = S162.frozen_stage(E173, "ranking", ids)
    original = S153.indexed(P.ORDINARY)
    assert len(ids) == 299 == len(original)
    iface = S162.jload(P.INTERFACE)
    meter = P.S171.Meter(tokenizer, iface["request_config"]["system"])
    S153.freeze_file(out / "sample.json", {"ids": ids, "experiment": EXPERIMENT, "source_cap": SOURCE_CAP, "slots": SLOTS,
                     "ranking_sha256": rank_freeze["rows_sha256"], "125_candidates_sha256": S153.text_hash(P.ORDINARY),
                     "runner_sha256": S153.text_hash(Path(__file__)), "model_requests": 0, "issue_executions": 0})
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for j, i in enumerate(ids, 1):
        dest = S163.artifact(out, "preflight", i)
        if i in done:
            assert S155.digest(dest) == done[i]["packet_sha256"]
            continue
        ref = original[i]
        w = S140.P1.P1World(i, query_mode="single")
        try:
            r = one(w, ref["cand"]["B"], ranked[i], ref["files"], meter)
            sha = S163.write_packet(dest, r)
            S140.append(path, {"iid": i, "packet_sha256": sha, "reachable": len(r["reachable"]), "snapshot_id": r["snapshot_id"],
                              "arms": {a: {"count": len(r["arms"][a]["cards"]), "source_tokens": r["arms"][a]["source_tokens"],
                                           "skips": r["arms"][a]["skips"]} for a in ARMS}})
        finally:
            w.close()
            del w
            gc.collect()
        S153.progress("graph-fill", j, len(ids), i, started)
    rows = S153.indexed(path)
    assert set(rows) == set(ids)
    manifest = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "sample_sha256": S153.text_hash(out / "sample.json"),
                "reachable": sum(r["reachable"] for r in rows.values()),
                "arms": {a: {"cards": sum(r["arms"][a]["count"] for r in rows.values()),
                             "full_five": sum(r["arms"][a]["count"] == SLOTS for r in rows.values()),
                             "source_tokens": sum(r["arms"][a]["source_tokens"] for r in rows.values()),
                             "median_tokens": statistics.median(r["arms"][a]["source_tokens"] for r in rows.values())} for a in ARMS}}
    S153.freeze_file(path.with_name("freeze.json"), manifest)
    print(json.dumps(manifest, indent=2), flush=True)


def score(out):
    plan = S162.jload(out / "sample.json")
    ids = plan["ids"]
    pre, freeze = S162.frozen_stage(out, "preflight", ids)
    assert freeze["sample_sha256"] == S153.text_hash(out / "sample.json")
    rank, rank_freeze = S162.frozen_stage(E173, "ranking", ids)
    assert rank_freeze["rows_sha256"] == plan["ranking_sha256"]
    gold = S162.R159.frozen_gold(S162.REF159)
    old_graph_path = E174 / "score/rows.jsonl"
    old_graph = S153.indexed(old_graph_path)
    assert S153.text_hash(old_graph_path) == S162.jload(old_graph_path.with_name("freeze.json"))["rows_sha256"]
    path = out / "score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    output = []
    for i in ids:
        dest = S163.artifact(out, "preflight", i)
        assert S155.digest(dest) == pre[i]["packet_sha256"]
        p = S163.load_packet(dest)
        assert p["snapshot_id"] == gold[i]["snapshot_id"]
        targets = {t for t in keyset(gold[i]["targets"]) if t[0] in p["window"]}
        base = {tuple(row[:2]) for row in rank[i]["original20"]}
        top40 = base | {tuple(row["key"][:2]) for row in rank[i]["next"]}
        top25 = base | {tuple(row["key"][:2]) for row in rank[i]["next"] if row["rank"] <= 25}
        reach = {tuple(row["key"]): row["hops"] for row in p["reachable"]}
        old_shown = keyset(old_graph[i]["categories"]["window_out_of_table"]["A_shown"]) - top40
        arm_keys = {a: {tuple(c["key"]) for c in p["arms"][a]["cards"]} for a in ARMS}
        assert set(reach).isdisjoint(base) and arm_keys["B"] <= reach.keys() and arm_keys["A"] <= top40 - base
        acts = {a: targets & choices for a, choices in arm_keys.items()}
        gained, lost = acts["B"] - acts["A"], acts["A"] - acts["B"]
        row = {"iid": i, "target_window": sorted(targets), "base_candidate_targets": sorted(targets & base),
               "base_visible_targets": sorted(targets & keyset(p["original_visible"])), "top25_targets": sorted(targets & top25),
               "top40_targets": sorted(targets & top40), "reachable_targets": sorted(targets & reach.keys()),
               "reachable_1hop_targets": sorted(t for t in targets if reach.get(t) == 1),
               "reachable_beyond_40": sorted((targets & reach.keys()) - top40),
               "shown_targets": {a: sorted(acts[a]) for a in ARMS}, "B_gained": sorted(gained), "B_lost": sorted(lost),
               "B_gained_beyond_40": sorted(gained - top40), "174_shown_beyond_40": sorted(old_shown),
               "174_targets_reached": sorted(old_shown & reach.keys()), "174_targets_shown": sorted(old_shown & acts["B"]),
               "source_tokens": {a: p["arms"][a]["source_tokens"] for a in ARMS}}
        row = json.loads(json.dumps(row))
        if i in done:
            assert row == done[i]
        else:
            S140.append(path, row)
        output.append(row)
    keys = ("target_window", "base_candidate_targets", "base_visible_targets", "top25_targets", "top40_targets",
            "reachable_targets", "reachable_1hop_targets", "reachable_beyond_40", "B_gained", "B_lost", "B_gained_beyond_40",
            "174_shown_beyond_40", "174_targets_reached", "174_targets_shown")
    count = {k: sum(len(r[k]) for r in output) for k in keys}
    deltas = [len(r["B_gained"]) - len(r["B_lost"]) for r in output]
    totals = {"tasks": len(output), "counts": count, "B_net": sum(deltas),
              "B_up": sum(d > 0 for d in deltas), "B_down": sum(d < 0 for d in deltas), "B_tied": sum(d == 0 for d in deltas),
              "arms": {a: {**freeze["arms"][a], "new_shown_targets": sum(len(r["shown_targets"][a]) for r in output)} for a in ARMS},
              "model_requests": 0, "issue_executions": 0, "rows_sha256": S153.text_hash(path),
              "preflight_rows_sha256": freeze["rows_sha256"], "gold_sha256": S153.text_hash(S162.REF159 / "gold/rows.jsonl")}
    S153.freeze_file(path.with_name("freeze.json"), totals)
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score", "all"))
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--tokenizer", type=Path)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    S162.memguard.watch(S140.S.RSS_LIMIT)
    if args.stage in {"prepare", "all"}:
        prepare(args.outdir, args.tokenizer)
    if args.stage in {"score", "all"}:
        score(args.outdir)


if __name__ == "__main__":
    main()
