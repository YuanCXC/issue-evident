"""Compare statement and whole-function retrieval in the frozen 125 windows."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import os
import sqlite3
import statistics
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s179", ROOT / "scripts/2026-12-04-s3-call-graph-fill.py")
S179 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S179)
P, S174 = S179.P, S179.S174
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
MQ, P0 = P.S125.MQ, S140.P0
EXPERIMENT = "180-s3-statement-retrieval-fill"
PRE179 = S162.RUNS / "179-s3-call-graph-fill/20261204T194200-offline"
ARMS = ("F", "S")


def evidence_nodes(fn):
    for node in P.S171.S147.lexical(fn.body):
        if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
            yield "condition", node.test
        elif isinstance(node, ast.match_case) and node.guard is not None:
            yield "condition", node.guard
        elif isinstance(node, ast.comprehension):
            yield from (("condition", test) for test in node.ifs)
        elif isinstance(node, ast.Call):
            yield "call", node
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.NamedExpr)) or (isinstance(node, ast.AnnAssign) and node.value is not None):
            yield "assignment", node
        elif isinstance(node, ast.Return):
            yield "return", node
        elif isinstance(node, ast.Raise):
            yield "raise", node


def raw_span(lines, coordinates):
    lo, start, hi, end = coordinates
    if lo == hi:
        return lines[lo - 1][start:end].decode("utf-8")
    return b"\n".join([lines[lo - 1][start:], *lines[lo:hi - 1], lines[hi - 1][:end]]).decode("utf-8")


def corpus(packet, index):
    fdocs, sdocs = [], []
    functions, fragments = [], []
    counts = Counter()
    byte_lines = {}
    for member in packet["members"].values():
        key = tuple(member["key"])
        path = key[0]
        assert not P0._is_test_path(path)
        span = tuple(member["span"])
        fn = index.definition(key, span)
        if fn is None:
            counts["unbound_definition"] += 1
            continue
        if path not in byte_lines:
            byte_lines[path] = [line.encode("utf-8") for line in index.lines[path]]
        whole = "\n".join(index.lines[path][span[0] - 1:span[1]])
        words = P0.tokenize_text(whole)
        if not words:
            counts["function_without_tokens"] += 1
            continue
        owner = len(functions)
        functions.append((key, span))
        fdocs.append(Counter(words))
        seen = set()
        for kind, node in evidence_nodes(fn):
            coord = node.lineno, node.col_offset, node.end_lineno, node.end_col_offset
            if coord in seen:
                continue
            seen.add(coord)
            text = raw_span(byte_lines[path], coord)
            terms = P0.tokenize_text(text)
            if not terms:
                continue
            fragments.append((owner, kind, coord))
            sdocs.append(Counter(terms))
            counts[kind] += 1
    owners = {functions[i][0] for i, _, _ in fragments}
    counts.update(functions=len(fdocs), function_identities=len({key for key, _ in functions}),
                  statement_units=len(sdocs), statement_owners=len(owners))
    f_index = P0.BM25(fdocs, [sum(counter.values()) for counter in fdocs])
    s_index = P0.BM25(sdocs, [sum(counter.values()) for counter in sdocs])
    return functions, fragments, f_index, s_index, counts


def query_ranks(scores, functions, fragments=None):
    best = {}
    for j, score in enumerate(scores):
        if score <= 0:
            continue
        owner = fragments[j][0] if fragments is not None else j
        key, span = functions[owner]
        coord = fragments[j][2] if fragments is not None else ()
        item = (-score, span, coord, j)
        if key not in best or item < best[key]:
            best[key] = item
    return sorted(best.items(), key=lambda item: (item[1][0], item[0]))


def ordered(query_lists, fallback, fragments=None):
    witnesses = defaultdict(list)
    for qi, ranking in enumerate(query_lists, 1):
        for position, (key, (negative_score, span, coord, unit)) in enumerate(ranking, 1):
            point = {"query": qi, "position": position, "bm25": -negative_score, "span": span}
            if fragments is not None:
                point.update(kind=fragments[unit][1], statement_span=coord)
            witnesses[key].append(point)
    fused = MQ.rrf_merge([[key for key, _ in ranking] for ranking in query_lists], k=MQ.RRF_K, top=MQ.LIST_TOP)
    rows = []
    chosen = set(fused)
    for key in fused:
        evidence = witnesses[key]
        first = min(evidence, key=lambda x: (x["position"], x["query"], x["span"]))
        rows.append({"key": key, "span": first["span"], "fused_rank": len(rows) + 1, "retrieval": evidence})
    rows.extend({"key": key, "span": data[1], "fused_rank": None, "retrieval": []} for key, data in fallback if key not in chosen)
    return rows, len(fused)


def prepare_case(packet, sources, old, rank179, meter):
    original = {(r["path"], r["qname"]) for r in old["cand"]["B"]}
    assert {tuple(c["key"][:2]) for c in rank179["arms"]["A"]["cards"]}.isdisjoint(original)
    queries = MQ.split_queries(packet["issue"], level=MQ.DEFAULT_LEVEL)
    assert len(queries) == old["n_sub_queries"]
    index = S174.SourceIndex({p: t for p, t in sources.items() if t is not None}, {})
    try:
        fs, ss, fm, sm, counts = corpus(packet, index)
        fallback = query_ranks(fm.score_query(P0.tokenize_text(packet["issue"])), fs)
        tail = {key for key, _ in fallback}
        for key, span in sorted(fs):
            if key not in tail:
                fallback.append((key, (0, span, (), 0)))
                tail.add(key)
        fq, sq = [], []
        for _, query in queries:
            words = P0.tokenize_text(query)
            fq.append(query_ranks(fm.score_query(words), fs)[:MQ.LIST_TOP])
            sq.append(query_ranks(sm.score_query(words), fs, ss)[:MQ.LIST_TOP])
        arms = {"A179": rank179["arms"]["A"]}
        head = {}
        for arm, lists, fragments in (("F", fq, None), ("S", sq, ss)):
            ranked, n_fused = ordered(lists, fallback, fragments)
            head[arm] = ranked[:n_fused]
            arms[arm] = S179.candidates(index, ranked, meter, original)
        return {"queries": queries, "index_counts": counts, "heads": head, "arms": arms}
    finally:
        index.close()


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    ids = S162.jload(PRE179 / "sample.json")["ids"]
    previous, prev = S162.frozen_stage(PRE179, "preflight", ids)
    source, sf = S162.frozen_stage(S163.OFFLINE, "inputs", ids)
    old = S153.indexed(P.ORDINARY)
    assert len(ids) == 299
    assert os.environ.get("PYTHONHASHSEED") == "0", "Start with PYTHONHASHSEED=0 for stable BM25 accumulation"
    meter = P.S171.Meter(tokenizer, P.S125.SYSTEM)
    S153.freeze_file(out / "sample.json", {"ids": ids, "experiment": EXPERIMENT, "source_tokens_cap": S179.SOURCE_CAP,
                     "slots": S179.SLOTS, "runner_sha256": S153.text_hash(Path(__file__)), "BM25_hash_seed": 0,
                     "179_preflight_rows_sha256": prev["rows_sha256"], "window_rows_sha256": sf["rows_sha256"],
                     "125_candidates_sha256": S153.text_hash(P.ORDINARY), "model_requests": 0, "issue_executions": 0})
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids, 1):
            dest = S163.artifact(out, "preflight", iid)
            if iid in done:
                assert S155.digest(dest) == done[iid]["packet_sha256"]
                continue
            f179 = S163.artifact(PRE179, "preflight", iid)
            f163 = S162.serial_file(S163.OFFLINE, iid)
            assert S155.digest(f179) == previous[iid]["packet_sha256"] and S155.digest(f163) == source[iid]["packet_sha256"]
            packed = S163.load_packet(f179)
            window = S162.load_packet(S163.OFFLINE, iid)
            assert packed["snapshot_id"] == window["snapshot_id"] and packed["window"] == window["files"] == old[iid]["files"]
            assert packed["original"] == P.S125.present(old[iid]["cand"]["B"], iid)
            text = S163.sources_for(db, window["snapshot_id"], window["files"])
            item = prepare_case(window, text, old[iid], packed, meter)
            sha = S163.write_packet(dest, {"iid": iid, "original_packet_sha256": previous[iid]["packet_sha256"],
                                          "snapshot_id": window["snapshot_id"], **item})
            S140.append(path, {"iid": iid, "packet_sha256": sha, "index_counts": item["index_counts"],
                               "query_count": len(item["queries"]), "arms": {a: {"cards": len(r["cards"]),
                               "source_tokens": r["source_tokens"], "skips": r["skips"]} for a, r in item["arms"].items()}})
            del item, packed, window, text
            gc.collect()
            S153.progress("statement-fill", n, len(ids), iid, started)
    rows = S153.indexed(path)
    assert set(rows) == set(ids)
    totals = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "sample_sha256": S153.text_hash(out / "sample.json"),
              "index_counts": dict(sum((Counter(r["index_counts"]) for r in rows.values()), Counter())),
              "arms": {a: {"cards": sum(r["arms"][a]["cards"] for r in rows.values()),
                           "full_five": sum(r["arms"][a]["cards"] == S179.SLOTS for r in rows.values()),
                           "source_tokens": sum(r["arms"][a]["source_tokens"] for r in rows.values()),
                           "median_tokens": statistics.median(r["arms"][a]["source_tokens"] for r in rows.values())} for a in ("A179", *ARMS)}}
    S153.freeze_file(path.with_name("freeze.json"), totals)
    print(json.dumps(totals, indent=2), flush=True)


def score(out):
    plan = S162.jload(out / "sample.json")
    ids = plan["ids"]
    pre, fr = S162.frozen_stage(out, "preflight", ids)
    prior, previous = S162.frozen_stage(PRE179, "score", ids)
    assert fr["sample_sha256"] == S153.text_hash(out / "sample.json")
    assert previous["preflight_rows_sha256"] == plan["179_preflight_rows_sha256"]
    path = out / "score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    scores = []
    for iid in ids:
        file = S163.artifact(out, "preflight", iid)
        assert S155.digest(file) == pre[iid]["packet_sha256"]
        p = S163.load_packet(file)
        ref = prior[iid]
        gold = S179.keyset(ref["target_window"])
        common = gold - S179.keyset(ref["top40_targets"]) - S179.keyset(ref["reachable_targets"])
        known_files = {t["path"] for t in S163.load_packet(S163.artifact(PRE179, "preflight", iid))["original"]}
        shown = {a: {tuple(c["key"]) for c in row["cards"]} & gold for a, row in p["arms"].items()}
        assert shown["A179"] == S179.keyset(ref["shown_targets"]["A"])
        compared = {}
        for new, base in (("F", "A179"), ("S", "A179"), ("S", "F")):
            compared[f"{new}_vs_{base}"] = {"gained": sorted(shown[new] - shown[base]), "lost": sorted(shown[base] - shown[new])}
        row = {"iid": iid, "targets": sorted(gold), "original_visible": ref["base_visible_targets"], "common_missed": sorted(common),
               "common_missed_in_original_files": sorted(k for k in common if k[0] in known_files), "compared": compared,
               "shown": {a: sorted(s) for a, s in shown.items()}, "common_missed_shown": {a: sorted(s & common) for a, s in shown.items()},
               "common_missed_fusion_head": {a: sorted(common & {tuple(c["key"]) for c in p["heads"][a]}) for a in ARMS},
               "top40_outside_shown": {a: sorted(s - S179.keyset(ref["top40_targets"])) for a, s in shown.items()}}
        row = json.loads(json.dumps(row))
        if iid in done:
            assert done[iid] == row
        else:
            S140.append(path, row)
        scores.append(row)
    details = {}
    for k in ("F_vs_A179", "S_vs_A179", "S_vs_F"):
        diffs = [(len(r["compared"][k]["gained"]), len(r["compared"][k]["lost"])) for r in scores]
        details[k] = {"gained": sum(a for a, _ in diffs), "lost": sum(b for _, b in diffs), "net": sum(a - b for a, b in diffs),
                      "up": sum(a > b for a, b in diffs), "down": sum(a < b for a, b in diffs), "tied": sum(a == b for a, b in diffs)}
    counts = {k: sum(len(r[k]) for r in scores) for k in ("targets", "original_visible", "common_missed", "common_missed_in_original_files")}
    assert (counts["common_missed"], counts["common_missed_in_original_files"]) == (48, 36)
    result = {"tasks": len(scores), "counts": counts, "compared": details,
              "arms": {a: {**fr["arms"][a], "new_shown": sum(len(r["shown"][a]) for r in scores),
                "common_missed_shown": sum(len(r["common_missed_shown"][a]) for r in scores),
                "common_missed_in_original_files_shown": sum(len(S179.keyset(r["common_missed_shown"][a]) &
                                                             S179.keyset(r["common_missed_in_original_files"])) for r in scores),
                "outside_125_top40": sum(len(r["top40_outside_shown"][a]) for r in scores),
                "common_missed_in_fusion_head": sum(len(r["common_missed_fusion_head"].get(a, ())) for r in scores)} for a in ("A179", *ARMS)},
              "rows_sha256": S153.text_hash(path), "preflight_rows_sha256": fr["rows_sha256"],
              "179_score_rows_sha256": previous["rows_sha256"], "model_requests": 0, "issue_executions": 0}
    S153.freeze_file(path.with_name("freeze.json"), result)
    print(json.dumps(result, indent=2), flush=True)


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
