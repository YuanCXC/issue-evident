"""Freeze and score a static receiver-resolution comparison, without model calls."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import re
import sqlite3
import time
import warnings
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S169 = load("s169", "scripts/2026-12-03-s3-implicit-dispatch.py")
S112 = load("s112", "scripts/2026-11-23-dir-import-downstream.py")
GRAPH = load("graph174", "experiments/009-mechanism-library/code/structgraph.py")
S162, S163, S140, S153, S155 = S169.S162, S169.S163, S169.S140, S169.S153, S169.S155
S147 = S169.S147
import memguard  # noqa: E402


EXP = "174-s3-on-demand-receiver"
DEMO = "django__django-14580"
S1 = S112.OUT_DEFAULT / "rows.jsonl"
STATS = S112.OUT_DEFAULT / "stats-cache.sqlite3"
HISTORY = S162.REF125 / "rows.jsonl"
CAP = 40
SOURCE_CAP = 2000
ARMS = ("A", "B")
ENCODER = S140.m.ENCODING
SYMBOL = re.compile(r"[A-Za-z_]\w*")
FUNCTIONS = S162.FUNCTIONS


def keyset(rows):
    return {tuple(row) for row in rows}


def source_tokens(sources):
    return len(ENCODER.encode_ordinary("\n\n".join(sources)))


class SourceIndex(S169.Index):
    """Parse a file only when a definition or an import in it is requested."""

    def __init__(self, sources, units):
        self.sources = sources
        self.units = units
        self.lines = {}
        self.trees = {}
        self.module_bindings = {}
        self.definitions = defaultdict(list)
        self.spans = defaultdict(list)
        self.names = {}
        self.import_recursion_errors = 0
        self.demo = False
        self.calls = SimpleNamespace(modules=defaultdict(list), package={})
        for path in sources:
            module_path = path.split("/", 1)[1] if path.startswith(("src/", "lib/", "python/")) else path
            module = module_path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            self.calls.modules[module].append(path)
            self.calls.package[path] = module if path.endswith("/__init__.py") else module.rpartition(".")[0]

    def read_file(self, path):
        if path not in self.sources or path in self.trees:
            return
        content = self.sources[path]
        lines = content.splitlines()
        tree = S169.parse(content)
        self.lines[path] = lines
        self.trees[path] = tree
        if tree is None:
            return
        self.module_bindings[path] = S147.bindings(tree.body)
        units_by_span = defaultdict(set)
        for unit in self.units.get(path, ()):
            qname = unit.get("qualified_name") or unit.get("symbol")
            if qname:
                units_by_span[unit.get("start_line"), unit.get("end_line")].add(qname)

        def visit(node, names):
            if isinstance(node, (ast.ClassDef, *FUNCTIONS)):
                names = (*names, node.name)
                if isinstance(node, FUNCTIONS):
                    span = node.lineno, node.end_lineno
                    aliases = {name for name in units_by_span[span] if name.rsplit(".", 1)[-1] == node.name}
                    canonical = next(iter(aliases)) if len(aliases) == 1 else ".".join(names)
                    key = path, canonical
                    for name in aliases | {canonical, ".".join(names)}:
                        self.definitions[path, name].append(node)
                    self.spans[path, span].append(node)
                    self.names[path, node] = key
            for child in ast.iter_child_nodes(node):
                visit(child, names)

        visit(tree, ())

    def definition(self, key, span=None):
        self.read_file(key[0])
        nodes = self.definitions.get(key, ())
        if span is not None:
            nodes = [node for node in nodes if (node.lineno, node.end_lineno) == span]
            if not nodes:
                nodes = [node for node in self.spans.get((key[0], span), ())
                         if node.name == key[1].rsplit(".", 1)[-1]]
        return nodes[0] if len(nodes) == 1 else None

    def entity(self, path, name, seen=()):
        self.read_file(path)
        if seen:
            return super().entity(path, name, seen)
        try:
            return super().entity(path, name, seen)
        except RecursionError:
            # Re-exports can repeat while adding suffix components, so the
            # existing exact-name cycle check cannot always end the search.
            self.import_recursion_errors += 1
            return None

    def call_entity(self, path, expression, locals_):
        name = S169.dotted(expression)
        if not name or name.split(".")[0] in locals_:
            return None
        return self.entity(path, name)

    def point(self, path, node):
        return {"path": path, "line": node.lineno, "end": node.end_lineno,
                "source": "\n".join(self.lines[path][node.lineno - 1:node.end_lineno])}

    def expression(self, path, node):
        return {"path": path, "line": node.lineno, "end": node.end_lineno, "column": node.col_offset,
                "source": ast.get_source_segment(self.sources[path], node)}

    def definition_point(self, path, fn):
        return {"path": path, "line": fn.lineno, "end": fn.lineno,
                "source": self.lines[path][fn.lineno - 1]}


def local_names(fn):
    return set(S147.bindings(fn.body)) | {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)}


def factory_returns(block, guards=()):
    """Retain fallthrough conditions for plain if/return/raise suites."""
    original_guards = guards
    result = []
    for stmt in block:
        if isinstance(stmt, ast.Return):
            return [*result, (stmt, guards)], False, True
        if isinstance(stmt, ast.Raise):
            return result, False, True
        if isinstance(stmt, ast.If):
            yes, yes_live, yes_exits = factory_returns(stmt.body, (*guards, (stmt.test, True)) if guards is not None else None)
            no, no_live, no_exits = factory_returns(stmt.orelse, (*guards, (stmt.test, False)) if guards is not None else None)
            result.extend(yes + no)
            if not yes_live and not no_live:
                return result, False, True
            if guards is not None and yes_live != no_live and not (yes_exits if yes_live else no_exits):
                guards = (*guards, (stmt.test, yes_live))
            elif yes_exits or no_exits:
                guards = None
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar,
                               ast.With, ast.AsyncWith, ast.Match)):
            exits = [node for node in S147.lexical([stmt]) if isinstance(node, (ast.Return, ast.Raise))]
            result.extend((node, None) for node in exits if isinstance(node, ast.Return))
            if exits:
                guards = None
    return result, True, bool(result) or guards is None or guards != original_guards


def exact_constructor(index, entity):
    if entity is None or not isinstance(entity[1], ast.ClassDef):
        return False
    path, cls = entity
    if any(name in S147.bindings(cls.body) for name in ("__new__", "__getattribute__", "__getattr__")):
        return False
    mro = index.mro(entity)
    if mro is None:
        # A direct method is recorded as conditional when bases are unresolved.
        return True
    return all(not {"__new__", "__getattribute__"} & S147.bindings(node.body).keys() for _, node in mro)


def current_edges(graph, key, allowed):
    edges = {}
    for name in graph.callees_of(*key):
        target = graph._resolve_callee(key[0], name)
        if target and target != key and target[0] in allowed:
            edges[target] = name
    return edges


def implementation_excerpt(index, key, fn, issue_names):
    path = key[0]
    lines = index.lines[path]
    full = "\n".join(lines[fn.lineno - 1:fn.end_lineno])
    nodes = [node for node in S147.lexical(fn.body, skip_comprehensions=True)
             if isinstance(node, ast.stmt) and not isinstance(node, (ast.ClassDef, *FUNCTIONS, ast.Pass))
             and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                      and isinstance(node.value.value, str))]
    if not nodes:
        return None
    if source_tokens([full]) <= 220:
        return index.point(path, fn)
    fragments = []
    for node in nodes:
        point = index.point(path, node)
        if source_tokens([point["source"]]) <= 160:
            specificity = len(issue_names & set(SYMBOL.findall(point["source"])))
            terminal = isinstance(node, (ast.Return, ast.Raise, ast.Assign, ast.AnnAssign, ast.AugAssign))
            fragments.append(((-specificity, not terminal, node.lineno), point))
    return min(fragments, default=(None, None), key=lambda r: r[0])[1]


def pack(index, entries, issue):
    names = {word for word in SYMBOL.findall(issue) if len(word) >= 4}
    a = []
    pieces = {}
    for key, fn, proof in entries:
        body = implementation_excerpt(index, key, fn, names)
        if body is None:
            continue
        route = proof.get("source_points", [])
        points = [*route, index.definition_point(key[0], fn), body]
        combined = {**pieces, **{(p["path"], p["line"], p["end"], p["source"]): p for p in points}}
        if source_tokens([p["source"] for p in combined.values()]) <= SOURCE_CAP:
            pieces = combined
            a.append({"key": key, "implementation": body, "proof": proof})
    return a, source_tokens([p["source"] for p in pieces.values()])


def inspect(index, graph, anchors, spans, issue, augment):
    inspected, edges, entries, unknown = {}, {}, [], Counter()
    previous_import_recursions = index.import_recursion_errors
    seen = set()
    pending, priority = deque(), deque()
    original = set(anchors)

    def take(key, category, fn=None):
        if key in original:
            return fn or index.definition(key, spans.get(key))
        if key not in inspected:
            if len(inspected) >= CAP:
                unknown["definition_cap"] += 1
                return None
            node = fn or index.definition(key)
            inspected[key] = {"key": key, "category": category, "bound": node is not None}
            return node
        return fn or index.definition(key)

    def order_methods(caller, node, call):
        path = caller[0]
        receiver = call.func.value
        entity = index.call_entity(path, receiver.func, local_names(node))
        if entity is None:
            unknown["receiver_symbol_unknown"] += 1
            return
        origin = index.expression(path, call)
        proof = {"from": caller, "call": origin, "method": call.func.attr}
        variants = []
        if isinstance(entity[1], ast.ClassDef):
            variants.append((entity, [], {**proof, "kind": "constructor"}))
        else:
            factory_path, factory = entity
            factory_key = index.names[entity]
            if not take(factory_key, "factory", factory):
                return
            if isinstance(factory, ast.AsyncFunctionDef) or any(isinstance(n, (ast.Yield, ast.YieldFrom))
                                                                for n in S147.lexical(factory.body)):
                unknown["async_or_generator_factory"] += 1
                return
            pending.append((factory_key, {"kind": "factory_definition", "from": caller,
                                          "source_points": [origin]}))
            returns, fallthrough, _ = factory_returns(factory.body)
            unknown["factory_fallthrough"] += int(fallthrough)
            unresolved_returns = []
            for returned, guards in returns:
                value = returned.value
                candidate = index.call_entity(factory_path, value.func, local_names(factory)) if isinstance(value, ast.Call) else None
                if guards is None or candidate is None or not isinstance(candidate[1], ast.ClassDef):
                    unknown["factory_return_unknown"] += 1
                    unresolved_returns.append(index.point(factory_path, returned))
                    continue
                condition = [{**index.expression(factory_path, guard), "truth": truth} for guard, truth in guards]
                returned_point = index.point(factory_path, returned)
                variants.append((candidate, [*condition, returned_point], {**proof, "kind": "factory_method",
                                 "factory": factory_key, "conditions": condition, "return": returned_point,
                                 "unknown_returns": unresolved_returns, "may_fall_through": fallthrough}))

        for candidate, chain, evidence in variants:
            if not exact_constructor(index, candidate):
                unknown["constructor_unknown"] += 1
                continue
            state, member, owners = index.lookup(candidate, call.func.attr)
            if state != "method" or not member:
                unknown["method_lookup_unknown"] += 1
                continue
            target = index.names.get(member)
            if target is None or target == caller:
                continue
            class_path, cls = candidate
            class_source = {"path": class_path, "line": cls.lineno, "end": cls.lineno,
                            "source": index.lines[class_path][cls.lineno - 1]}
            binding = {**evidence, "target": target, "receiver_class": class_source,
                       "lookup_classes": [[p, n.name, n.lineno] for p, n in owners],
                       "unresolved_bases": index.mro(candidate) is None,
                       "implementation": index.definition_point(*member),
                       "source_points": [origin, *chain, class_source],
                       "existing_edge": target in edges[caller]}
            proofs.append(binding)
            if not binding["existing_edge"] and target not in seen:
                priority.append((target, binding))

    proofs = []
    agenda = deque((key, {"kind": "anchor"}) for key in anchors)
    while agenda or priority or pending:
        key, proof = (agenda or priority or pending).popleft()
        if key in seen:
            continue
        if key not in original and key not in inspected and len(inspected) >= CAP:
            unknown["queued_at_cap"] += 1
            continue
        seen.add(key)
        fn = take(key, proof["kind"])
        edges[key] = current_edges(graph, key, index.sources)
        if key not in original and fn is not None:
            entries.append((key, fn, proof))
        if augment and fn is not None:
            for call in S147.lexical(fn.body, skip_comprehensions=True):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Call):
                    order_methods(key, fn, call)
        pending.extend((target, {"kind": "graph", "from": key, "symbol": symbol})
                       for target, symbol in edges[key].items() if target not in seen)
    shown, tokens = pack(index, entries, issue)
    if index.import_recursion_errors > previous_import_recursions:
        unknown["import_recursion"] = index.import_recursion_errors - previous_import_recursions
    return {"checked": list(inspected.values()), "read": [key for key, _, _ in entries], "shown": shown,
            "links": [{"from": key, "to": list(targets)} for key, targets in edges.items()],
            "receiver_proofs": proofs, "source_tokens": tokens, "unknown": dict(unknown)}


def one(db, cache, world, packet, issue, old_order, extras, anchors, cards, demo):
    stats = S112.coverage.file_statistics(db, cache, world.snapshot_id)
    four = S112.coverage.four_routes(*stats, S140.P0.tokenize_text(issue))
    pool = S112.coverage.analysis.rrf(four + [S112.coverage.analysis.clean(extras)])[:300]
    assert pool[:len(old_order["s1_10"])] == old_order["s1_10"]
    assert set(old_order["extra"]) <= set(pool)
    assert world.snapshot_id == packet["snapshot_id"]
    del stats, four
    sources = {path: world.content[path] for path in pool if path in world.content}
    spans = {}
    for card in cards:
        spans.setdefault((card["path"], card["qname"]), (card["start"], card["end"]))
    graph = GRAPH.StructGraph(world)
    index = SourceIndex(sources, world.units_by_path)
    try:
        valid = [k for k in dict.fromkeys(anchors) if index.definition(k, spans.get(k)) is not None]
        arms = {arm: inspect(index, graph, valid, spans, issue, arm == "B") for arm in ARMS}
        fixture = None
        if demo:
            writer = "django/db/migrations/writer.py", "MigrationWriter.serialize"
            fixture = [proof for proof in inspect(index, graph, [writer], {}, issue, True)["receiver_proofs"]
                       if tuple(proof["from"]) == writer]
        return {"snapshot_id": world.snapshot_id, "s1": pool, "window": packet["files"],
                "anchors": anchors, "anchors_read": valid, "arms": arms, "graph_counts": graph._cnt,
                "development_factory_fixture": fixture}
    finally:
        index.close()
        GRAPH._load_snapshot_payload.cache_clear()
        GRAPH._load_class_units.cache_clear()


def prepare(out, demo):
    out.mkdir(parents=True, exist_ok=True)
    full_ids = S162.jload(S163.OFFLINE / "sample.json")["ids"]
    ids = [DEMO] if demo else full_ids
    history = S153.indexed(HISTORY)
    cards_path = S162.REF125.parent / "20261126-candidates/candidates.jsonl"
    cards = S153.indexed(cards_path)
    ordering = S153.indexed(S1)
    singles = {r["iid"]: r["files"] for r in S153.jsonl(S112.SINGLES) if r.get("status") == "ok"}
    inputs, frozen = S162.frozen_stage(S163.OFFLINE, "inputs", full_ids)
    S153.freeze_file(out / "sample.json", {"experiment": EXP, "ids": ids, "development": DEMO,
                     "inputs_sha256": frozen["rows_sha256"], "runner_sha256": S153.text_hash(Path(__file__)),
                     "125_sha256": S153.text_hash(HISTORY), "cards_sha256": S153.text_hash(cards_path),
                     "s1_112_sha256": S153.text_hash(S1), "s1_045_sha256": S153.text_hash(S112.SINGLES),
                     "definition_cap": CAP, "source_token_cap": SOURCE_CAP})
    path = out / "evidence/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db, \
            closing(sqlite3.connect(STATS.resolve().as_uri() + "?mode=ro", uri=True)) as cache:
        for n, iid in enumerate(ids, 1):
            if iid in done:
                continue
            assert S155.digest(S162.serial_file(S163.OFFLINE, iid)) == inputs[iid]["packet_sha256"]
            packet = S162.load_packet(S163.OFFLINE, iid)
            anchors = [tuple(key) for key in history[iid]["arms"]["B"]["final"][:10]]
            w = S140.P1.P1World(iid, query_mode="single")
            try:
                record = one(db, cache, w, packet, packet["issue"], ordering[iid], singles[iid],
                             anchors, cards[iid]["cand"]["B"], demo)
                S140.append(path, {"iid": iid, **record})
            finally:
                w.close()
                del w
                gc.collect()
            S153.progress("receivers", n, len(ids), iid, started)
    rows = S153.indexed(path)
    assert set(rows) == set(ids)
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(rows), "rows_sha256": S153.text_hash(path),
                     "sample_sha256": S153.text_hash(out / "sample.json"), "model_requests": 0,
                     "issue_executions": 0})


def score(out):
    sample = S162.jload(out / "sample.json")
    ids = sample["ids"]
    evidence, freeze = S162.frozen_stage(out, "evidence", ids)
    assert freeze["sample_sha256"] == S153.text_hash(out / "sample.json")
    assert sample["125_sha256"] == S153.text_hash(HISTORY)
    history = S153.indexed(HISTORY)
    gold = S162.R159.frozen_gold(S162.REF159)
    gold_file = S162.REF159 / "gold/rows.jsonl"
    path = out / "score/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)
    for iid in ids:
        if iid in done:
            continue
        row = evidence[iid]
        assert row["snapshot_id"] == gold[iid]["snapshot_id"]
        base = history[iid]["arms"]["B"]
        targets = keyset(gold[iid]["targets"]) - keyset(row["anchors"])
        in_window = {key for key in targets if key[0] in row["window"]}
        in_table = keyset(base["cand"])
        reach = {a: keyset(row["arms"][a]["read"]) for a in ARMS}
        shown = {a: {tuple(r["key"]) for r in row["arms"][a]["shown"]} for a in ARMS}
        methods = {tuple(proof["target"]) for proof in row["arms"]["B"]["receiver_proofs"]
                   if not proof["existing_edge"]}
        for arm in ARMS:
            assert shown[arm] <= reach[arm] and len(row["arms"][arm]["checked"]) <= CAP
            assert row["arms"][arm]["source_tokens"] <= SOURCE_CAP
        views = {"graph_reached": reach["A"], "B_reached": reach["B"],
                 "B_only_reached": reach["B"] - reach["A"], "A_only_reached": reach["A"] - reach["B"],
                 "B_only_new_method": methods & (reach["B"] - reach["A"]),
                 "A_shown": shown["A"], "B_shown": shown["B"],
                 "B_gained": shown["B"] - shown["A"], "B_lost": shown["A"] - shown["B"]}
        record = {"iid": iid, "development": iid == DEMO, "missed": sorted(targets),
                  "pool_missed": sorted(t for t in targets if t[0] in row["s1"]),
                  "categories": {name: {v: sorted(keys & candidates) for v, candidates in views.items()}
                                 for name, keys in {"window_in_table": in_window & in_table,
                                                    "window_out_of_table": in_window - in_table,
                                                    "outside_window": targets - in_window}.items()},
                  "arms": {a: {"checked": len(row["arms"][a]["checked"]), "shown": len(shown[a]),
                               "source_tokens": row["arms"][a]["source_tokens"]} for a in ARMS}}
        S140.append(path, record)
    totals = {}
    scored = S153.indexed(path)
    for label, include_demo in (("development", True), ("formal", False)):
        batch = [r for r in scored.values() if r["development"] == include_demo]
        counts = defaultdict(Counter)
        for row in batch:
            for cat, views in row["categories"].items():
                counts[cat].update({name: len(values) for name, values in views.items()})
        totals[label] = {"tasks": len(batch), "counts": counts,
                         "missed": sum(len(r["missed"]) for r in batch),
                         "missed_in_pool": sum(len(r["pool_missed"]) for r in batch),
                         "arms": {a: dict(Counter({k: sum(r["arms"][a][k] for r in batch)
                                                   for k in ("checked", "shown", "source_tokens")})) for a in ARMS}}
    S153.freeze_file(path.with_name("freeze.json"), {**totals, "rows_sha256": S153.text_hash(path),
                     "evidence_sha256": freeze["rows_sha256"], "gold_sha256": S153.text_hash(gold_file)})
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score"))
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    if args.stage == "prepare":
        prepare(args.outdir, args.demo)
    else:
        score(args.outdir)


if __name__ == "__main__":
    main()
