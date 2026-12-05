"""Freeze and compare source-bound call paths with and without outside bridges."""
from __future__ import annotations

import argparse
import ast
import gc
import json
import re
import sqlite3
import time
import warnings
from collections import Counter, deque
from collections.abc import Mapping
from contextlib import closing
from itertools import product
from pathlib import Path

import importlib.util


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S174 = load("receiver_resolution", "2026-12-04-s3-on-demand-receiver.py")
T = load("route_io", "2026-12-05-s3-front-route-two-branches.py")
S162, S163, S140, S153 = S174.S162, S174.S163, S174.S140, S174.S153
S165 = S174.S169.S165
S125 = load("frozen_125", "2026-11-26-s3-multiquery-rerank.py")
S171 = load("frozen_meter", "2026-12-03-s3-issue-effect-excerpts.py")
import memguard  # noqa: E402


EXPERIMENT = "187-s3-cross-window-chains"
CORE = T.REF / "20261126-candidates/candidates.jsonl"
ARMS = ("window", "bridge")
DEPTHS = (2, 3, 4)
GRID = tuple(product(DEPTHS, (1, 2, 3), (200, 400)))
MODEL_GRID = ((2, 1, 200), (3, 2, 400), (4, 3, 400))
MENU_SIZE = 12
RSS_LIMIT = 1200
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
CALL_OR_NAME = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\(|`([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`")
ENDPOINT_STMTS = (ast.Return, ast.Raise, ast.Assign, ast.AnnAssign, ast.AugAssign,
                  ast.Expr, ast.Assert, ast.If, ast.Try, ast.For, ast.While)
ROUTE = (
    "Select investigation paths for the issue. Each path has a candidate repository "
    "function, its source, and the static call sites and conditions that connect it "
    "to an entry. Prefer distinct issue-related behavior and relevant new evidence. "
    "A static path is a possibility. Choose at least one offered path, and choose "
    "additional paths only if they cover different implementation evidence. Return "
    "a JSON object with one field paths, an array of offered path IDs in priority order. "
)


def name_of(config):
    hops, chains, budget = config
    return f"{hops}h-{chains}p-{budget}t"


def words(text):
    return {v.lower() for v in IDENTIFIER.findall(text) if len(v) >= 3}


def key_of(card):
    return card["path"], card["qname"]


def menu_for(packet, arm, depth):
    return packet["menus"][arm][str(depth)]


class SnapshotSources(Mapping):
    """Load Python source only for files needed by the requested static bindings."""

    def __init__(self, db, snapshot):
        self.db = db
        self.snapshot = snapshot
        rows = db.execute("SELECT path FROM snapshot_file_memberships "
                          "WHERE snapshot_id=? AND path LIKE '%.py' ORDER BY path", (snapshot,))
        self.paths = {p for (p,) in rows if not S140.P0._is_test_path(p)}
        self.cache = {}

    def __iter__(self):
        return iter(sorted(self.paths))

    def __len__(self):
        return len(self.paths)

    def __contains__(self, path):
        return path in self.paths

    def __getitem__(self, path):
        if path not in self.paths:
            raise KeyError(path)
        if path not in self.cache:
            self.cache[path] = S163.sources_for(self.db, self.snapshot, [path]).get(path) or ""
        return self.cache[path]


class Calls:
    def __init__(self, index, spans, issue):
        self.index = index
        self.spans = spans
        self.issue_words = words(issue)
        self.neighbors = {}
        self.owner = {}
        self.snippets = {}
        self.unknown = Counter()

    def target(self, path, fn, cls, local, call):
        entity = self.index.call_entity(path, call.func, local)
        if entity is not None and isinstance(entity[1], S162.FUNCTIONS):
            return entity, "direct"
        if not isinstance(call.func, ast.Attribute):
            return None, None
        receiver = S174.S169.dotted(call.func.value)
        if not receiver:
            return None, None
        params = fn.args.posonlyargs + fn.args.args
        implicit = (cls is not None and params and not fn.decorator_list
                    and receiver == params[0].arg and receiver in {"self", "cls"}
                    and receiver not in S174.S147.bindings(fn.body))
        if implicit:
            owner = path, cls
        elif receiver.split(".")[0] not in local:
            owner = self.index.entity(path, receiver)
        else:
            return None, None
        if owner and isinstance(owner[1], ast.ClassDef):
            state, member = self.index.direct(owner, call.func.attr)
            if state == "method":
                return member, "declaring_class" if implicit else "named_class"
        return None, None

    def following(self, key):
        if key in self.neighbors:
            return self.neighbors[key]
        path, _ = key
        fn = self.index.definition(key, self.spans.get(key))
        if fn is None:
            self.unknown["caller_unbound"] += 1
            self.neighbors[key] = []
            return []
        if path not in self.owner:
            direct = {}
            for node in self.index.trees[path].body:
                if isinstance(node, S162.FUNCTIONS):
                    direct[node] = None
                elif isinstance(node, ast.ClassDef) and not node.decorator_list:
                    direct.update((m, node) for m in node.body if isinstance(m, S162.FUNCTIONS))
            self.owner[path] = direct
        edges = {}
        if fn in self.owner[path]:
            local = S174.local_names(fn)
            for call, guards in S165.lexical_calls(fn.body):
                binding, kind = self.target(path, fn, self.owner[path][fn], local, call)
                target = self.index.names.get(binding)
                if target is None:
                    self.unknown["callee_unbound"] += 1
                    continue
                if target == key or call.end_lineno - call.lineno >= 6:
                    continue
                point = self.index.point(path, call)
                support = [(point["line"], point["end"], point["source"])]
                support += [(line, line, self.index.lines[path][line - 1])
                            for line, _, _ in guards]
                edge = {"to": target, "line": call.lineno, "source": support,
                        "guards": guards, "binding": kind}
                match = self.issue_words & words(" ".join(p[2] for p in support))
                rank = (-len(match), kind == "declaring_class", call.lineno, call.col_offset)
                if target not in edges or rank < edges[target][0]:
                    edges[target] = rank, edge
        else:
            self.unknown["caller_scope_unbound"] += 1
        self.neighbors[key] = [item[1] for _, item in sorted(edges.items(), key=lambda x: (x[1][0], x[0]))]
        return self.neighbors[key]

    def snippet(self, key):
        if key not in self.snippets:
            path, _ = key
            fn = self.index.definition(key, self.spans.get(key))
            options = []
            if fn is not None:
                for node in S174.S147.lexical(fn.body, skip_comprehensions=True):
                    if not isinstance(node, ENDPOINT_STMTS) or node.end_lineno - node.lineno >= 8:
                        continue
                    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                        continue
                    point = self.index.point(path, node)
                    if len(point["source"]) > 450:
                        continue
                    score = (-len(self.issue_words & words(point["source"])),
                             not isinstance(node, (ast.Return, ast.Raise, ast.If)),
                             node.lineno)
                    options.append((score, {"path": path, "qname": key[1], "start": point["line"],
                                            "use_end": point["end"], "src": point["source"]}))
            self.snippets[key] = min(options, key=lambda x: x[0])[1] if options else None
        return self.snippets[key]


def search(seeds, window, calls):
    for root_rank, root in enumerate(seeds):
        queue = deque([((root,), (), False)])
        seen = {(root, False)}
        while queue:
            nodes, edges, crossed = queue.popleft()
            if len(edges) == max(DEPTHS):
                continue
            for edge in calls.following(nodes[-1]):
                target = edge["to"]
                outside = crossed or target[0] not in window
                if target in nodes or (target, outside) in seen:
                    continue
                seen.add((target, outside))
                chain, steps = (*nodes, target), (*edges, edge)
                queue.append((chain, steps, outside))
                if target[0] in window:
                    yield root_rank, chain, steps, outside


def explicit_seeds(issue, spans, files):
    explicit = {a or b for a, b in CALL_OR_NAME.findall(issue)}
    ordered = sorted(spans, key=lambda key: (files.index(key[0]), spans[key], key))
    seeds = []
    for mention in sorted(explicit):
        if len(mention.rsplit(".", 1)[-1]) < 4:
            continue
        hits = [key for key in ordered if key[1] == mention or mention.endswith("." + key[1])
                or key[1].endswith("." + mention)]
        if len(hits) == 1:
            seeds.append(hits[0])
    return list(dict.fromkeys(seeds))[:8]


def prepare_packet(db, packet, card_row):
    originals = card_row["cand"]["B"]
    base = {key_of(card) for card in originals}
    assert card_row["files"] == packet["files"] and len(originals) == 20
    window = set(packet["files"])
    definitions = {}
    units = {path: [] for path in window}
    for member in packet["members"].values():
        key = tuple(member["key"])
        definitions.setdefault(key, set()).add(tuple(member["span"]))
        units[key[0]].append({"qualified_name": key[1], "start_line": member["span"][0],
                              "end_line": member["span"][1]})
    for card in originals:
        definitions.setdefault(key_of(card), set()).add((card["start"], card["end"]))
    spans = {key: next(iter(values)) for key, values in definitions.items() if len(values) == 1}
    sources = SnapshotSources(db, packet["snapshot_id"])
    issue = packet["issue"]
    index = S174.SourceIndex(sources, units)
    calls = Calls(index, spans, issue)
    explicit = explicit_seeds(issue, spans, packet["files"])
    seeds = list(dict.fromkeys([*explicit, *map(key_of, originals)]))
    paths = []
    try:
        for rank, nodes, edges, crossed in search(seeds, window, calls):
            body = calls.snippet(nodes[-1])
            signal = " ".join(text for edge in edges for _, _, text in edge["source"])
            signal += " " + nodes[-1][1] + " " + (body["src"] if body else "")
            overlap = sorted(calls.issue_words & words(signal))
            paths.append({"nodes": nodes, "edges": edges, "crossed": crossed, "body": body,
                          "overlap": overlap, "rank": rank})
        source_files = len(sources.cache)
    finally:
        index.close()
    # Each offer stands for a different destination or a different scope of route to it.
    paths.sort(key=lambda p: (p["nodes"][-1] in base, -len(p["overlap"]), len(p["edges"]),
                             p["rank"], p["nodes"]))
    menus, reachable = {}, {}
    local = {"nodes": [key_of(originals[0])], "edges": [], "crossed": False, "body": originals[0],
             "overlap": [], "rank": 0}
    for arm in ARMS:
        menus[arm], reachable[arm] = {}, {}
        for depth in DEPTHS:
            scoped = [p for p in paths if len(p["edges"]) <= depth and (arm == "bridge" or not p["crossed"])]
            reachable[arm][str(depth)] = sorted({p["nodes"][-1] for p in scoped})
            best = {}
            for path in scoped:
                if path["body"] is not None:
                    best.setdefault((path["nodes"][-1], path["crossed"]), path)
            menus[arm][str(depth)] = list(best.values())[:MENU_SIZE] or [local]
    return {"iid": packet["iid"], "snapshot_id": packet["snapshot_id"], "files": packet["files"],
            "issue": issue, "originals": originals, "seeds": seeds, "explicit_seeds": explicit,
            "reachable": reachable, "menus": menus, "source_files": source_files,
            "paths": len(paths), "unknown": dict(calls.unknown),
            "import_recursions": index.import_recursion_errors}


def terminal_evidence(selected, cards):
    visible = {key_of(card): card for card in cards}
    snippets, links = {}, {}
    for route in selected:
        for caller, edge in zip(route["nodes"], route["edges"]):
            first = tuple(caller)
            source = visible.get(first)
            fresh = []
            for low, high, text in edge["source"]:
                if source and source["start"] <= low <= high <= source["use_end"]:
                    start = low - source["start"]
                    if "\n".join(source["src"].splitlines()[start:start + high - low + 1]) == text:
                        continue
                coordinate = first[0], low, high
                snippets[coordinate] = text
                fresh.append((low, high))
            if fresh:
                to = tuple(edge["to"])
                guards = [(line, direction) for line, _, direction in edge["guards"]]
                links[first, to, edge["line"]] = (first, to, edge["line"], guards, edge["binding"])
    return {"calls": list(links.values()),
            "source": [[*coordinate, text] for coordinate, text in snippets.items()]}


def format_terminal(packet, cards, proof):
    shown = S125.present(cards, packet["iid"])
    prompt = S125.build_prompt(packet["issue"], shown)
    if proof["source"]:
        prompt += "\nStatic call evidence. Only the twenty numbered functions are answer choices.\n"
        prompt += T.compact(proof)
    if proof["source"] or cards != packet["originals"]:
        prompt = prompt.replace("and the first lines of its source", "and a source excerpt", 1)
    return prompt, shown


def pack(packet, chosen, budget, meter):
    original = packet["originals"]
    base = {key_of(c) for c in original}
    cards, included = list(original), []
    proof = {"calls": [], "source": []}
    retained = {tuple(p["nodes"][0]) for p in chosen} | {tuple(p["nodes"][-1]) for p in chosen}
    issue_words = words(packet["issue"])
    rank = {key_of(card): n for n, card in enumerate(original)}
    for path in chosen:
        if not path["edges"]:
            continue
        endpoint = tuple(path["nodes"][-1])
        body = path["body"]
        if body is None:
            continue
        available = [i for i, c in enumerate(cards) if key_of(c) in base - retained]
        available.sort(key=lambda i: (len(issue_words & words(cards[i]["qname"])),
                                      len(issue_words & words(cards[i]["src"])), -rank[key_of(cards[i])]))
        victims = [None] if endpoint in base else available
        for victim in victims:
            updated = list(cards)
            if victim is not None:
                updated[victim] = body
            enriched = [*included, path]
            evidence = terminal_evidence(enriched, updated)
            new_cards = [c for c in updated if key_of(c) not in base]
            new_cost = meter.count(T.compact([new_cards, evidence])) if (new_cards or evidence["source"]) else 0
            if new_cost > budget:
                continue
            source_parts = [c["src"] for c in updated] + [source[3] for source in evidence["source"]]
            if meter.count("\n\n".join(source_parts)) > S125.SOURCE_TOKEN_CAP:
                continue
            candidate_prompt, _ = format_terminal(packet, updated, evidence)
            if meter.prompt(candidate_prompt) > S125.INPUT_CAP:
                continue
            cards, proof, included = updated, evidence, enriched
            break
    assert len(cards) == 20 and len({key_of(c) for c in cards}) >= len(base)
    assert all(c["path"] in packet["files"] for c in cards)
    prompt, shown = format_terminal(packet, cards, proof)
    return {"order": list(map(key_of, cards)), "shown": shown, "prompt": prompt,
            "tokens": meter.prompt(prompt), "proof": proof,
            "paths": [p["nodes"] for p in included],
            "crossed": sum(p["crossed"] for p in included)}


def greedy(menu, maximum):
    chosen = []
    evidence = set()
    ends = set()
    while menu and len(chosen) < maximum:
        index, path = max(enumerate(menu), key=lambda t: (
            tuple(t[1]["nodes"][-1]) not in ends, len(set(t[1]["overlap"]) - evidence), -t[0]))
        if tuple(path["nodes"][-1]) in ends:
            break
        chosen.append(path)
        evidence.update(path["overlap"])
        ends.add(tuple(path["nodes"][-1]))
        menu = menu[:index] + menu[index + 1:]
    return chosen


def route_prompt(packet, menu, maximum):
    routes = [{"id": f"P{n}", "nodes": p["nodes"], "call_sites": p["edges"], "endpoint": p["body"]}
              for n, p in enumerate(menu, 1)]
    return ROUTE + f"Use at most {maximum} paths.\n" + T.compact({"issue": packet["issue"], "paths": routes})


def compact_pack(result, chosen):
    return {"order": result["order"], "paths": result["paths"], "crossed": result["crossed"],
            "tokens": result["tokens"], "prompt_sha256": T.digest(result["prompt"].encode()),
            "selected": len(chosen), "local": not chosen[0]["edges"]}


def evaluate_grid(packet, meter):
    trials = {}
    model_prompts = {}
    cache = {}
    for config in GRID:
        depth, maximum, budget = config
        tag = name_of(config)
        trials[tag] = {}
        for arm in ARMS:
            menu = menu_for(packet, arm, depth)
            chosen = greedy(menu, maximum)
            cache_key = budget, T.compact(chosen)
            if cache_key not in cache:
                cache[cache_key] = compact_pack(pack(packet, chosen, budget, meter), chosen)
            trials[tag][arm] = cache[cache_key]
        if config in MODEL_GRID:
            prompts = {arm: route_prompt(packet, menu_for(packet, arm, depth), maximum) for arm in ARMS}
            if prompts["window"] != prompts["bridge"]:
                model_prompts[tag] = {arm: meter.prompt(text) for arm, text in prompts.items()}
    return trials, model_prompts


def prepare(out, meter):
    inputs = S153.indexed(CORE)
    ids = list(inputs)
    assert len(ids) == 299
    source_rows, source_freeze = S162.frozen_stage(S163.OFFLINE, "inputs", ids)
    manifest = {"experiment": EXPERIMENT, "ids": ids, "grid": GRID, "model_grid": MODEL_GRID,
                "menu_size": MENU_SIZE, "source_sha256": source_freeze["rows_sha256"],
                "core_sha256": S153.text_hash(CORE), "script_sha256": S153.text_hash(Path(__file__)),
                "model": S125.MODEL, "issue_executions": 0}
    S153.freeze_file(out / "sample.json", json.loads(T.compact(manifest)))
    rows_file = out / "prepare/rows.jsonl"
    rows_file.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(rows_file, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids, 1):
            path = S163.artifact(out, "prepare", iid)
            if iid in done:
                assert T.digest(path.read_bytes()) == done[iid]["packet_sha256"]
                continue
            assert T.digest(S162.serial_file(S163.OFFLINE, iid).read_bytes()) == source_rows[iid]["packet_sha256"]
            source = S162.load_packet(S163.OFFLINE, iid)
            packet = prepare_packet(db, source, inputs[iid])
            trials, model_prompts = evaluate_grid(packet, meter)
            sha = S163.write_packet(path, packet)
            S140.append(rows_file, {"iid": iid, "snapshot_id": packet["snapshot_id"],
                                   "grid": trials, "model_prompts": model_prompts,
                                   "packet_sha256": sha, "source_files": packet["source_files"],
                                   "paths": packet["paths"], "unknown": packet["unknown"],
                                   "import_recursions": packet["import_recursions"]})
            del source, packet, trials, model_prompts
            gc.collect()
            if n == 1 or n % 20 == 0 or n == len(ids):
                rss = memguard.check(RSS_LIMIT, iid)
                print(f"prepare {n}/{len(ids)} RSS={rss:.0f} MiB cache={len(S140.P0.Pool._cache)} "
                      f"elapsed={time.monotonic() - started:.1f}s", flush=True)
    prepared = S153.indexed(rows_file)
    assert list(prepared) == ids
    S153.freeze_file(out / "prepare/freeze.json", {"rows_sha256": S153.text_hash(rows_file),
                    "tasks": len(ids), "model_requests": 0, "issue_executions": 0})


def checked_packet(out, row):
    return T.frozen_packet(out / "prepare", row["iid"], {row["iid"]: row})


def score(out):
    ids = T.indexed(out / "prepare/rows.jsonl")
    freeze = S162.jload(out / "prepare/freeze.json")
    assert S153.text_hash(out / "prepare/rows.jsonl") == freeze["rows_sha256"]
    gold = S162.R159.frozen_gold(S162.REF159)
    output = out / "score/rows.jsonl"
    output.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(output, list(ids))
    counts = {name_of(config): Counter() for config in GRID}
    reach_counts = {str(depth): Counter() for depth in DEPTHS}
    cohort = Counter()
    for iid, row in ids.items():
        packet = checked_packet(out, row)
        assert packet["snapshot_id"] == gold[iid]["snapshot_id"]
        base = {key_of(c) for c in packet["originals"]}
        targets = {tuple(t) for t in gold[iid]["targets"] if t[0] in packet["files"]}
        uncovered = targets - base
        cohort.update(tasks=1, target_window=len(targets), target_core=len(targets & base),
                      target_outside_core=len(uncovered), all_paths=row["paths"])
        reach = {}
        for depth in map(str, DEPTHS):
            wa, rb = ({tuple(t) for t in packet["reachable"][arm][depth]} for arm in ARMS)
            assert wa <= rb
            reach[depth] = {"window": sorted(uncovered & wa), "bridge": sorted(uncovered & rb)}
            reach_counts[depth].update(window=len(uncovered & wa), bridge=len(uncovered & rb),
                                       bridge_only=len(uncovered & (rb - wa)),
                                       tasks_with_bridge_only=bool(uncovered & (rb - wa)))
        grid = {}
        for tag, arms in row["grid"].items():
            a, b = ({tuple(key) for key in arms[arm]["order"]} for arm in ARMS)
            ha, hb = targets & a, targets & b
            counts[tag].update(window_new=len(uncovered & a), bridge_new=len(uncovered & b),
                               window_lost=len((targets & base) - a), bridge_lost=len((targets & base) - b),
                               gained=len(hb - ha), displaced=len(ha - hb), changes=a != b,
                               bridge_packed=bool(arms["bridge"]["crossed"]),
                               window_local=arms["window"]["local"], bridge_local=arms["bridge"]["local"],
                               window_tokens=arms["window"]["tokens"], bridge_tokens=arms["bridge"]["tokens"],
                               model_affected=tag in row["model_prompts"])
            grid[tag] = {"gained": sorted(hb - ha), "displaced": sorted(ha - hb),
                         "window_new": sorted(uncovered & a), "bridge_new": sorted(uncovered & b),
                         "window_lost": sorted((targets & base) - a), "bridge_lost": sorted((targets & base) - b)}
        summary = {"iid": iid, "reach": reach, "grid": grid}
        if iid in done:
            assert json.loads(T.compact(summary)) == done[iid]
        else:
            S140.append(output, summary)
    summary = {"cohort": dict(cohort), "reach": reach_counts, "grid": counts,
               "model_requests": 0, "issue_executions": 0, "rows_sha256": S153.text_hash(output),
               "gold_sha256": S153.text_hash(S162.REF159 / "gold/rows.jsonl")}
    S153.freeze_file(output.with_name("summary.json"), summary)
    print(json.dumps({"cohort": cohort, "reach": reach_counts, "grid": counts}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score", "all"))
    parser.add_argument("--outdir", required=True, type=Path)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(RSS_LIMIT)
    if args.stage in {"prepare", "all"}:
        meter = S171.Meter(args.outdir / "tokenizer.json.tmp", S125.SYSTEM)
        prepare(args.outdir, meter)
    if args.stage in {"score", "all"}:
        score(args.outdir)


if __name__ == "__main__":
    main()
