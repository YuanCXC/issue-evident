"""Compare fixed-budget source selection on a shared wide function catalogue."""
from __future__ import annotations

import argparse
import ast
import gc
import gzip
import importlib.util
import json
import random
import sqlite3
import statistics
import sys
import time
import warnings
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from itertools import groupby
from math import log1p
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S125 = load("s125", "2026-11-26-s3-multiquery-rerank.py")
S171 = load("s171", "2026-12-03-s3-issue-effect-excerpts.py")
S168, S163, R165 = S171.S168, S171.S163, S171.R165
memguard = S125.memguard
RUNS = ROOT / "runs/s3-function-locator"
EXPERIMENT = "189-s3-source-rank-gain"
SOURCES = {
    "base": RUNS / "125-multiquery-rerank/20261126-candidates/candidates.jsonl",
    "historic": RUNS / "125-multiquery-rerank/20261126-arms/rows.jsonl",
    "rank": RUNS / "173-s3-evidence-preserving-expansion/20261203T215929-offline/ranking/rows.jsonl",
    "routes": RUNS / "126-four-route-rrf/20261126-arms/rows.jsonl",
    "local": RUNS / "162-s3-static-constraint-localization/20261202T210111-offline/inputs",
    "calls": RUNS / "187-s3-cross-window-chains/20261205-cross-window/prepare",
    "graphs": RUNS / "188-s3-multi-graph-routing/20261205-graph-anchors/prepare",
    "global": ROOT / "runs/s2-recovery/054-cross-file-search/20261119-clean-offline299/inputs",
    "gold": RUNS / "159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl",
    "tokenizer": RUNS / "187-s3-cross-window-chains/20261205-cross-window/tokenizer.json.tmp",
}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef)
ARMS = ("A", "B")
RSS_LIMIT = 1200
MAX_LINES = 12
MAX_INPUT = 22000
RANK_OFFSET = 60
SYSTEM = S125.SYSTEM
INSTRUCTION = (
    "Locate the ten Python functions most likely to require edits to fix the issue. "
    "The function catalogue groups candidate IDs by directory, file, and enclosing scope. "
    "All listed IDs are eligible. Source excerpts are provided for some functions. "
    "Use the issue, catalogue, and available source evidence to choose exactly ten distinct IDs "
    "in descending likelihood of needing an edit. Copy each ID exactly. "
    "Return one JSON object with the sole field locations, containing the ten ID strings.\n"
)


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def read_jsonl(path, key="iid"):
    data = {}
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    row = json.loads(line)
                    assert row[key] not in data, (path, row[key])
                    data[row[key]] = row
    return data


def read_packet(name, iid):
    with gzip.open(SOURCES[name] / (iid + ".json.gz"), "rt", encoding="utf-8") as stream:
        return json.load(stream)


def write_packet(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(gzip.compress(encode_json(value).encode("utf-8"), mtime=0))
    temporary.replace(path)


def freeze_json(path, value):
    data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if path.exists():
        assert path.read_bytes() == data, path
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)


def key(row):
    return row["path"], row["qname"]


def catalogue(iid, base, ranking, routes, local):
    original = {key(row): row for row in reversed(base["cand"]["B"])}
    assert set(original) == {tuple(row[:2]) for row in ranking["original20"]}
    spans = {tuple(row["key"]): tuple(row["span"]) for row in local["members"].values()}
    for row in ranking["next"]:
        spans[tuple(row["key"][:2])] = tuple(row["key"][2:])
    calls = read_packet("calls", iid)
    graphs = read_packet("graphs", iid)
    assert ranking["snapshot_id"] == local["snapshot_id"] == calls["snapshot_id"] == graphs["snapshot_id"]
    assert base["files"] == local["files"] == calls["files"] == graphs["files"]
    inside = set(original)
    inside.update(tuple(row["key"][:2]) for row in ranking["next"])
    inside.update(tuple(row["key"]) for i, row in local["members"].items() if int(i) <= 200)
    for route in routes["route_lists_W"].values():
        inside.update(tuple(row[:2]) for row in route)
    inside.update(tuple(row) for row in calls["reachable"]["window"]["4"])
    for menu in graphs["menu"]:
        if menu["id"][0] in "RDH":
            for position, _ in menu["candidates"]:
                row = graphs["library"][position]
                identity = key(row)
                inside.add(identity)
                spans.setdefault(identity, tuple(row["span"]))
    window = set(base["files"])
    assert all(path in window for path, _ in inside)
    retrieval = json.loads((SOURCES["global"] / f"{iid}.json").read_text(encoding="utf-8"))
    assert retrieval["seeds"] == base["files"][:10]
    outside = {tuple(row) for row in retrieval["function_keys_top400"] if row[0] not in window}
    for identity, row in original.items():
        spans[identity] = (row["start"], row["end"])
    return sorted(inside | outside), set(original), spans


def letter_id(number):
    result = ""
    while number:
        number, rem = divmod(number - 1, 26)
        result = chr(65 + rem) + result
    return result


def format_catalogue(identities):
    labels = {identity: letter_id(i) for i, identity in enumerate(identities, 1)}
    lines = []
    for directory, group in groupby(identities, lambda identity: PurePosixPath(identity[0]).parent):
        lines.append(f"{directory}/")
        for path, members in groupby(group, lambda identity: identity[0]):
            lines.append(f"  {PurePosixPath(path).name}")
            groups = defaultdict(list)
            for identity in members:
                scope, _, leaf = identity[1].rpartition(".")
                groups[scope or "."].append(f"{labels[identity]}={leaf}")
            for scope, values in groups.items():
                lines.append(f"    {scope} {' '.join(values)}")
    return labels, "\n".join(lines)


def definitions(source):
    result = defaultdict(list)
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return result

    def visit(node, scope=""):
        if isinstance(node, SCOPES):
            scope = f"{scope}.{node.name}" if scope else node.name
        if isinstance(node, FUNCTIONS):
            result[scope].append(node)
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree)
    return result


def statements(node):
    """Complete local statements, excluding nested definitions and docstrings."""
    pending = list(reversed(node.body))
    while pending:
        stmt = pending.pop()
        if isinstance(stmt, SCOPES):
            continue
        if isinstance(stmt, ast.stmt) and not (
            isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
        ) and stmt.end_lineno - stmt.lineno < MAX_LINES:
            yield stmt.lineno, stmt.end_lineno
        pending.extend(reversed([
            child for child in ast.iter_child_nodes(stmt)
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))
        ]))


class RankGain:
    """One candidate changes at a time, with frozen BM25 lengths and IDF."""

    def __init__(self, identities, descriptors, full_counts, queries):
        n = len(identities)
        lengths = [max(1, sum(counts.values())) for counts in full_counts]
        average = statistics.mean(lengths)
        self.norm = [1.2 * (0.25 + 0.75 * length / average) for length in lengths]
        df = Counter(term for counts in full_counts for term in counts)
        idf = {term: log1p((n - count + 0.5) / (count + 0.5)) for term, count in df.items()}
        self.weights = []
        for query in queries:
            self.weights.append({term: idf[term] * count for term, count in query.items() if term in idf})
        self.competitors = []
        self.base_scores = []
        for weights in self.weights:
            baseline = [sum(self.term_score(freq, i) * weights.get(term, 0.0)
                            for term, freq in descriptor.items()) for i, descriptor in enumerate(descriptors)]
            self.base_scores.append(baseline)
            self.competitors.append(sorted(baseline))
        self.descriptors = descriptors

    def term_score(self, tf, i):
        return 2.2 * tf / (tf + self.norm[i])

    def delta(self, index, terms):
        if not terms:
            return 0.0
        old_tf = self.descriptors[index]
        increases = {t: self.term_score(old_tf[t] + tf, index) - self.term_score(old_tf[t], index)
                     for t, tf in terms.items()}
        result = 0.0
        for weights, base, ranks in zip(self.weights, self.base_scores, self.competitors):
            old_score = base[index]
            delta = sum(amount * weights.get(term, 0.0) for term, amount in increases.items())
            if delta > 0:
                before = len(ranks) - bisect_right(ranks, old_score) + 1
                after = len(ranks) - bisect_right(ranks, old_score + delta) + 1
                result += 1 / (RANK_OFFSET + after) - 1 / (RANK_OFFSET + before)
        return result


def render(instruction, evidence, order):
    body = "\n".join(encode_json(row["block"]) for cid, row in sorted(evidence.items(), key=lambda item: order[item[0]]))
    return instruction + body


def build(db, iid, base, ranking, routes, meter):
    local = read_packet("local", iid)
    identities, original_keys, span_hints = catalogue(iid, base, ranking, routes, local)
    labels, listing = format_catalogue(identities)
    order = {labels[identity]: i for i, identity in enumerate(identities)}
    source_by_file = S163.sources_for(db, local["snapshot_id"], sorted({path for path, _ in identities}))
    files = {p: s.splitlines() for p, s in source_by_file.items() if isinstance(s, str)}
    functions = {p: definitions(s) for p, s in source_by_file.items() if isinstance(s, str)}
    tokenize = S125.P0.tokenize_text
    queries = [Counter(tokenize(q)) for _, q in S125.MQ.split_queries(local["issue"], level="section")]
    query_terms = set().union(*queries)
    descriptors = [Counter(tokenize(f"{p} {n}")) for p, n in identities]
    full_counts, bound = [], []
    for identity, descriptor in zip(identities, descriptors):
        path, name = identity
        possible = functions.get(path, {}).get(name, ())
        hint = span_hints.get(identity)
        matching = [fn for fn in possible if (fn.lineno, fn.end_lineno) == hint]
        fn = matching[0] if len(matching) == 1 else possible[0] if len(possible) == 1 else None
        bound.append(fn)
        raw_function = "\n".join(files[path][fn.lineno - 1:fn.end_lineno]) if fn else ""
        full_counts.append(descriptor + Counter(tokenize(raw_function)))
    ranker = RankGain(identities, descriptors, full_counts, queries)
    instruction = (INSTRUCTION + "\nIssue\n" + local["issue"] + "\n\nFunction catalogue\n"
                   + listing + "\n\nSource excerpts [ID, first line, last line, source]\n")

    def evidence(cid, first, last, source, gain):
        block = [cid, first, last, source]
        return {"block": block, "gain": gain, "tokens": meter.count(encode_json(block) + "\n")}

    ordinary = {}
    for row in base["cand"]["B"]:
        cid = labels[key(row)]
        if cid not in ordinary:
            original = [cid, row["start"], row["use_end"], row["src"]]
            ordinary[cid] = evidence(*original, ranker.delta(order[cid], Counter(tokenize(row["src"]))))
    assert set(ordinary) == {labels[k] for k in original_keys}
    options = []
    pool_digest = sha256()
    for i, (identity, node) in enumerate(zip(identities, bound)):
        if node is None:
            continue
        cid = labels[identity]
        values = []
        for first, last in sorted(set(statements(node))):
            source = "\n".join(files[identity[0]][first - 1:last])
            relevant = Counter(term for term in tokenize(source) if term in query_terms)
            gain = ranker.delta(i, relevant)
            if gain > 0:
                values.append(evidence(cid, first, last, source, gain))
        # Keep every cost/gain combination that is useful to a budgeted allocator.
        # Longer excerpts producing no extra gain are dominated.
        best = 0.0
        for row in sorted(values, key=lambda row: (row["tokens"], -row["gain"], row["block"][1])):
            if row["gain"] > best:
                pool_digest.update(encode_json(row["block"]).encode("utf-8"))
                options.append(row)
                best = row["gain"]

    exact_a = meter.prompt(render(instruction, ordinary, order))
    source_cap = sum(row["tokens"] for row in ordinary.values())
    current = dict(ordinary)
    swaps = []
    now = source_cap
    for new in sorted(options, key=lambda row: (-row["gain"] / row["tokens"], -row["gain"], row["block"][:3])):
        cid = new["block"][0]
        if cid not in current and now + new["tokens"] <= source_cap:
            current[cid] = new
            now += new["tokens"]
            swaps.append((None, None, cid, new))
            continue
        possible = [cid] if cid in current else list(current)
        possible = [x for x in possible if current[x]["gain"] + 1e-12 < new["gain"]
                    and now - current[x]["tokens"] + new["tokens"] <= source_cap]
        if not possible:
            continue
        other = min(possible, key=lambda x: (current[x]["gain"], -current[x]["tokens"], order[x]))
        old = current.pop(other)
        current[cid] = new
        now += new["tokens"] - old["tokens"]
        swaps.append((other, old, cid, new))
    exact_b = meter.prompt(render(instruction, current, order))
    while exact_b > exact_a:
        other, old, cid, _ = swaps.pop()
        del current[cid]
        if other is not None:
            current[other] = old
        exact_b = meter.prompt(render(instruction, current, order))
    assert sum(row["tokens"] for row in current.values()) <= source_cap
    assert exact_b <= exact_a <= MAX_INPUT
    a = render(instruction, ordinary, order)
    b = render(instruction, current, order)
    return {
        "iid": iid, "snapshot_id": local["snapshot_id"], "order": list(order),
        "keys": dict(zip(order, identities)), "catalogue_sha256": digest(listing),
        "prompts": {"A": a, "B": b}, "prompt_tokens": {"A": exact_a, "B": exact_b},
        "prompt_sha256": {"A": digest(a), "B": digest(b)},
        "source_tokens": {"A": source_cap, "B": sum(x["tokens"] for x in current.values())},
        "source": {"A": list(ordinary.values()), "B": list(current.values())},
        "options": len(options), "options_sha256": pool_digest.hexdigest(),
        "bound": sum(node is not None for node in bound), "same_prompt": a == b,
        "swaps": [[old["block"][:3] if old else None, new["block"][:3]] for _, old, _, new in swaps],
    }


def prepare(out, limit):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    meter = S171.Meter(SOURCES["tokenizer"], SYSTEM)
    baseline = read_jsonl(SOURCES["base"])
    rank = read_jsonl(SOURCES["rank"])
    routes = read_jsonl(SOURCES["routes"])
    assert baseline.keys() == rank.keys() == routes.keys() and len(baseline) == 299
    ids = sorted(baseline)[:limit] if limit else sorted(baseline)
    rows_file = out / "preflight" / "rows.jsonl"
    done = read_jsonl(rows_file)
    assert set(done) <= set(ids)
    freeze_json(rows_file.with_name("manifest.json"), {
        "experiment": EXPERIMENT, "script_sha256": digest(Path(__file__).read_text(encoding="utf-8")),
        "tasks": ids, "model": S125.MODEL, "temperature": 0.3, "max_output": R165.P.MAX_OUTPUT,
        "sources": {k: str(v.relative_to(ROOT)).replace("\\", "/") for k, v in SOURCES.items()},
        "rank_offset": RANK_OFFSET, "max_statement_lines": MAX_LINES, "model_calls": 0,
    })
    start = time.monotonic()
    with closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        for n, iid in enumerate(ids, 1):
            if iid in done:
                continue
            packet = build(db, iid, baseline[iid], rank[iid], routes[iid], meter)
            file = rows_file.parent / "packets" / (iid + ".json.gz")
            write_packet(file, packet)
            S125.append(rows_file, {k: packet[k] for k in (
                "iid", "options", "bound", "same_prompt", "prompt_tokens", "source_tokens", "prompt_sha256"
            )} | {"width": len(packet["keys"]), "swaps": len(packet["swaps"]),
                  "packet_sha256": sha256(file.read_bytes()).hexdigest()})
            del packet
            gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if n % 10 == 0 or n == 1 or n == len(ids):
                print(f"prepare {n}/{len(ids)} rss={memguard.rss_mb():.0f}MiB elapsed={time.monotonic()-start:.1f}s", flush=True)
    completed = read_jsonl(rows_file)
    assert set(completed) == set(ids)
    freeze_json(rows_file.with_name("freeze.json"), {
        "tasks": len(ids), "preflight_sha256": sha256(rows_file.read_bytes()).hexdigest(),
        "calls": len(ids) * 2 - sum(row["same_prompt"] for row in completed.values()),
        "prompt_tokens": {a: sum(r["prompt_tokens"][a] for r in completed.values()) for a in ARMS},
        "median_width": statistics.median(r["width"] for r in completed.values()),
        "max_input": max(max(r["prompt_tokens"].values()) for r in completed.values()),
        "changed": sum(not r["same_prompt"] for r in completed.values()),
        "median_source_tokens": {a: statistics.median(r["source_tokens"][a] for r in completed.values()) for a in ARMS},
    })
    print(rows_file.with_name("freeze.json").read_text(encoding="utf-8"), flush=True)


def checked_input(out):
    folder = out / "preflight"
    frozen = json.loads((folder / "freeze.json").read_text(encoding="utf-8"))
    rows_file = folder / "rows.jsonl"
    assert sha256(rows_file.read_bytes()).hexdigest() == frozen["preflight_sha256"]
    return read_jsonl(rows_file), frozen


def input_packet(out, row):
    data = (out / "preflight" / "packets" / f"{row['iid']}.json.gz").read_bytes()
    assert sha256(data).hexdigest() == row["packet_sha256"]
    packet = json.loads(gzip.decompress(data))
    assert packet["prompt_sha256"] == row["prompt_sha256"]
    assert all(digest(packet["prompts"][arm]) == row["prompt_sha256"][arm] for arm in ARMS)
    return packet


def summarize_source(out):
    rows, frozen = checked_input(out)
    evaluation = read_jsonl(SOURCES["gold"])
    historic = read_jsonl(SOURCES["historic"])
    result = Counter()
    for iid, row in rows.items():
        packet = input_packet(out, row)
        targets = {tuple(t) for t in evaluation[iid]["targets"]}
        keys = {s: tuple(k) for s, k in packet["keys"].items()}
        result["targets"] += len(targets)
        result["catalogue"] += len(set(keys.values()) & targets)
        seen = {a: {keys[x["block"][0]] for x in packet["source"][a]} & targets for a in ARMS}
        old = set(map(tuple, historic[iid]["arms"]["B"]["final"])) & targets
        result["historical_final"] += len(old)
        for a in ARMS:
            result[f"source_{a}"] += len(seen[a])
            result[f"historical_final_with_source_{a}"] += len(old & seen[a])
        result["B_new_source_gold"] += len(seen["B"] - seen["A"])
        result["B_removed_source_gold"] += len(seen["A"] - seen["B"])
        result["B_source_gain_cases"] += bool(seen["B"] - seen["A"])
        result["B_source_loss_cases"] += bool(seen["A"] - seen["B"])
    if len(rows) == 299:
        assert result["targets"] == 321 and result["catalogue"] == 298
        assert result["source_A"] == 210 and result["historical_final"] == 195
    summary = {"preflight_sha256": frozen["preflight_sha256"], "tasks": len(rows), **result}
    freeze_json(out / "preflight" / "coverage.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def run(out):
    import concurrent.futures

    rows, frozen = checked_input(out)
    assert len(rows) == 299 and frozen["changed"] > 0
    assert (out / "preflight" / "coverage.json").is_file()
    R165.P.SYSTEM = SYSTEM
    # Budget covers the frozen input and bounded retries on rejected HTTP calls.
    R165.P.CAP = max(frozen["prompt_tokens"].values()) + len(rows) * R165.P.MAX_OUTPUT
    done = read_jsonl(out / "responses" / "rows.jsonl")
    assert done.keys() <= rows.keys()
    client = R165.Client(out)
    start = time.monotonic()

    def pair(iid):
        packet = input_packet(out, rows[iid])
        arms = ARMS if int(digest(iid)[-1], 16) % 2 else ARMS[::-1]
        events = {}
        for arm in arms:
            if events and packet["same_prompt"]:
                events[arm] = next(iter(events.values()))
                continue
            for attempt in range(3):
                label = arm if attempt == 0 else f"{arm}_retry{attempt}"
                event = client.once(iid, label, packet["prompts"][arm], packet["prompt_tokens"][arm])
                if event.get("http") not in {429, 500, 502, 503, 504}:
                    break
                if attempt < 2 and event.get("http") != 429:
                    time.sleep(2 ** attempt)
            events[arm] = event
        result = {"iid": iid, "order": list(arms), "same_prompt": packet["same_prompt"], "arms": {}}
        for arm, event in events.items():
            slots, submitted, failures = S168.decode(event.get("text", ""), set(packet["keys"]))
            if event["status"] != "ok":
                failures = {"request_error": 1}
            result["arms"][arm] = {"request_id": event["request_id"], "status": event["status"],
                                   "prompt_tokens": event.get("prompt_tokens"),
                                   "completion_tokens": event.get("completion_tokens"),
                                   "slots": [packet["keys"].get(v) for v in slots],
                                   "submitted": submitted, "failures": failures}
        return result

    try:
        pending = iter(iid for iid in sorted(rows) if iid not in done)
        with ThreadPoolExecutor(max_workers=R165.WORKERS) as executor:
            jobs = {executor.submit(pair, iid) for iid in (next(pending, None) for _ in range(R165.WORKERS)) if iid is not None}
            completed = len(done)
            while jobs:
                finished, jobs = concurrent.futures.wait(jobs, return_when=concurrent.futures.FIRST_COMPLETED)
                for job in finished:
                    S125.append(out / "responses" / "rows.jsonl", job.result())
                    completed += 1
                    if completed % 5 == 0 or completed == 1 or completed == len(rows):
                        print(f"model {completed}/{len(rows)} requests={len(client.by_pair)} "
                              f"rss={memguard.rss_mb():.0f}MiB elapsed={time.monotonic()-start:.1f}s", flush=True)
                    item = next(pending, None)
                    if item is not None:
                        jobs.add(executor.submit(pair, item))
    finally:
        client.close()
    assert read_jsonl(out / "responses" / "rows.jsonl").keys() == rows.keys()


def score(out):
    prepared, frozen = checked_input(out)
    rows = read_jsonl(out / "responses" / "rows.jsonl")
    assert rows.keys() == prepared.keys()
    target = read_jsonl(SOURCES["gold"])
    historic = read_jsonl(SOURCES["historic"])
    done = read_jsonl(out / "rows.jsonl")
    for iid, inp in rows.items():
        if iid in done:
            continue
        labels = {tuple(k) for k in target[iid]["targets"]}
        old = set(map(tuple, historic[iid]["arms"]["B"]["final"])) & labels
        hits = {a: {tuple(k) for k in inp["arms"][a]["slots"] if k is not None} & labels for a in ARMS}
        S125.append(out / "rows.jsonl", {"iid": iid, "same_prompt": inp["same_prompt"],
                   "targets": len(labels), "hits": {a: sorted(hits[a]) for a in ARMS},
                   "B_gain": sorted(hits["B"] - hits["A"]), "B_loss": sorted(hits["A"] - hits["B"]),
                   "old_hits": sorted(old), "arms": inp["arms"]})
    scored = list(read_jsonl(out / "rows.jsonl").values())
    assert len(scored) == len(rows)
    deltas = [len(r["B_gain"]) - len(r["B_loss"]) for r in scored]
    up, down = sum(x > 0 for x in deltas), sum(x < 0 for x in deltas)
    threshold = random.Random(20261206)
    bootstrap = sorted(sum(threshold.choices(deltas, k=len(deltas))) for _ in range(5000))
    requests = read_jsonl(out / "requests.jsonl", key="request_id")
    summary = {"tasks": len(rows), "target_count": sum(r["targets"] for r in scored),
               "preflight_sha256": frozen["preflight_sha256"], "old_hits": sum(len(r["old_hits"]) for r in scored),
               "B_gains": sum(len(r["B_gain"]) for r in scored), "B_losses": sum(len(r["B_loss"]) for r in scored),
               "B_delta": sum(deltas), "up": up, "down": down, "tie": len(deltas) - up - down,
               "sign_p": S125.exact_p(up, down), "delta_bootstrap_95": [bootstrap[125], bootstrap[4874]],
               "api_attempts": len(requests), "api_status": dict(Counter(r["status"] for r in requests.values())),
               "shared_prompts": sum(r["same_prompt"] for r in scored), "arms": {}}
    for a in ARMS:
        events = [r["arms"][a] for r in scored]
        summary["arms"][a] = {"hits": sum(len(r["hits"][a]) for r in scored),
                              "valid_ten": sum(not e["failures"] for e in events),
                              "prompt_tokens": sum(e["prompt_tokens"] or 0 for e in events),
                              "completion_tokens": sum(e["completion_tokens"] or 0 for e in events),
                              "old_hits_retained": sum(len(set(map(tuple,r["hits"][a])) & set(map(tuple,r["old_hits"])))
                                                       for r in scored)}
    freeze_json(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "coverage", "run", "score", "model"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert args.limit is None or args.stage == "prepare"
    memguard.watch(RSS_LIMIT)
    if args.stage == "prepare":
        prepare(args.out, args.limit)
    elif args.stage == "coverage":
        summarize_source(args.out)
    else:
        if args.stage in {"run", "model"}:
            run(args.out)
        if args.stage in {"score", "model"}:
            score(args.out)


if __name__ == "__main__":
    main()
