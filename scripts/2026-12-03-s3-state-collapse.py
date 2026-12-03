"""Freeze static state-collapse evidence and score blind source reviews."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import keyword
import random
import re
import sqlite3
import time
import warnings
from collections import Counter
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s163", ROOT / "scripts/2026-12-02-s3-source-lookup-keys.py")
S163 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S163)
S162, S140, S146, S153, S155 = S163.S162, S163.S140, S163.S146, S163.S153, S163.S155
EXPERIMENT = "164-s3-state-collapse"
SEED = 16420261203
SAMPLE_N = 24
# State tags remain distinct for identity checks even when their truthiness is equal.
STATES = {
    "None": None, "[]": [], "{}": {}, "()": (), "False": False, "0": 0, "''": "",
    "True": True, "1": 1, "'x'": "x",
}
PAIR_PATTERNS = {
    ("None", "[]"): re.compile(r"\[\s*\]|\b(?:empty (?:list|sequence|container)|no members)\b", re.I),
    ("None", "{}"): re.compile(r"\{\s*\}|\b(?:empty (?:dict(?:ionary)?|mapping|container))\b", re.I),
    ("None", "()"): re.compile(r"\bempty (?:tuple|sequence|container)\b|(?<![\w)])=\s*\(\s*\)", re.I),
    ("None", "''"): re.compile(r"\bempty string\b|=+\s*(?:\"\"|'')", re.I),
    ("False", "None"): re.compile(r"\b(?:falsey|falsy|booleans?|bool|non[- ]bool(?:ean)?)\b|\bFalse\b"),
    ("False", "0"): re.compile(r"\b(?:falsey|falsy|booleans?|bool|non[- ]bool(?:ean)?)\b|\bFalse\b"),
    ("False", "''"): re.compile(r"\b(?:falsey|falsy|booleans?|bool|non[- ]bool(?:ean)?)\b|\bFalse\b"),
    ("True", "1"): re.compile(r"\b(?:truthy|booleans?|bool|non[- ]bool(?:ean)?)\b|\bTrue\b"),
    ("True", "'x'"): re.compile(r"\b(?:truthy|booleans?|bool|non[- ]bool(?:ean)?)\b|\bTrue\b"),
}
GENERIC = {"self", "cls", "args", "kwargs", "value", "val", "item", "result", "key", "data", "obj",
           "name", "x", "y", "a", "b", "f", "i", "s", "n", "t", "p", "test", "index", "type", "default"}
NONEMPTY = re.compile(r"\b(?:None|null|unset|omitted|unspecified)\b", re.I)
CASUAL_ANCHORS = GENERIC | set(keyword.kwlist)
FOLDS = (ast.BoolOp, ast.IfExp, ast.UnaryOp, ast.Compare)
SINKS = (ast.Return, ast.Assign, ast.AnnAssign, ast.Expr)
UNKNOWN = object()


def ref(node):
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return (node.value.id, node.attr)
    return None


def children(node):
    pending = [node]
    while pending:
        part = pending.pop()
        if isinstance(part, S162.STOP):
            continue
        yield part
        pending.extend(reversed(list(ast.iter_child_nodes(part))))


def source_ref(node, aliases):
    key = ref(node)
    return aliases[key][0] if key in aliases else key


def state_literal(node):
    if isinstance(node, ast.Constant):
        value = node.value
        if value is None or type(value) in (bool, int, str):
            return ("literal", type(value).__name__, value)
    if isinstance(node, (ast.List, ast.Tuple)) and not node.elts:
        return ("literal", "list" if isinstance(node, ast.List) else "tuple", ())
    if isinstance(node, ast.Dict) and not node.keys:
        return ("literal", "dict", ())
    return UNKNOWN


def abstract_state(code):
    value = STATES[code]
    return ("literal", type(value).__name__, value if type(value) in (bool, int, str, type(None)) else ())


def truth(value):
    if value is UNKNOWN or value[0] != "literal":
        return UNKNOWN
    return bool(value[2])


def literal_compare(left, right, op):
    if any(v is UNKNOWN or v[0] != "literal" for v in (left, right)):
        return UNKNOWN
    if isinstance(op, (ast.Is, ast.IsNot)):
        if not ({left[1], right[1]} & {"NoneType", "bool"}):
            return UNKNOWN
        value = left == right
    elif isinstance(op, (ast.Eq, ast.NotEq)):
        value = left == right or ({left[1], right[1]} <= {"bool", "int"} and left[2] == right[2])
    else:
        return UNKNOWN
    return ("literal", "bool", not value if isinstance(op, (ast.IsNot, ast.NotEq)) else value)


def abstract(node, root, state, aliases):
    if node is None:
        return ("literal", "NoneType", None)
    if source_ref(node, aliases) == root:
        return state
    if (literal := state_literal(node)) is not UNKNOWN:
        return literal
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value = truth(abstract(node.operand, root, state, aliases))
        return ("literal", "bool", not value) if value is not UNKNOWN else UNKNOWN
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        return literal_compare(abstract(node.left, root, state, aliases),
                               abstract(node.comparators[0], root, state, aliases), node.ops[0])
    if isinstance(node, ast.BoolOp):
        for item in node.values[:-1]:
            value = abstract(item, root, state, aliases)
            known = truth(value)
            if known is UNKNOWN:
                return UNKNOWN
            if known == isinstance(node.op, ast.Or):
                return value
        return abstract(node.values[-1], root, state, aliases)
    if isinstance(node, ast.IfExp):
        known = truth(abstract(node.test, root, state, aliases))
        return abstract(node.body if known else node.orelse, root, state, aliases) if known is not UNKNOWN else UNKNOWN
    # At the comparison site the other values are held fixed. A sink which
    # reads the tracked value through unsupported syntax remains unknown.
    if any(source_ref(part, aliases) == root for part in children(node)):
        return UNKNOWN
    return ("syntax", ast.dump(node, include_attributes=False))


def action(stmt, root, state, aliases):
    if isinstance(stmt, ast.Return):
        value = abstract(stmt.value, root, state, aliases)
        return ("return", value) if value is not UNKNOWN else UNKNOWN
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        if stmt.value is None or not all(ref(t) for t in targets):
            return UNKNOWN
        value = abstract(stmt.value, root, state, aliases)
        return ("write", tuple(ref(t) for t in targets), value) if value is not UNKNOWN else UNKNOWN
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        node = stmt.value
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            return UNKNOWN
        values = [abstract(n, root, state, aliases) for n in [node.func, *node.args, *(k.value for k in node.keywords)]]
        if UNKNOWN not in values:
            return ("call", tuple(values), tuple(k.arg for k in node.keywords))
    return UNKNOWN


def issue_pairs(issue):
    # A claimed distinction is established only in the human review.
    states = {pair: [m.group() for m in pattern.finditer(issue)][:4] for pair, pattern in PAIR_PATTERNS.items()}
    if NONEMPTY.search(issue):
        if re.search(r"\b(?:empty|no value)\b", issue, re.I):
            states[("None", "[]")] = states[("None", "[]")] or ["None and empty"]
    return {pair: matches for pair, matches in states.items() if matches}


def roots_in(expr, aliases, issue_names, function_named):
    result = {}
    for part in children(expr):
        key = source_ref(part, aliases)
        if not key:
            continue
        root_name = key[-1]
        if root_name not in CASUAL_ANCHORS and (root_name in issue_names or function_named):
            result.setdefault(key, None)
        elif function_named and len(key) == 2:
            result.setdefault(key, None)
    return result


def proof(test, stmt, root, pair, aliases, branch=None):
    left, right = map(abstract_state, pair)
    if branch is not None:
        a = truth(abstract(test, root, left, aliases))
        b = truth(abstract(test, root, right, aliases))
        if a is not branch or b is not branch:
            return None
    first = action(stmt, root, left, aliases)
    other = action(stmt, root, right, aliases)
    if first is UNKNOWN or first != other:
        return None
    if branch is None and not any(source_ref(n, aliases) == root for n in children(test)):
        return None
    return first[0]


def binding_assignment(stmt, counts, aliases):
    if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
        return None
    target = ref(stmt.targets[0])
    rhs = source_ref(stmt.value, aliases)
    if rhs and counts[target[0]] == 1 and (len(rhs) > 1 or counts[rhs[0]] == 0):
        previous = aliases.get(ref(stmt.value), (rhs, []))[1]
        return target, (rhs, [*previous, stmt.lineno])
    return None


def block_children(stmt):
    if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match)):
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, (ast.ExceptHandler, ast.match_case)):
                yield child.body
        for field in ("body", "orelse", "finalbody"):
            if block := getattr(stmt, field, None):
                yield block


def find_actions(fn, issue_names, lookup_names, pair_terms, source_lines, key):
    counts = Counter(n.id for stmt in fn.body for n in children(stmt)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)))
    scope_names = key[1].split(".")[:-1]
    function_named = (fn.name not in CASUAL_ANCHORS and fn.name in issue_names
                      or any(name.casefold() in lookup_names for name in scope_names if name not in CASUAL_ANCHORS))
    result = {}

    def add(test, sink, key_root, pair, aliases, branch, control=None):
        target = proof(test, sink, key_root, pair, aliases, branch)
        if target is None:
            return
        lo = control.lineno if control is not None else test.lineno
        end = sink.end_lineno
        if end - lo > 12:
            return
        alias_refs = sorted({n for source, lines in aliases.values() if source == key_root for n in lines})
        context_end = min(len(source_lines), end + 1)
        locations = set(range(lo, end + 1)) | set(alias_refs)
        witness = {"function": key, "state_input": ".".join(key_root), "states": list(pair),
                   "condition_line": lo, "sink": [sink.lineno, end], "action": target,
                   "branch": branch, "aliases": alias_refs, "issue_state_terms": pair_terms[pair],
                   "source": [[line, source_lines[line-1]] for line in sorted(locations)],
                   "function_header": [fn.lineno, source_lines[fn.lineno-1]],
                   "context": [[line, source_lines[line-1]] for line in range(max(fn.lineno, lo-3), context_end+1)]}
        result.setdefault((key_root, pair), witness)

    def visit(block):
        aliases = {}
        for index, stmt in enumerate(block):
            if isinstance(stmt, S162.STOP):
                continue
            if isinstance(stmt, ast.If):
                # Use only a directly consequent action. No implicit fallthrough
                # from a branch which has intermediary operations.
                fallthrough = block[index+1:index+2] if not stmt.orelse else stmt.orelse
                ends = [(True, stmt.body[0])]
                if fallthrough:
                    ends.append((False, fallthrough[0]))
                for which, sink in ends:
                    if not isinstance(sink, SINKS):
                        continue
                    for k in roots_in(stmt.test, aliases, issue_names, function_named):
                        for pair in pair_terms:
                            add(stmt.test, sink, k, pair, aliases, which, stmt)
            if isinstance(stmt, SINKS):
                expr = getattr(stmt, "value", None)
                if isinstance(stmt, ast.Expr) and isinstance(expr, ast.Call):
                    folds = [arg for arg in [*expr.args, *(k.value for k in expr.keywords)] if isinstance(arg, FOLDS)]
                else:
                    folds = [expr] if isinstance(expr, FOLDS) else []
                for fold in folds:
                    for k in roots_in(fold, aliases, issue_names, function_named):
                        for pair in pair_terms:
                            add(fold, stmt, k, pair, aliases, None)
            for nested in block_children(stmt):
                visit(nested)
            binding = binding_assignment(stmt, counts, aliases)
            if binding is not None:
                aliases[binding[0]] = binding[1]
            elif not isinstance(stmt, ast.Pass):
                aliases.clear()

    visit(fn.body)
    return list(result.values())


def scan_packet(packet, sources):
    issue = packet["issue"]
    names = S162.identifiers(issue)
    lookup_names = {name.strip("_").casefold() for name in names} - CASUAL_ANCHORS
    pair_terms = issue_pairs(issue)
    if not pair_terms:
        return [], "no_state_terms"
    files = {}
    for m in packet["members"].values():
        path, _ = m["key"]
        files.setdefault(path, {})[tuple(m["span"])] = m["key"]
    found = []
    for path, members in files.items():
        source = sources.get(path)
        if not source:
            continue
        lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, S162.FUNCTIONS) and (key := members.get((node.lineno, node.end_lineno))):
                found.extend(find_actions(node, names, lookup_names, pair_terms, lines, key))
    found.sort(key=lambda r: (r["state_input"].rsplit(".", 1)[-1] not in names,
                              packet["files"].index(r["function"][0]), r["condition_line"], r["states"]))
    for i, item in enumerate(found, 1):
        item["id"] = i
    return found, "candidates" if found else "no_static_match"


def prepare(out):
    prior_dir = S163.OFFLINE
    ids = S162.jload(prior_dir / "sample.json")["ids"]
    prior, prior_freeze = S162.frozen_stage(prior_dir, "inputs", ids)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "blind/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    S153.freeze_file(out / "sample.json", {"experiment": EXPERIMENT, "ids": ids,
                     "runner_sha256": S153.text_hash(Path(__file__)),
                     "window_rows_sha256": prior_freeze["rows_sha256"], "seed": SEED})
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids, 1):
            if iid in done:
                continue
            assert S155.digest(S162.serial_file(prior_dir, iid)) == prior[iid]["packet_sha256"]
            packet = S162.load_packet(prior_dir, iid)
            sources = S163.sources_for(db, packet["snapshot_id"], packet["files"]) if issue_pairs(packet["issue"]) else {}
            candidates, state = scan_packet(packet, sources)
            S140.append(path, {"iid": iid, "issue": packet["issue"], "files": packet["files"],
                              "snapshot_id": packet["snapshot_id"], "window_order_sha256": packet["window_order_sha256"],
                              "state": state, "candidates": candidates})
            S153.progress("source", n, len(ids), iid, started)
    rows = S153.indexed(path)
    assert set(rows) == set(ids) and len(ids) == 299
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path),
                     "class_counts": dict(Counter(r["state"] for r in rows.values())),
                     "candidates": sum(len(r["candidates"]) for r in rows.values())})
    sample = random.Random(SEED).sample(ids, SAMPLE_N)
    S153.freeze_file(out / "blind/sample24.json", {"seed": SEED, "ids": sample,
                     "candidate_rows_sha256": S153.text_hash(path)})
    print(json.dumps(S162.jload(path.with_name("freeze.json")), indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare",))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    S162.memguard.watch()
    prepare(args.outdir)


if __name__ == "__main__":
    main()
