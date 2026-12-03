"""Freeze exact call sites and shared processing before checking issue impact."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sqlite3
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S163 = load("s163", "2026-12-02-s3-source-lookup-keys.py")
S157 = load("s157", "2026-12-01-s3-source-handoffs.py")
S162, S140, S153, S155 = S163.S162, S163.S140, S163.S153, S163.S155
S156, S147 = S157.S156, S157.S156.S147
EXPERIMENT = "165-s3-impact-scope"
STOPS = (*S162.STOP, *S147.SCOPES)
PROCESSES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Return, ast.Raise,
             ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)
ISSUE_CUES = re.compile(
    r"\b(?:both|either|whereas|unlike|versus|respectively|while|only when|also when|in both|"
    r"instead|separately|unchanged|without affecting|should still|as well as)\b", re.I)
GENERIC = {"main","test","get","set","call","build","run","config","help","update",
           "super","default","self","cls","args","kwargs","value","name","data","key","result","item"}


def expression(node):
    return ast.unparse(node) if node is not None else None


def lexical_calls(block, guards=()):
    for stmt in block:
        if isinstance(stmt, STOPS):
            continue
        if isinstance(stmt, ast.Call):
            yield stmt, guards
        if isinstance(stmt, (ast.If, ast.IfExp, ast.While)):
            test = (stmt.lineno, expression(stmt.test)[:220])
            yield from lexical_calls([stmt.test], guards)
            left = [stmt.body] if isinstance(stmt, ast.IfExp) else stmt.body
            right = [stmt.orelse] if isinstance(stmt, ast.IfExp) else stmt.orelse
            yield from lexical_calls(left, (*guards, (*test, True)))
            yield from lexical_calls(right, (*guards, (*test, False)))
        else:
            yield from lexical_calls(ast.iter_child_nodes(stmt), guards)


def formals(sig, call, bound_receiver):
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return None
    args = [None, *call.args] if bound_receiver else call.args
    try:
        bound = sig.bind(*args, **{k.arg: k.value for k in call.keywords})
    except TypeError:
        return None
    explicit = set(bound.arguments)
    bound.apply_defaults()
    rendered = {}
    for name, value in bound.arguments.items():
        if isinstance(value, tuple):
            text = [expression(v) for v in value]
        elif isinstance(value, dict):
            text = {k: expression(v) for k, v in value.items()}
        elif value is None and bound_receiver:
            text = bound_receiver
        else:
            text = expression(value)
        rendered[name] = [text, "explicit" if name in explicit else "default"]
    return rendered


def operands(stmt):
    if isinstance(stmt, (ast.If, ast.While)):
        return [stmt.test]
    if isinstance(stmt, (ast.For, ast.AsyncFor)):
        return [stmt.iter]
    return list(ast.iter_child_nodes(stmt))


def lineage(fn):
    # The candidate index tracks only potential influence. Issue review checks
    # actual value identity at the selected processing statement.
    definitions = defaultdict(set)
    for p in S157.signature(fn).parameters:
        definitions[p].add(p)
    nodes = list(S147.lexical(fn.body, skip_comprehensions=True))
    flows = []
    for n in nodes:
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.For, ast.AsyncFor)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            src = n.iter if isinstance(n, (ast.For, ast.AsyncFor)) else n.value
            left = {p.id for t in targets for p in ast.walk(t) if isinstance(p, ast.Name)
                    and isinstance(p.ctx, ast.Store)}
            right = {p.id for p in ast.walk(src) if isinstance(p, ast.Name)
                     and isinstance(p.ctx, ast.Load)} if src is not None else set()
            if left and right:
                flows.append((left, right))
    for _ in range(4):
        changed = False
        for left, right in flows:
            dependencies = set().union(*(definitions[k] for k in right))
            for target in left:
                changed |= not dependencies <= definitions[target]
                definitions[target].update(dependencies)
        if not changed:
            break
    for stmt in nodes:
        if isinstance(stmt, PROCESSES):
            names = {n.id for root in operands(stmt) for n in ast.walk(root)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            required = set().union(*(definitions[n] for n in names))
            if required:
                yield stmt, required


def declarations(index):
    choices = {}
    lexical_locals = {}
    direct_members = set()
    for path, tree in index.source.trees.items():
        if tree is None:
            continue
        for node in tree.body:
            if isinstance(node, S162.FUNCTIONS):
                direct_members.add((path, node))
            if not isinstance(node, ast.ClassDef) or node.decorator_list or node.keywords:
                continue
            methods = S147.bindings(node.body)
            for fn in node.body:
                if not isinstance(fn, S162.FUNCTIONS):
                    continue
                direct_members.add((path, fn))
                positional = fn.args.posonlyargs + fn.args.args
                if not positional or fn.decorator_list:
                    continue
                known = {}
                for member, found in methods.items():
                    decl = found[0][0]
                    if len(found) == 1 and isinstance(decl, S162.FUNCTIONS) and not decl.decorator_list:
                        if (callee := index.ids.get((path, decl))) is not None:
                            known[member] = callee
                choices[path, fn] = positional[0].arg, known
    for path, fn in direct_members:
        assignments = set(S147.bindings(fn.body))
        params = set(S157.signature(fn).parameters)
        lexical_locals[path, fn] = (assignments, assignments | params)
    return lexical_locals, choices


def group_calls(packet, sources):
    blocks = {p: [] for p in packet["files"]}
    for mid, m in packet["members"].items():
        path, qname = m["key"]
        lo, hi = m["span"]
        blocks[path].append({"id": int(mid), "qname": qname, "start": lo, "end": hi})
    tree = S147.Calls({"blocks":[{"path": p, "members": seq} for p, seq in blocks.items()]},
                     {p: v for p,v in sources.items() if v is not None})
    locals_, class_methods = declarations(tree)
    nodes = {mid: fn for mid, fn in tree.source.nodes.items() if fn is not None}
    keys = {mid: packet["members"][str(mid)]["key"] for mid in nodes}
    signatures = {mid: S157.signature(fn) for mid, fn in nodes.items()}
    already = {}
    calls = defaultdict(list)
    unknown = Counter()
    snapshots = {p: s.splitlines() for p,s in sources.items() if s is not None}
    for mid, caller in nodes.items():
        path = keys[mid][0]
        if (path, caller) not in locals_:
            continue
        writes, local = locals_[path, caller]
        for call, guards in lexical_calls(caller.body):
            dotted = S156.name(call.func)
            if not dotted:
                unknown["dynamic_target"] += 1
                continue
            receiver, dot, leaf = dotted.partition(".")
            bound = None
            if key := class_methods.get((path, caller)):
                parameter, methods = key
                if receiver == parameter and dot and receiver not in writes:
                    bound = methods.get(leaf)
            if bound is not None:
                callee = bound
                binding = "declared_receiver_class"
            else:
                cache_key = (path, dotted)
                if receiver in local:
                    callee = None
                else:
                    if cache_key not in already:
                        already[cache_key] = tree.resolve(path, dotted, set())
                    callee = already[cache_key]
                binding = "unique_window_symbol"
            if callee not in signatures:
                unknown["unresolved_target"] += 1
                continue
            params = formals(signatures[callee], call, receiver if bound is not None else None)
            if params is None:
                unknown["unbound_arguments"] += 1
                continue
            calls[callee].append({"caller": keys[mid], "line": call.lineno, "column": call.col_offset,
                                  "end": call.end_lineno, "call": expression(call), "binding": binding,
                                  "guards": guards, "arguments": params})
    found = []
    for callee, sites in calls.items():
        classes = {(tuple(r["caller"]), tuple(r["guards"]), json.dumps(r["arguments"], sort_keys=True)) for r in sites}
        if len(classes) < 2:
            continue
        key = keys[callee]
        shared = set.intersection(*(set(c["arguments"]) for c in sites))
        processing = [{"line": n.lineno, "end": n.end_lineno, "kind": type(n).__name__, "formals": sorted(seen & shared),
                       "source": snapshots[key[0]][n.lineno - 1].strip()}
                      for n, seen in lineage(nodes[callee]) if shared & seen]
        if not processing:
            continue
        choices = {n: sorted({json.dumps(c["arguments"][n], ensure_ascii=False, sort_keys=True) for c in sites})
                   for n in shared}
        found.append({"callee": key, "span": packet["members"][str(callee)]["span"],
                      "signature": expression(nodes[callee].args), "sites": sites, "processing": processing,
                      "distinct_formals": sorted(n for n,v in choices.items() if len(v) > 1)})
    found.sort(key=lambda g: (packet["files"].index(g["callee"][0]), g["span"][0]))
    for i,g in enumerate(found, 1):
        g["id"] = i
        for j, site in enumerate(g["sites"], 1):
            site["id"] = j
    return found, dict(unknown)


def issue_index(issue, groups):
    names = {x.casefold() for x in S162.identifiers(issue) if len(x) >= 3} - GENERIC
    highlighted = {x.casefold() for token in re.findall(r"`([^`\n]+)`", issue)
                   for x in S162.identifiers(token) if len(x) >= 3} - GENERIC
    for group in groups:
        owner = group["callee"][1].split(".")
        callers = {name for r in group["sites"] for name in r["caller"][1].split(".")}
        symbols = {s.casefold() for s in [*owner,*callers]} - GENERIC
        group["issue_symbols"] = sorted(symbols & names)
        group["review_rank"] = 4*len(symbols & highlighted) + len(symbols & names)
    cue_lines = [line.strip()[:320] for line in issue.splitlines() if ISSUE_CUES.search(line)][:16]
    return cue_lines


def prepare(out, limit):
    prior_dir = S163.OFFLINE
    ids = S162.jload(prior_dir / "sample.json")["ids"]
    prior, original = S162.frozen_stage(prior_dir, "inputs", ids)
    path = out / "blind/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    S153.freeze_file(out / "sample.json", {"experiment": EXPERIMENT, "ids": ids, "source_sha256": original["rows_sha256"],
                     "runner_sha256": S153.text_hash(Path(__file__))})
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids[:limit], 1):
            file = S163.artifact(out, "blind", iid)
            if iid in done:
                assert S155.digest(file) == done[iid]["packet_sha256"]
                continue
            assert S155.digest(S162.serial_file(prior_dir, iid)) == prior[iid]["packet_sha256"]
            packet = S162.load_packet(prior_dir, iid)
            sources = S163.sources_for(db, packet["snapshot_id"], packet["files"])
            groups, unknown = group_calls(packet, sources)
            cues = issue_index(packet["issue"], groups)
            metadata = {k: packet[k] for k in ("iid", "files", "window_order_sha256", "snapshot_id")}
            sha = S163.write_packet(file, {**metadata, "issue": packet["issue"], "groups": groups, "cue_lines": cues})
            S140.append(path, {**metadata, "packet_sha256": sha, "groups": len(groups), "sites": sum(len(g["sites"]) for g in groups),
                              "anchored_groups": sum(bool(g["issue_symbols"]) for g in groups),
                              "cue_lines": len(cues), "unknown": unknown})
            S153.progress("calls", n, len(ids[:limit]), iid, started)
    if limit is not None:
        return
    rows = S153.indexed(path)
    assert set(rows) == set(ids) and len(ids) == 299
    totals = {"tasks": len(rows), "rows_sha256": S153.text_hash(path),
              **{key: sum(r[key] for r in rows.values()) for key in ("groups", "sites", "anchored_groups", "cue_lines")},
              "tasks_with_groups": sum(bool(r["groups"]) for r in rows.values()),
              "unknown": dict(sum((Counter(r["unknown"]) for r in rows.values()), Counter()))}
    S153.freeze_file(path.with_name("freeze.json"), totals)
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    S162.memguard.watch()
    prepare(args.outdir, args.limit)


if __name__ == "__main__":
    main()
