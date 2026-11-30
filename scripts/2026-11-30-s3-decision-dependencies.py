"""Freeze and score same-window coverage from direct call and result-use edges."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import statistics
import time
from collections import Counter, defaultdict
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s146", ROOT / "scripts/2026-11-30-s3-edit-obstruction.py")
S146 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S146)

import memguard  # noqa: E402

S140, S142, S143 = S146.S140, S146.S142, S146.S143
EXPERIMENT = "147-s3-decision-dependencies"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
CAPS = {"candidates": 40, "source_tokens": 2000}
TYPES = S146.TYPES
SCOPES = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
EXPR_OPERATORS = (ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Attribute,
                  ast.Subscript, ast.Slice)


def lexical(nodes, skip_comprehensions=False):
    for node in nodes:
        yield node
        if isinstance(node, (*TYPES, ast.ClassDef, ast.Lambda)):
            continue
        if skip_comprehensions and isinstance(node, SCOPES):
            continue
        yield from lexical(ast.iter_child_nodes(node), skip_comprehensions)


def bindings(statements):
    found = defaultdict(list)
    for node in lexical(statements):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                found[alias.asname or alias.name.split(".")[0]].append((node, alias))
        elif isinstance(node, (*TYPES, ast.ClassDef)):
            found[node.name].append((node, None))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            found[node.id].append((node, None))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                found[name].append((node, None))
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            found[node.name].append((node, None))
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found[node.rest].append((node, None))
    return found


class Calls:
    def __init__(self, task, content):
        self.source = S146.Binding(task, content)
        self.ids = {(self.source.members[vid][0], node): vid
                    for vid, node in self.source.nodes.items() if node is not None}
        self.module_bindings = {path: bindings(tree.body) for path, tree in self.source.trees.items()
                                if tree is not None}
        self.modules = defaultdict(list)
        self.package = {}
        for path in content:
            if not path.endswith(".py"):
                continue
            module_path = path
            if path.split("/", 1)[0] in {"src", "lib", "python"}:
                module_path = path.split("/", 1)[1] if "/" in path else path
            is_package = module_path.endswith("/__init__.py")
            module = module_path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            self.modules[module].append(path)
            self.package[path] = module if is_package else module.rpartition(".")[0]

    def declared(self, path, names):
        if path not in self.module_bindings or not 1 <= len(names) <= 2:
            return None
        table = self.module_bindings[path]
        if "*" in table or len(table.get(names[0], [])) != 1:
            return None
        node, _ = table[names[0]][0]
        if node not in self.source.trees[path].body:
            return None
        if len(names) == 2:
            if not isinstance(node, ast.ClassDef) or node.decorator_list or node.bases or node.keywords:
                return None
            methods = bindings(node.body).get(names[1], [])
            if len(methods) != 1 or methods[0][0] not in node.body:
                return None
            node = methods[0][0]
        if isinstance(node, TYPES) and not node.decorator_list:
            return self.ids.get((path, node))
        return None

    def imported(self, module, names):
        paths = self.modules[module]
        return self.declared(paths[0], names) if len(paths) == 1 else None

    def resolve(self, path, dotted, locals_):
        first, *rest = dotted.split(".")
        scope = self.module_bindings[path]
        if first in locals_ or "*" in scope or len(scope.get(first, [])) != 1:
            return None
        node, alias = scope[first][0]
        if alias is None:
            return self.declared(path, [first, *rest])
        if node not in self.source.trees[path].body:
            return None
        if isinstance(node, ast.Import):
            if not alias.asname:
                prefix = alias.name.split(".")[1:]
                if rest[:len(prefix)] != prefix:
                    return None
                rest = rest[len(prefix):]
            return self.imported(alias.name, rest)
        module = node.module or ""
        if node.level:
            try:
                module = resolve_name("." * node.level + module, self.package[path])
            except ImportError:
                return None
        direct = self.imported(module, [alias.name, *rest])
        submodule = None
        paths = self.modules[module]
        if rest and len(paths) == 1 and paths[0] in self.module_bindings:
            package_symbols = self.module_bindings[paths[0]]
            if paths[0].endswith("/__init__.py") and alias.name not in package_symbols and "*" not in package_symbols:
                submodule = self.imported(f"{module}.{alias.name}", rest)
        return direct if direct is not None else submodule

    def from_anchor(self, anchor):
        node = self.source.nodes[anchor]
        path, _ = self.source.members[anchor]
        tree = self.source.trees[path]
        if node is None or (node not in tree.body and not any(
                isinstance(cls, ast.ClassDef) and node in cls.body for cls in tree.body)):
            return [], Counter({"unresolved_anchor_scope": 1})
        local = bindings(node.body)
        params = {arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)}
        locals_ = set(local) | params
        uses = result_uses(node.body, local, params)
        calls = (x for x in lexical(node.body, skip_comprehensions=True) if isinstance(x, ast.Call))
        edges, unknown = [], Counter()
        for call in sorted(calls, key=lambda x: (x.lineno, x.col_offset, -x.end_lineno, -x.end_col_offset)):
            dotted = S146.dotted_name(call.func)
            vid = self.resolve(path, dotted, locals_) if dotted else None
            if vid is None:
                unknown["unresolved_call"] += 1
                continue
            target = self.source.nodes[vid]
            generator = any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in lexical(target.body))
            decisions = []
            for use, kind, await_result, assignment in uses.get(call, []):
                if generator or (isinstance(target, ast.AsyncFunctionDef) and not await_result):
                    continue
                proof = {"kind": kind, "use": self.location(anchor, use)}
                if assignment is not None:
                    proof["assignment"] = self.location(anchor, assignment)
                decisions.append(proof)
            edges.append({"caller": anchor, "callee": vid, "symbol": dotted,
                          "call": self.location(anchor, call), "uses": decisions})
        return edges, unknown

    def location(self, vid, node):
        path, _ = self.source.members[vid]
        return {**self.source.point(vid, node.lineno), "column_utf8_zero_based": node.col_offset,
                "end_line": node.end_lineno, "end_column_utf8_exclusive": node.end_col_offset,
                "source": ast.get_source_segment(self.source.source[path], node)}


def direct_operands(expr):
    if isinstance(expr, ast.Await) and isinstance(expr.value, ast.Call):
        yield expr.value, True
    elif isinstance(expr, (ast.Name, ast.Call)):
        yield expr, False
    elif isinstance(expr, EXPR_OPERATORS):
        for child in ast.iter_child_nodes(expr):
            yield from direct_operands(child)
    elif isinstance(expr, ast.IfExp):
        for child in (expr.body, expr.orelse):
            yield from direct_operands(child)


def child_statement_lists(node):
    for _, item in ast.iter_fields(node):
        if not isinstance(item, list) or not item:
            continue
        if all(isinstance(child, ast.stmt) for child in item):
            yield item
        else:
            for child in item:
                if isinstance(child, (ast.ExceptHandler, ast.match_case)):
                    yield from child_statement_lists(child)


def result_uses(statements, local, params):
    results = defaultdict(list)

    def record(expressions, kind, pending):
        for expr in expressions:
            for value, awaited in direct_operands(expr):
                if isinstance(value, ast.Call):
                    results[value].append((expr, kind, awaited, None))
                elif value.id in pending:
                    call, awaited, assignment = pending[value.id]
                    results[call].append((expr, kind, awaited, assignment))

    def visit(body):
        pending = {}
        for stmt in body:
            if isinstance(stmt, (*TYPES, ast.ClassDef)):
                continue
            # A statement's branch body is scanned separately with its own bindings.
            expressions = (x for x in ast.iter_child_nodes(stmt) if isinstance(x, ast.expr))
            for node in lexical(expressions, skip_comprehensions=True):
                if isinstance(node, ast.IfExp):
                    record((node.test,), "branch", pending)
            if isinstance(stmt, (ast.If, ast.While, ast.Assert)):
                record((stmt.test,), "branch", pending)
            elif isinstance(stmt, ast.Return):
                record((stmt.value,), "return", pending)
            elif isinstance(stmt, ast.Raise):
                record((stmt.exc, stmt.cause), "raise", pending)
                if isinstance(stmt.exc, ast.Call):
                    record([*stmt.exc.args, *(k.value for k in stmt.exc.keywords)], "raise_argument", pending)
            for block in child_statement_lists(stmt):
                visit(block)
            target = None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target = stmt.targets[0]
            elif isinstance(stmt, ast.AnnAssign):
                target = stmt.target
            if isinstance(target, ast.Name) and target.id not in params and local[target.id] == [(target, None)]:
                value = stmt.value
                call = value.value if isinstance(value, ast.Await) else value
                if isinstance(call, ast.Call):
                    pending[target.id] = (call, isinstance(value, ast.Await), stmt)

    visit(statements)
    return results


def plan(task, kept, world):
    binder = Calls(task, world.content)
    keys = task["keys"]
    edges, unknown = [], Counter()
    for anchor in kept:
        found, unclear = binder.from_anchor(anchor)
        edges.extend(found)
        unknown.update(unclear)
    order = list(dict.fromkeys(edge["callee"] for edge in edges if edge["callee"] not in kept))
    priority = {edge["callee"] for edge in edges if edge["uses"]}
    orders = {"A": order, "B": sorted(order, key=lambda vid: vid not in priority)}
    members = binder.source.members
    rendered = {}
    arms = {}
    for arm, ranked in orders.items():
        selected, readable, tokens = [], [], 0
        for vid in ranked:
            if len(selected) == CAPS["candidates"]:
                break
            if vid not in rendered:
                path, member = members[vid]
                _, info = S140.S137.render_exec(world.content[path], member["start"], member["end"],
                                               task["per_func_tok"])
                rendered[vid] = {k: info[k] for k in ("tok", "code_lines", "mode")}
            info = rendered[vid]
            if tokens + info["tok"] > CAPS["source_tokens"]:
                continue
            selected.append(vid)
            tokens += info["tok"]
            if info["code_lines"]:
                readable.append(vid)
        arms[arm] = {"selected": selected, "readable": readable, "candidates": len(selected), "source_tokens": tokens}
    assert set(orders["A"]) == set(orders["B"])
    assert all(keys[vid - 1] == [path, member["qname"]] for vid, (path, member) in members.items())
    assert all(arm["source_tokens"] <= CAPS["source_tokens"] and arm["candidates"] <= CAPS["candidates"]
               for arm in arms.values())
    changed = set(arms["A"]["selected"]) != set(arms["B"]["selected"])
    candidate_ids = set(order) | set(kept)
    return {"iid": task["iid"], "snapshot_id": world.snapshot_id, "kept": kept,
            "paths_sha256": {path: S146.sha(world.content[path]) for path in sorted(binder.source.trees)},
            "per_func_tok": task["per_func_tok"],
            "keys": {str(vid): list(keys[vid - 1]) for vid in sorted(candidate_ids)},
            "edges": edges, "unknown": dict(unknown), "orders": orders, "rendered": rendered,
            "membership_changed": changed, "arms": arms}


def projected_rows(path, fields):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            yield {field: row[field] for field in fields}


def setup():
    tasks = list(projected_rows(S142.PRECHECK / "tasks.jsonl",
                                ("iid", "keys", "blocks", "per_func_tok")))
    refs = {r["iid"]: r["kept"] for r in projected_rows(S143.REFERENCE, ("iid", "kept"))}
    cohort, _ = S140.S.load_sample()
    assert len(tasks) == len(refs) == 48 and [t["iid"] for t in tasks] == cohort
    assert set(cohort) == set(refs) and all(len(set(kept)) == 7 for kept in refs.values())
    files = [Path(__file__).resolve(), DEFINITION, *(ROOT / rel for rel in S146.DEPENDENCIES),
             ROOT / "scripts/2026-11-30-s3-edit-obstruction.py",
             ROOT / "scripts/2026-11-29-s3-holdout-run.py",
             ROOT / "experiments/009-mechanism-library/code/memguard.py"]
    manifest = {"experiment": EXPERIMENT, "cohort": cohort, "kept": refs, "caps": CAPS, "model_calls": 0,
                "historical_140_actual_hits": 38,
                "rules_sha256": {p.relative_to(ROOT).as_posix(): S146.sha(p.read_bytes()) for p in files},
                "window_sha256": {t["iid"]: S146.sha(S142.dump(t)) for t in tasks}}
    return tasks, manifest


def select(tasks, manifest, out):
    dest = out / "blind" / "rows.jsonl"
    seal = dest.with_name("freeze.json")
    if seal.exists():
        assert json.loads(seal.read_text(encoding="utf-8"))["sha256"] == S146.sha(dest.read_bytes())
        print(f"Blind selections already frozen: {dest}", flush=True)
        return
    previous = S142.rows(dest)
    done = {r["iid"] for r in previous}
    assert len(done) == len(previous) and done <= set(manifest["cohort"])
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        if iid in done:
            continue
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            S140.append(dest, plan(task, manifest["kept"][iid], world))
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        rss = memguard.check(S140.S.RSS_LIMIT, iid)
        peak = max(peak, rss)
        if n == 1 or n % 8 == 0 or n == len(tasks):
            print(f"{n}/{len(tasks)} {iid} rss={rss:.0f}MiB peak={peak:.0f}MiB "
                  f"pool_cache={len(S140.P0.Pool._cache)} elapsed={time.monotonic()-started:.0f}s", flush=True)
    S143.write_json(seal, {"sha256": S146.sha(dest.read_bytes()), "tasks": len(S142.rows(dest)),
                         "elapsed_s_this_invocation": round(time.monotonic() - started, 1),
                         "sampled_peak_rss_mib_this_invocation": round(peak, 1)})


def score(tasks, manifest, out):
    blind = out / "blind" / "rows.jsonl"
    freeze = json.loads((blind.parent / "freeze.json").read_text(encoding="utf-8"))
    assert freeze["sha256"] == S146.sha(blind.read_bytes())
    selected = {r["iid"]: r for r in S142.rows(blind)}
    assert freeze["tasks"] == len(tasks) == len(selected) and set(selected) == set(manifest["cohort"])
    gold = S140.S.E.load_gold(set(selected))
    reference = {r["iid"]: r for r in projected_rows(S143.REFERENCE, ("iid", "filled_hit"))}
    records = []
    for task in tasks:
        iid = task["iid"]
        row = selected[iid]
        keys = [tuple(key) for key in task["keys"]]
        targets = set(gold[iid]["targets"]) & set(keys)
        direct = targets & {keys[vid - 1] for vid in row["kept"]}
        missing = targets - direct
        historical = {keys[vid - 1] for vid in reference[iid]["filled_hit"]}
        assert historical <= missing and row["kept"] == manifest["kept"][iid]
        visible = {arm: missing & {keys[vid - 1] for vid in r["readable"]} for arm, r in row["arms"].items()}
        gained, lost = visible["B"] - visible["A"], visible["A"] - visible["B"]
        records.append({**row, "direct_hits": sorted(direct), "missing_window_targets": sorted(missing),
                        "historical_140_recovered": sorted(historical), "B_gained": sorted(gained), "B_lost": sorted(lost),
                        "readable_targets": {arm: sorted(v) for arm, v in visible.items()},
                        "three_slot_upper": {arm: len(direct) + min(3, len(v)) for arm, v in visible.items()}})
    gold_window = sum(len(r["direct_hits"]) + len(r["missing_window_targets"]) for r in records)
    direct_hits = sum(len(r["direct_hits"]) for r in records)
    assert gold_window == 68 and direct_hits == 30
    assert direct_hits + sum(len(r["historical_140_recovered"]) for r in records) == 38
    added = sum(len(r["B_gained"]) for r in records)
    displaced = sum(len(r["B_lost"]) for r in records)
    summary = {"experiment": EXPERIMENT, "tasks": len(records), "model_calls": 0, "gold_window": gold_window,
               "direct_hits": direct_hits, "missing": gold_window - direct_hits, "B_gained": added,
               "B_lost": displaced, "B_net": added - displaced,
               "B_tasks_gained": sum(bool(r["B_gained"]) for r in records),
               "B_tasks_lost": sum(bool(r["B_lost"]) for r in records),
               "tasks_with_candidates": sum(bool(r["orders"]["A"]) for r in records),
               "tasks_with_priority_candidates": sum(any(e["uses"] and e["callee"] not in r["kept"]
                                                         for e in r["edges"]) for r in records),
               "tasks_order_changed": sum(r["orders"]["A"] != r["orders"]["B"] for r in records),
               "tasks_membership_changed": sum(r["membership_changed"] for r in records),
               "historical_140_actual_hits": manifest["historical_140_actual_hits"],
               "unknown": dict(sum((Counter(r["unknown"]) for r in records), Counter())),
               "blind_run": freeze, "arms": {}}
    for arm in ("A", "B"):
        summary["arms"][arm] = {"readable_targets": sum(len(r["readable_targets"][arm]) for r in records),
                                "three_slot_upper": sum(r["three_slot_upper"][arm] for r in records),
                                "median_candidates": statistics.median(r["arms"][arm]["candidates"] for r in records),
                                "source_tokens": sum(r["arms"][arm]["source_tokens"] for r in records)}
    summary["model_gate"] = (summary["B_net"] > 0 and
                             summary["arms"]["B"]["three_slot_upper"] > summary["historical_140_actual_hits"])
    (out / "rows.jsonl").write_text("".join(S142.dump(r) + "\n" for r in records), encoding="utf-8")
    S143.write_json(out / "summary.json", summary)
    print(S142.dump(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--stage", choices=("freeze", "select", "score"), required=True)
    args = parser.parse_args()
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    tasks, manifest = setup()
    frozen = out / "freeze.json"
    if args.stage == "freeze":
        out.mkdir(parents=True, exist_ok=True)
        with frozen.open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    elif json.loads(frozen.read_text(encoding="utf-8")) != manifest:
        raise RuntimeError("Frozen rules, window or top-seven nominations changed")
    elif args.stage == "select":
        select(tasks, manifest, out)
    else:
        score(tasks, manifest, out)


if __name__ == "__main__":
    main()
