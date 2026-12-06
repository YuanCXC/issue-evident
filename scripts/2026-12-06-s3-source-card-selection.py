"""Check how many gold functions are visible under small source-card budgets."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import statistics
import sys
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "source_rank_gain", ROOT / "scripts/2026-12-06-s3-source-rank-gain.py"
)
R189 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R189)
S125 = R189.S125
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import memguard


EXPERIMENT = "190-s3-source-card-selection"
WIDE = R189.RUNS / "189-s3-source-rank-gain/20261206-paired"
HISTORY = R189.RUNS / "125-multiquery-rerank/20261126-arms/requests.jsonl"
LIMITS = (20, 25)
POLICIES = ("rrf", "query_evidence", "agreement_evidence")
RSS_MB = 1200
INSTRUCTION = (
    "Locate the Python functions that must be edited for this issue. "
    "Candidate rows contain [id, 1-based file index, qualified name, first line, "
    "last line, source excerpt]. File paths are listed in files. Select ten distinct "
    "IDs from the candidates in descending likelihood of requiring an edit. "
    "Return one JSON object with a single functions field containing only the ID objects.\n"
)


def indexed_spans(db, snapshot_id, paths):
    if not paths:
        return {}
    places = ",".join("?" for _ in paths)
    rows = db.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e USING(file_version_id) "
        f"WHERE m.snapshot_id=? AND m.path IN ({places}) "
        "AND e.unit_type IN ('function', 'method')", (snapshot_id, *paths)
    )
    spans = defaultdict(set)
    for path, payload in rows:
        unit = json.loads(payload)
        name = unit.get("qualified_name") or unit.get("symbol")
        first, last = unit.get("start_line"), unit.get("end_line")
        if name and isinstance(first, int) and isinstance(last, int):
            spans[path, name].add((first, last))
    return spans


def read_cards(db, snapshot_id, identities, span_hints, old_candidates, binding):
    sources = R189.S163.sources_for(db, snapshot_id, sorted({path for path, _ in identities}))
    lines = {path: source.splitlines() for path, source in sources.items() if isinstance(source, str)}
    definitions = {path: R189.definitions(source) for path, source in sources.items() if isinstance(source, str)}
    for row in old_candidates:
        assert "\n".join(lines[row["path"]][row["start"] - 1:row["use_end"]]) == row["src"], row["path"]

    matched_nodes, unresolved = {}, []
    for key in identities:
        path, name = key
        possible = definitions.get(path, {}).get(name, ())
        hinted = [fn for fn in possible if (fn.lineno, fn.end_lineno) == span_hints.get(key)]
        matched = hinted or possible
        if len(matched) == 1:
            matched_nodes[key] = matched[0]
        else:
            unresolved.append(key)

    recovered = []
    if binding == "indexed":
        paths = sorted({path for path, _ in unresolved})
        spans = indexed_spans(db, snapshot_id, paths)
        ast_by_span = defaultdict(list)
        for path in paths:
            for nodes in definitions.get(path, {}).values():
                for fn in nodes:
                    ast_by_span[path, fn.name, fn.lineno, fn.end_lineno].append(fn)
        for key in unresolved:
            path, name = key
            leaf = name.rsplit(".", 1)[-1]
            possible = spans.get(key, set())
            if key in span_hints:
                possible = possible & {span_hints[key]}
            if len(possible) != 1:
                continue
            first, last = next(iter(possible))
            matched = ast_by_span.get((path, leaf, first, last), ())
            if len(matched) == 1:
                matched_nodes[key] = matched[0]
                recovered.append(key)

    cards, counts = {}, []
    tokenize = S125.P0.tokenize_text
    for key in identities:
        path, name = key
        fn = matched_nodes.get(key)
        if fn is None:
            continue
        first, last = fn.lineno, fn.end_lineno
        stop = min(last, first + R189.MAX_LINES - 1)
        full_body = "\n".join(lines[path][first - 1:last])
        excerpt = "\n".join(lines[path][first - 1:stop])
        cards[key] = (first, stop, excerpt)
        counts.append(Counter(tokenize(name) * 2 + tokenize(full_body)))
    return cards, counts, recovered


def rank_cards(issue, cards, counts):
    tokenize = S125.P0.tokenize_text
    index = S125.P0.BM25(counts, [sum(words.values()) for words in counts])
    keys = list(cards)

    def by_score(query):
        scores = index.score_query(tokenize(query))
        ranks = sorted(range(len(keys)), key=lambda i: (-round(scores[i], 12), keys[i]))
        return [keys[i] for i in ranks]

    queries = [text for _, text in S125.MQ.split_queries(issue, level="section")]
    lists = [by_score(text)[:S125.MQ.LIST_TOP] for text in queries]
    fused = S125.MQ.rrf_merge(lists, top=len(cards))
    head = set(fused)
    order = fused + [key for key in by_score(issue) if key not in head]
    visible_terms = {key: set(tokenize(card[2])) for key, card in cards.items()}
    features = defaultdict(list)
    for qid, (query, ranking) in enumerate(zip(queries, lists)):
        terms = set(tokenize(query)) & index.idf.keys()
        total = sum(index.idf[t] for t in sorted(terms))
        if not total:
            continue
        for rank, key in enumerate(ranking, 1):
            weight = total * (S125.MQ.RRF_K + rank)
            for term in sorted(terms & visible_terms[key]):
                features[key].append(((qid, term), index.idf[term] / weight))
    return order, features


def cover_queries(order, features, limit, seed=()):
    selected = list(seed)
    visible = {term for key in selected for term, _ in features[key]}
    remaining = dict.fromkeys(order)
    for key in selected:
        remaining.pop(key)
    while len(selected) < limit and remaining:
        choice = max(remaining, key=lambda key: sum(weight for term, weight in features[key] if term not in visible))
        remaining.pop(choice)
        selected.append(choice)
        visible.update(term for term, _ in features[choice])
    return selected


def pack(issue, cards, selected, meter, cap):
    for width in range(len(selected), -1, -1):
        prefix = selected[:width]
        paths = list(dict.fromkeys(path for path, _ in prefix))
        file_ids = {path: i for i, path in enumerate(paths, 1)}
        items = [[i, file_ids[key[0]], key[1], *cards[key]] for i, key in enumerate(prefix, 1)]
        prompt = INSTRUCTION + R189.encode_json({"issue": issue, "files": paths, "candidates": items})
        usage = meter.prompt(prompt)
        if usage <= cap:
            record = {"input_tokens": usage, "width": width, "prompt_sha256": R189.digest(prompt),
                      "ranges": [[*key, *cards[key][:2]] for key in prefix]}
            return record, prompt
    raise ValueError("The issue alone exceeds its historical input budget")


def prepare(out, steps, binding):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    rows, frozen = R189.checked_input(WIDE)
    baseline = R189.read_jsonl(R189.SOURCES["base"])
    ranks = R189.read_jsonl(R189.SOURCES["rank"])
    routes = R189.read_jsonl(R189.SOURCES["routes"])
    with HISTORY.open(encoding="utf-8") as stream:
        history = {r["iid"]: r for line in stream if (r := json.loads(line))["stage"] == "B" and r["status"] == "ok"}
    assert rows.keys() == baseline.keys() == ranks.keys() == routes.keys() == history.keys()
    assert len(rows) == 299
    path = out / "rows.jsonl"
    R189.freeze_json(out / "manifest.json", {
        "experiment": EXPERIMENT, "ids": sorted(rows), "limits": LIMITS, "policies": POLICIES, "binding": binding,
        "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "catalogue_preflight_sha256": frozen["preflight_sha256"],
        "baseline_sha256": sha256(HISTORY.read_bytes()).hexdigest(),
        "gold_used_for_selection": False, "model_requests": 0, "issue_executions": 0,
    })
    completed = R189.read_jsonl(path)
    assert completed.keys() <= rows.keys()
    for iid, record in completed.items():
        assert sha256((out / "packets" / f"{iid}.json.gz").read_bytes()).hexdigest() == record["packet_sha256"]
    pending = [iid for iid in sorted(rows) if iid not in completed]
    if steps is not None:
        pending = pending[:steps]
    started = time.monotonic()
    high_water = 0.0
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    with closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate(pending, len(completed) + 1):
            local = R189.read_packet("local", iid)
            old = baseline[iid]["cand"]["B"]
            original = S125.build_prompt(local["issue"], S125.present(old, iid))
            cap = history[iid]["prompt_tokens"]
            assert R189.digest(original) == history[iid]["prompt_sha256"] and meter.prompt(original) == cap, iid
            identities, original_keys, spans = R189.catalogue(iid, baseline[iid], ranks[iid], routes[iid], local)
            wide = R189.input_packet(WIDE, rows[iid])
            assert identities == [tuple(key) for key in wide["keys"].values()]
            cards, counts, recovered = read_cards(db, local["snapshot_id"], identities, spans, old, binding)
            assert len(cards) - len(recovered) == rows[iid]["bound"], iid
            order, features = rank_cards(local["issue"], cards, counts)
            policies, prompts = {}, {}
            for limit in LIMITS:
                seed = [key for key in order[:limit] if key in original_keys]
                sequences = (order[:limit], cover_queries(order, features, limit), cover_queries(order, features, limit, seed))
                for policy, selected in zip(POLICIES, sequences):
                    label = f"{policy}-{limit}"
                    policies[label], prompts[label] = pack(local["issue"], cards, selected, meter, cap)
            destination = out / "packets" / f"{iid}.json.gz"
            R189.write_packet(destination, {"iid": iid, "prompts": prompts, "bound": sorted(cards)})
            S125.append(path, {"iid": iid, "snapshot_id": local["snapshot_id"], "width": len(identities),
                              "bound_count": len(cards), "binding_added": recovered, "input_cap": cap, "arms": policies,
                              "original": [[r["path"], r["qname"], r["start"], r["use_end"]] for r in old],
                              "packet_sha256": sha256(destination.read_bytes()).hexdigest()})
            del local, wide, identities, spans, cards, counts, features, order, prompts
            gc.collect()
            rss = memguard.check(RSS_MB, iid)
            high_water = max(high_water, rss)
            if n % 10 == 0 or n == len(completed) + 1 or n == len(completed) + len(pending):
                print(f"prepare {n}/{len(rows)} rss={rss:.0f} MiB peak={high_water:.0f} MiB "
                      f"pool_cache={len(S125.P0.Pool._cache)} elapsed={time.monotonic() - started:.1f}s", flush=True)
    if R189.read_jsonl(path).keys() == rows.keys():
        R189.freeze_json(out / "freeze.json", {"tasks": len(rows), "rows_sha256": sha256(path.read_bytes()).hexdigest()})


def score(out):
    import gzip

    path = out / "rows.jsonl"
    freeze = json.loads((out / "freeze.json").read_text(encoding="utf-8"))
    assert sha256(path.read_bytes()).hexdigest() == freeze["rows_sha256"]
    rows = R189.read_jsonl(path)
    targets = R189.read_jsonl(R189.SOURCES["gold"])
    old = R189.read_jsonl(R189.SOURCES["historic"])
    wide_rows, _ = R189.checked_input(WIDE)
    assert rows.keys() == targets.keys() == old.keys() == wide_rows.keys() and len(rows) == freeze["tasks"]
    scored = []
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    for iid, row in rows.items():
        target = targets[iid]
        assert row["snapshot_id"] == target["snapshot_id"], iid
        gold = set(map(tuple, target["targets"]))
        patches = defaultdict(set)
        for file in target["files"]:
            for change in file["edits"]:
                if change["side"] == "old" and change.get("target") and isinstance(change.get("line"), int):
                    patches[tuple(change["target"])].add(change["line"])
        ref_hits = gold & set(map(tuple, old[iid]["arms"]["B"]["final"]))
        ref_visible = gold & {tuple(item[:2]) for item in row["original"]}
        arms = {}
        wide = R189.input_packet(WIDE, wide_rows[iid])
        wide_keys = set(map(tuple, wide["keys"].values()))
        blob = (out / "packets" / f"{iid}.json.gz").read_bytes()
        assert sha256(blob).hexdigest() == row["packet_sha256"], iid
        saved = json.loads(gzip.decompress(blob))
        bound = set(map(tuple, saved["bound"]))
        assert bound <= wide_keys and len(bound) == row["bound_count"], iid
        for label, arm in {"reference": {"ranges": row["original"], "width": len(row["original"]),
                                        "input_tokens": row["input_cap"]}, **row["arms"]}.items():
            spans = arm["ranges"]
            visible = gold & {tuple(item[:2]) for item in spans}
            old_lines = {tuple(item[:2]) for item in spans if any(item[2] <= line <= item[3]
                         for line in patches.get(tuple(item[:2]), ()))} & gold
            if label != "reference":
                prompt = saved["prompts"][label]
                assert R189.digest(prompt) == arm["prompt_sha256"], (iid, label)
                assert meter.prompt(prompt) == arm["input_tokens"] <= row["input_cap"], (iid, label)
                assert len(spans) == len({tuple(item[:2]) for item in spans}) <= int(label.rsplit("-", 1)[1])
                assert {tuple(item[:2]) for item in spans} <= bound
            arms[label] = {"width": arm["width"], "input_tokens": arm["input_tokens"], "visible": sorted(visible),
                           "old_edit_line": sorted(old_lines), "prior_hits_retained": sorted(ref_hits & visible),
                           "added": sorted(visible - ref_visible), "removed": sorted(ref_visible - visible)}
        scored.append({"iid": iid, "targets": len(gold), "catalogue": len(gold & wide_keys),
                       "bound": len(gold & bound), "gold_with_old_line": len(gold & patches.keys()), "arms": arms})
    summary = {"tasks": len(rows), "targets": sum(r["targets"] for r in scored), "model_requests": 0,
               "issue_executions": 0, "catalogue": sum(r["catalogue"] for r in scored),
               "catalogue_width_median": statistics.median(r["width"] for r in rows.values()),
               "bound": sum(r["bound"] for r in scored), "gold_with_old_line": sum(r["gold_with_old_line"] for r in scored),
               "arms": {}}
    for label in scored[0]["arms"]:
        arm = [r["arms"][label] for r in scored]
        summary["arms"][label] = {field: sum(len(a[field]) for a in arm) for field in
                                  ("visible", "old_edit_line", "added", "removed", "prior_hits_retained")}
        summary["arms"][label].update(width_median=statistics.median(a["width"] for a in arm),
                                      input_median=statistics.median(a["input_tokens"] for a in arm),
                                      input_total=sum(a["input_tokens"] for a in arm))
    assert summary["targets"] == 321 and summary["catalogue"] == 298
    assert summary["arms"]["reference"]["visible"] == 210
    assert summary["arms"]["reference"]["prior_hits_retained"] == 195
    scored_text = "".join(R189.encode_json(row) + "\n" for row in scored)
    with (out / "scored.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(scored_text)
    R189.freeze_json(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--binding", choices=("exact", "indexed"), default="indexed")
    args = parser.parse_args()
    memguard.watch(RSS_MB)
    if args.stage == "prepare":
        prepare(args.out, args.steps, args.binding)
    else:
        score(args.out)


if __name__ == "__main__":
    main()
