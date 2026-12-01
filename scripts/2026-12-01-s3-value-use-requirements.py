"""Blind offline comparison of source distance and verified use-site requirements."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import random
import re
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S153 = load("s153", "2026-12-01-s3-joint-observation-localization.py")
S147 = load("s147", "2026-11-30-s3-decision-dependencies.py")
S146, S140, S127 = S153.S146, S153.S140, S153.S127
S142, S143 = S153.S142, S153.S143
memguard = S153.memguard
EXPERIMENT = "154-s3-value-use-requirements"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
SAMPLE = "django__django-15320"
SEED = 20261201
K = 10
UNKNOWN = object()
NOMINAL = {"bool", "bytes", "dict", "float", "int", "list", "set", "str", "tuple"}
UNPACK = re.compile(r"(?:not enough|too many) values to unpack \(expected (\d+)(?:, got (\d+))?")
STACK = re.compile(r'Traceback \(most recent call last\)|File ["\'][^\n]*?["\'], line \d+, in |\.py:\d+:\s+in\s+\w')


def freeze_cohort(prior, issues, out):
    assert len(prior) == len(issues) == 299
    pool = {"trace": [], "no_trace": []}
    for iid, issue in sorted(issues.items()):
        if iid != SAMPLE:
            pool["trace" if STACK.search(issue) else "no_trace"].append(iid)
    rng = random.Random(SEED)
    strata = {kind: sorted(rng.sample(ids, 12)) for kind, ids in pool.items()}
    cohort = {"experiment": EXPERIMENT, "seed": SEED, "strata": strata, "pool_sizes": {k: len(v) for k, v in pool.items()},
              "sample_only": SAMPLE, "issue_sha256": {iid: S146.sha(issues[iid]) for iid in sorted(issues)}}
    S153.freeze_file(out / "sample.json", cohort)
    return cohort


def case_requirements(typ, message, statement, located_line=None):
    options = []
    for node in S153.own_nodes([statement]):
        if located_line is not None and isinstance(node, ast.expr) and not node.lineno <= located_line <= node.end_lineno:
            continue
        if typ == "AttributeError" and "NoneType" in message and isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            field = S153.FIELD.search(message)
            if field and node.attr == field[1]:
                options.append((node, node.value, {"kind": "non_none", "attribute": node.attr}))
        if typ in ("IndexError", "KeyError") and isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            index = literal(node.slice, {})
            if typ == "IndexError" and type(index) is int:
                options.append((node, node.value, {"kind": "index", "index": index}))
            if typ == "KeyError" and type(index) in (int, str) and (repr(index) == message.strip() or str(index) == message.strip()):
                options.append((node, node.value, {"kind": "key", "key": index}))
        if typ == "ZeroDivisionError" and isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            options.append((node, node.right, {"kind": "nonzero"}))
    need = UNPACK.search(message)
    assignment = isinstance(statement, ast.Assign) and len(statement.targets) == 1
    target = statement.targets[0] if assignment else statement.target if isinstance(statement, ast.For) else None
    if isinstance(target, (ast.Tuple, ast.List)):
        parts = target.elts
        none_item = typ == "TypeError" and "unpack non-iterable NoneType" in message
        if not any(isinstance(p, ast.Starred) for p in parts) and (need or none_item):
            if not need or int(need[1]) == len(parts):
                operand = statement.value if assignment else statement.iter
                options.append((statement, operand, {"kind": "unpack" if assignment else "item_unpack",
                               "size": len(parts), "none_observed": none_item,
                               "observed_size": int(need[2]) if need and need[2] else None}))
    return options


def literal(node, values):
    if isinstance(node, ast.Constant) and type(node.value) in (type(None), bool, bytes, int, float, str):
        return node.value
    if isinstance(node, ast.Name):
        return values.get(node.id, UNKNOWN)
    if isinstance(node, ast.UnaryOp):
        value = literal(node.operand, values)
        if value is not UNKNOWN and isinstance(node.op, ast.Not):
            return not value
        if type(value) in (int, float) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, (ast.Tuple, ast.List)):
        items = [literal(n, values) for n in node.elts]
        if all(item is not UNKNOWN for item in items):
            return tuple(items) if isinstance(node, ast.Tuple) else items
    if isinstance(node, ast.Dict):
        keyed = [literal(n, values) for n in node.keys]
        items = [literal(n, values) for n in node.values]
        if all(type(key) in (int, str, bool, bytes, type(None)) for key in keyed) and all(v is not UNKNOWN for v in items):
            return dict(zip(keyed, items))
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
        left, right = literal(node.left, values), literal(node.comparators[0], values)
        if left is UNKNOWN or right is UNKNOWN:
            return UNKNOWN
        op = node.ops[0]
        if isinstance(op, (ast.Is, ast.IsNot)):
            if left is None or right is None or type(left) is bool or type(right) is bool:
                return (left is right) == isinstance(op, ast.Is)
        else:
            return (left == right) == isinstance(op, ast.Eq)
    return UNKNOWN


def actuals(fn, call):
    args = fn.args
    positional = [p.arg for p in (*args.posonlyargs, *args.args)]
    keyword = {p.arg for p in (*args.args, *args.kwonlyargs)}
    if args.vararg or args.kwarg or any(isinstance(n, ast.Starred) for n in call.args):
        return None
    if len(call.args) > len(positional):
        return None
    result = dict(zip(positional, call.args))
    for kw in call.keywords:
        if kw.arg not in keyword or kw.arg in result:
            return None
        result[kw.arg] = kw.value
    defaults = dict(zip(positional[len(positional)-len(args.defaults):], args.defaults))
    defaults.update({a.arg: value for a, value in zip(args.kwonlyargs, args.kw_defaults) if value is not None})
    for name in set(positional) | keyword:
        if name not in result and name not in defaults:
            return None
        if name not in result:
            result[name] = defaults[name]
    return result


def delivered(fn, arguments):
    """Resolve one literal return along an explicitly evaluable function path."""
    if not isinstance(fn, ast.FunctionDef) or any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in S153.own_nodes(fn.body)):
        return UNKNOWN, None
    values = dict(arguments)

    def walk(body):
        for item in body:
            if isinstance(item, ast.Return):
                return True, (None if item.value is None else literal(item.value, values)), item
            if isinstance(item, ast.If):
                condition = literal(item.test, values)
                if condition is UNKNOWN:
                    return True, UNKNOWN, None
                exit_, value, point = walk(item.body if condition else item.orelse)
                if exit_:
                    return exit_, value, point
            elif isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                values[item.targets[0].id] = literal(item.value, values)
            elif not (isinstance(item, ast.Pass) or isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)):
                return True, UNKNOWN, None
        return False, UNKNOWN, None

    return walk(fn.body)[1:]


def violation(requirement, value):
    if value is UNKNOWN:
        return None
    kind = requirement["kind"]
    if kind == "non_none":
        return value is None
    if kind == "nonzero":
        return value == 0 if type(value) in (int, float, bool) else None
    if kind == "index":
        return not -len(value) <= requirement["index"] < len(value) if type(value) in (bytes, list, str, tuple) else None
    if kind == "key":
        return requirement["key"] not in value if type(value) is dict else None
    if kind == "item_unpack" and type(value) in (list, tuple):
        if requirement["none_observed"]:
            return any(item is None for item in value)
        verdicts = [violation({**requirement, "kind": "unpack"}, item) for item in value]
        return True if True in verdicts else None if None in verdicts else False
    if kind == "unpack":
        if value is None:
            return requirement["observed_size"] is None
        if type(value) not in (bytes, dict, list, str, tuple):
            return None
        observed = requirement["observed_size"]
        return len(value) != requirement["size"] if observed is None or observed == len(value) else None
    return None


def receiver_loads(name, nodes):
    return [n for n in nodes if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)]


def source_assignments(name, nodes, fn, parents):
    writes = S147.bindings(fn.body).get(name, [])
    result = []
    for target, _ in writes:
        if not isinstance(target, ast.Name) or not isinstance(target.ctx, ast.Store):
            return []
        stmt = parents.get(target)
        if not isinstance(stmt, ast.Assign) or target not in stmt.targets or stmt not in nodes:
            return []
        result.append(stmt)
    return result


def truthy_guard(call, name, parents):
    while call in parents:
        parent = parents[call]
        if isinstance(parent, ast.If) and call in parent.body and isinstance(parent.test, ast.Name) and parent.test.id == name:
            return True
        call = parent
    return False


def local_none_item(fn, use, operand, width):
    """Trace a None item to its unique append in a non-escaping, locally built list."""
    if not isinstance(operand, ast.Name):
        return None
    ordered = list(S153.own_nodes(fn.body))
    nodes = set(ordered)
    parents = {child: node for node in ordered for child in ast.iter_child_nodes(node) if child in nodes}
    initial = source_assignments(operand.id, nodes, fn, parents)
    if not initial or any(s.lineno >= use.lineno or not isinstance(s.value, ast.List) or s.value.elts for s in initial):
        return None
    append = []
    for ref in receiver_loads(operand.id, ordered):
        if ref is operand:
            continue
        attr = parents.get(ref)
        call = parents.get(attr)
        if (not isinstance(attr, ast.Attribute) or attr.attr != "append" or not isinstance(call, ast.Call)
                or call.func is not attr or len(call.args) != 1 or call.keywords or call.lineno >= use.lineno):
            return None
        append.append(call)
    possible = []
    args = {call.args[0] for call in append}
    for call in append:
        arg = call.args[0]
        if isinstance(arg, (ast.List, ast.Tuple)) and len(arg.elts) == width and not any(isinstance(n, ast.Starred) for n in arg.elts):
            continue
        if isinstance(arg, ast.Constant) and arg.value is None:
            possible.append((call, []))
            continue
        if not isinstance(arg, ast.Name):
            return None
        definitions = source_assignments(arg.id, nodes, fn, parents)
        if not definitions or any(not isinstance(n.value, (ast.List, ast.Tuple)) and literal(n.value, {}) is not None
                                  for n in definitions):
            return None
        if any(isinstance(s.value, (ast.List, ast.Tuple)) and (len(s.value.elts) != width or
                any(isinstance(n, ast.Starred) for n in s.value.elts)) for s in definitions):
            return None
        for ref in receiver_loads(arg.id, ordered):
            parent = parents.get(ref)
            if ref in args or isinstance(parent, ast.If) and parent.test is ref:
                continue
            if isinstance(parent, ast.Subscript) and parent.value is ref and isinstance(parent.ctx, ast.Load) and type(literal(parent.slice, {})) is int:
                continue
            return None
        nulls = [s for s in definitions if literal(s.value, {}) is None and s.lineno < call.lineno]
        if nulls and not truthy_guard(call, arg.id, parents):
            possible.append((call, nulls))
    return possible[0] if len(possible) == 1 else None


def contract(annotation, requirement, value):
    if annotation is None:
        return None
    kind = requirement["kind"]
    if kind in ("non_none", "unpack") and isinstance(annotation, ast.Subscript):
        name = S153.type_name(S153.dotted(annotation.value))
        if name == "Optional":
            return "consumer" if kind == "non_none" else None
    if kind == "non_none" and isinstance(annotation, ast.Subscript) and S153.dotted(annotation.value) in NOMINAL:
        return "source"
    if kind == "non_none" and S153.dotted(annotation) in NOMINAL:
        return "source"
    if kind in ("unpack", "index") and isinstance(annotation, ast.Subscript) and S153.type_name(S153.dotted(annotation.value)) in ("Tuple", "tuple") and isinstance(annotation.slice, ast.Tuple):
        elements = annotation.slice.elts
        if not any(isinstance(n, ast.Constant) and n.value is Ellipsis for n in elements):
            length = len(elements)
            satisfies = length == requirement["size"] if kind == "unpack" else -length <= requirement["index"] < length
            if satisfies:
                return "source"
            if type(value) is tuple and len(value) == length:
                return "consumer"
    return None


class Trace:
    def __init__(self, task, world, files):
        self.source = S153.Source(task, world.content, files)
        self.binder = S147.Calls(task, world.content)

    def locate(self, issue):
        observations = S153.observations(self.task_id, issue)["observations"]
        for obs in observations:
            if not obs["type"]:
                continue
            choices = []
            if obs["frames"]:
                frame = obs["frames"][-1]
                bound = self.source.frame(frame)
                if bound:
                    vid, statement, line = bound
                    options = case_requirements(obs["type"], obs["actual"], statement, line)
                    if not options:
                        guard = self.guard_use(vid, statement, obs["type"])
                        if guard:
                            options.append(guard)
                    if options:
                        if len(options) != 1:
                            return None
                        use, operand, req = options[0]
                        caller = self.source.frame(obs["frames"][-2]) if len(obs["frames"]) > 1 else None
                        return vid, statement, use, operand, req, caller, obs, "exact_trace_source"
                continue
            for vid, (path, member) in self.source.members.items():
                name = member["qname"]
                if "." not in name or not re.search(rf"(?<![\w.]){re.escape(name)}(?![\w.])", issue):
                    continue
                fn = self.source.nodes[vid]
                if fn is None:
                    continue
                for statement in S153.own_nodes(fn.body):
                    if isinstance(statement, ast.stmt) and not any(isinstance(n, ast.stmt) for n in ast.iter_child_nodes(statement)):
                        choices.extend((vid, statement, use, operand, req, None, obs, "unique_named_function")
                                       for use, operand, req in case_requirements(obs["type"], obs["actual"], statement))
            if len(choices) == 1:
                return choices[0]
        return None

    def guard_use(self, vid, statement, error):
        if not isinstance(statement, ast.Raise) or not isinstance(statement.exc, ast.Call):
            return None
        if S153.type_name(S153.dotted(statement.exc.func)) != error:
            return None
        fn = self.source.nodes[vid]
        path = self.source.members[vid][0]
        guards = [n for n in S153.own_nodes(fn.body) if isinstance(n, ast.If) and statement in n.body]
        if len(guards) != 1 or not isinstance(guards[0].test, ast.UnaryOp) or not isinstance(guards[0].test.op, ast.Not):
            return None
        guard = guards[0]
        value = guard.test.operand
        if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
            return guard, value.value, {"kind": "truthy_attribute", "attribute": value.attr}
        if isinstance(value, ast.Call) and S153.dotted(value.func) == "getattr" and len(value.args) == 3 and not value.keywords:
            obj, field, default = value.args
            shadow = S153.local_symbols(fn.body, fn) | S153.local_symbols(self.source.trees[path].body)
            if "getattr" not in shadow and "*" not in shadow and isinstance(obj, ast.Name) and type(literal(field, {})) is str and literal(default, {}) is True:
                return guard, obj, {"kind": "truthy_attribute_if_present", "attribute": literal(field, {})}
        return None

    def resolve(self, vid, call):
        path = self.source.members[vid][0]
        binding = self.binder.source
        fn = binding.nodes[vid]
        tree = binding.trees[path]
        if fn is None or (fn not in tree.body and not any(isinstance(x, ast.ClassDef) and fn in x.body for x in tree.body)):
            return None
        symbol = S153.dotted(call.func)
        return self.binder.resolve(path, symbol, S153.local_symbols(fn.body, fn)) if symbol else None

    def proven_annotation(self, vid, annotation):
        symbol = S153.dotted(annotation.value if isinstance(annotation, ast.Subscript) else annotation)
        if not symbol:
            return None
        path = self.source.members[vid][0]
        module = S147.bindings(self.source.trees[path].body)
        first = symbol.split(".")[0]
        if "*" in module:
            return None
        if symbol in NOMINAL and first not in module:
            return annotation
        if symbol in {"Optional", "Tuple", "typing.Optional", "typing.Tuple"} and len(module.get(first, [])) == 1:
            node, alias = module[first][0]
            if isinstance(node, ast.ImportFrom) and node.module == "typing" and node.level == 0 and alias.name == symbol:
                return annotation
            if isinstance(node, ast.Import) and alias.name == "typing" and symbol.startswith("typing."):
                return annotation
        return None

    def locate_assignment(self, vid, statement, name):
        fn = self.source.nodes[vid]
        table = S147.bindings(fn.body)
        alternatives = table.get(name, [])
        for owner in [fn, *S153.own_nodes(fn.body)]:
            if owner is not fn and isinstance(owner, S153.NESTED):
                continue
            for _, seq in ast.iter_fields(owner):
                if not isinstance(seq, list) or statement not in seq:
                    continue
                preceding = seq[:seq.index(statement)]
                for node in reversed(preceding):
                    if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                        continue
                    target = node.targets[0]
                    if isinstance(target, ast.Name) and target.id == name and alternatives == [(target, None)]:
                        if not any(isinstance(x, (ast.Global, ast.Nonlocal)) and name in x.names for x in S153.own_nodes(fn.body)):
                            return node
        return None

    def trace_values(self, vid, statement, expr, caller, distance=0, calls=0):
        if distance >= 5 or calls >= 2:
            return []
        if isinstance(expr, ast.Name):
            assignment = self.locate_assignment(vid, statement, expr.id)
            if assignment is not None:
                value = literal(assignment.value, {})
                if type(value) in (list, dict) and len(receiver_loads(expr.id, S153.own_nodes(self.source.nodes[vid].body))) > 1:
                    return [(vid, self.source.point(vid, assignment), distance + 1, "local_assignment", UNKNOWN, None)]
                return [(vid, self.source.point(vid, assignment), distance + 1, "local_assignment",
                         value, None), *self.trace_values(
                             vid, assignment, assignment.value, None, distance + 1, calls)]
            fn = self.source.nodes[vid]
            params = {p.arg for p in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
            if caller and expr.id in params and expr.id not in S147.bindings(fn.body):
                call_owner, call_stmt, _ = caller
                matches = [n for n in S153.own_nodes([call_stmt]) if isinstance(n, ast.Call) and self.resolve(call_owner, n) == vid]
                if len(matches) == 1:
                    mapping = actuals(fn, matches[0])
                    if mapping is not None and expr.id in mapping:
                        arg = mapping[expr.id]
                        if any(arg is n for n in (*matches[0].args, *(k.value for k in matches[0].keywords))):
                            return [(call_owner, self.source.point(call_owner, call_stmt), distance + 1, "exact_caller_argument",
                                     literal(arg, {}), None), *self.trace_values(call_owner, call_stmt, arg, None, distance + 1, calls + 1)]
        if isinstance(expr, ast.Call):
            producer = self.resolve(vid, expr)
            if producer is not None:
                fn = self.source.nodes[producer]
                arguments = actuals(fn, expr)
                if arguments is None:
                    return []
                value, origin = delivered(fn, {name: literal(node, {}) for name, node in arguments.items()})
                result = origin if origin is not None else fn
                return [(producer, self.source.point(producer, result), distance + 1, "bound_return",
                         value, self.proven_annotation(producer, fn.returns))]
        value = literal(expr, {})
        return [] if value is UNKNOWN else [(vid, self.source.point(vid, statement), distance, "literal_operand", value, None)]

    def evaluate(self, iid, issue):
        self.task_id = iid
        located = self.locate(issue)
        if located is None:
            return {"observation": None, "origins": [], "mismatch": None, "owner": None,
                    "prefill": {"A": [], "B": []}, "unknown": "no_unique_supported_observation"}
        vid, stmt, use, operand, requirement, caller, obs, basis = located
        point = self.source.point(vid, use)
        origins = self.trace_values(vid, stmt, operand, caller)
        mismatch_proof = None
        if requirement["kind"] == "item_unpack" and requirement["none_observed"]:
            confirmed = local_none_item(self.source.nodes[vid], use, operand, requirement["size"])
            if confirmed is not None:
                append, initial = confirmed
                append_point = self.source.point(vid, append)
                mismatch_proof = {"kind": "unique_none_item_append", "append": append_point,
                                  "none_definitions": [self.source.point(vid, n) for n in initial],
                                  "observed_item_type": "NoneType"}
                origins.append((vid, append_point, 1, "unique_none_item_append", UNKNOWN, None))
        origins.sort(key=lambda x: (x[2], self.source.path_order[x[1]["path"]], x[1]["line"], x[0]))
        a = [origins[0][0]] if origins else []
        if origins:
            origins.insert(0, (vid, point, 0, "use_site", UNKNOWN, None))
        known = [(source, annotation, violation(requirement, value), value) for source, _, _, _, value, annotation in origins
                 if value is not UNKNOWN]
        verdicts = {v for _, _, v, _ in known if v is not None}
        mismatch = next(iter(verdicts)) if len(verdicts) == 1 else None
        responsible = {source if rule == "source" else vid for source, ann, v, value in known if v
                       if (rule := contract(ann, requirement, value)) is not None}
        owner = next(iter(responsible)) if len(responsible) == 1 and mismatch else None
        if mismatch_proof is not None:
            mismatch, owner = True, vid
        b = [owner] if owner is not None else a.copy()
        return {"observation": {"basis": basis, **point, "reported": obs["actual"], "type": obs["type"],
                                "requirement": requirement, "issue_positions": obs["positions"]},
                "origins": [{**p, "distance": d, "binding": binding, "value": None if v is UNKNOWN else repr(v),
                             "annotation": ast.unparse(ann) if ann is not None else None}
                            for _, p, d, binding, v, ann in origins],
                "mismatch": mismatch, "mismatch_proof": mismatch_proof, "owner": owner, "prefill": {"A": a, "B": b},
                "unknown": "no_static_source" if not origins else "supply_unknown" if mismatch is None else
                           "ownership_unverified" if mismatch and owner is None else None}


def sample_check(tracer, issue):
    source = tracer.source
    needles = {"Subquery.as_sql": ("query = query or self.query", "query.as_sql(compiler, connection)", "subquery_sql[1:-1]"),
               "Subquery.__init__": ("self.query = getattr(queryset, 'query', queryset)",),
               "Query.__init__": ("self.subquery = False",), "Query.as_sql": ("if self.subquery:", "sql = '(%s)' % sql"),
               "QuerySet.__init__": ("self._query = query or sql.Query(self.model)",),
               "QuerySet.query": ("return self._query",)}
    evidence = {}
    for name, markers in needles.items():
        evidence[name] = [{"path": path, "line": i, "source": source.lines[path][i - 1].strip()}
                          for path, m in source.members.values() if m["qname"] == name and path in {
                              "django/db/models/expressions.py", "django/db/models/sql/query.py", "django/db/models/query.py"}
                          for i in range(m["start"], m["end"] + 1) if any(x in source.lines[path][i - 1] for x in markers)]
    for name, sites in evidence.items():
        assert len(sites) == len(needles[name]), (name, sites)
    assert "q.query.subquery = True" in issue
    return {"fixture_only": True, "conditional_path": "standard QuerySet using its default Query",
            "required": "outer parentheses before [1:-1]", "provided": "Query.subquery defaults to False",
            "observed_counterfactual": "q.query.subquery = True", "candidate": "Subquery.__init__",
            "confirmed": ["consumer_slice", "supplier_branch", "stored_query_object"],
            "unknown": "reporter App manager runtime class not bound", "evidence": evidence}


def names_issue(issue, key):
    _, qname = key
    leaf = qname.rsplit(".", 1)[-1]
    if re.search(rf"(?<!\w){re.escape(leaf)}(?!\w)", issue):
        return True
    if leaf == "__init__" and "." in qname:
        cls = qname.rsplit(".", 1)[0].rsplit(".", 1)[-1]
        return bool(re.search(rf"\b{re.escape(cls)}\b.{{0,90}}\b(?:constructor|initializer)\b|\b(?:constructor|initializer)\b.{{0,90}}\b{re.escape(cls)}\b", issue, re.I | re.S))
    return False


def fill(prefill, fallback, keys):
    final, names = [], set()
    for vid in (*prefill, *fallback):
        identity = tuple(keys[str(vid)])
        if identity not in names:
            names.add(identity)
            final.append(vid)
        if len(final) == K:
            break
    return final


def execute(ids, prior, issues, out):
    history = {r["iid"]: {"n_func": r["n_func"], "budget": r["per_func_tok"], "kept": [1]} for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in ids}
    hashes = {r["iid"]: r["prompt_sha256"] for r in S153.jsonl(S153.HISTORY / "requests.jsonl")
              if r["iid"] in ids and r["stage"] == "A" and r["status"] == "ok"}
    path = out / "blind" / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        world = tracer = None
        try:
            issue = issues[iid]
            world = S140.P1.P1World(iid, query_mode="single")
            task = S146.task_for_holdout(iid, world, history[iid], hashes[iid], prior[iid], S140.P0.tokenize_text(issue), issue)
            files = list(dict.fromkeys(prior[iid]["s1_10"] + prior[iid]["extra"]))
            tracer = Trace(task, world, files)
            if iid == SAMPLE:
                row = {"self_check": sample_check(tracer, issue)}
            else:
                row = tracer.evaluate(iid, issue)
            S140.append(path, {"iid": iid, "sample_only": iid == SAMPLE, "snapshot_id": world.snapshot_id,
                              "keys": {str(v): [p, member["qname"]] for v, (p, member) in tracer.source.members.items()},
                              "source_prompt_sha256": task["source_prompt_hash"], **row})
        finally:
            if world is not None:
                world.close()
            del world, tracer
            gc.collect()
        peak = max(peak, S153.progress("blind", n, len(ids), iid, started))
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path)})
    print(f"blind elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)


def finalize(ids, issues, out):
    path = out / "blind" / "rows.jsonl"
    assert json.loads(path.with_name("freeze.json").read_text(encoding="utf-8"))["rows_sha256"] == S153.text_hash(path)
    data = S153.indexed(path)
    assert set(data) == set(ids) | {SAMPLE}
    fallback = {r["iid"]: r["arms"]["A"]["picks"] for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in ids}
    dest = out / "final" / "rows.jsonl"
    old = S153.clean_stage(dest, ids)
    for iid in ids:
        row = data[iid]
        keys = row["keys"]
        final = {arm: fill(chosen, fallback[iid], keys) for arm, chosen in row["prefill"].items()}
        offered = set(v for seq in final.values() for v in seq)
        result = {"iid": iid, "final": final, "prefill": row["prefill"],
                  "named_in_issue": sorted(v for v in offered if names_issue(issues[iid], keys[str(v)]))}
        if iid in old:
            assert result == old[iid]
        else:
            S140.append(dest, result)
    S153.freeze_file(dest.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(dest)})
    return data


def score(cohort, data, out):
    path = out / "final" / "rows.jsonl"
    assert json.loads(path.with_name("freeze.json").read_text(encoding="utf-8"))["rows_sha256"] == S153.text_hash(path)
    final = S153.indexed(path)
    groups = {iid: group for group, ids in cohort["strata"].items() for iid in ids}
    gold = S140.S.E.load_gold(set(final))
    rows = []
    for iid in groups:
        row, pred = data[iid], final[iid]
        keys = {int(v): tuple(k) for v, k in row["keys"].items()}
        targets = set(gold[iid]["targets"]) & set(keys.values())
        preds, pre = ({arm: {keys[v] for v in values} for arm, values in pred[field].items()} for field in ("final", "prefill"))
        a, b = (preds[arm] & targets for arm in ("A", "B"))
        gained, lost = b - a, a - b
        named = {keys[v] for v in pred["named_in_issue"]}
        rows.append({"iid": iid, "stratum": groups[iid], "observation": row["observation"], "origins": row["origins"],
                     "mismatch": row["mismatch"], "mismatch_proof": row.get("mismatch_proof"),
                     "owner": keys[row["owner"]] if row["owner"] is not None else None,
                     "unknown": row["unknown"], "prefill": {arm: sorted(v) for arm, v in pre.items()},
                     "final": {arm: list(map(keys.__getitem__, p)) for arm, p in pred["final"].items()},
                     "targets_window": sorted(targets), "A_hit": sorted(a), "B_hit": sorted(b),
                     "B_gained": sorted(gained), "B_lost": sorted(lost),
                     "B_gained_via_selection_unmentioned": sorted(gained & pre["B"] - named),
                     "B_gained_via_fill": sorted(gained - pre["B"]), "B_lost_via_A_fill": sorted(lost - pre["A"])})

    def summarize(items):
        return {"tasks": len(items), "observations": sum(r["observation"] is not None for r in items),
                "bound_sources": sum(any(o["binding"] != "use_site" for o in r["origins"]) for r in items),
                "mismatch": sum(r["mismatch"] is True for r in items), "attributed": sum(r["owner"] is not None for r in items),
                "changed_nomination": sum(r["prefill"]["A"] != r["prefill"]["B"] for r in items),
                "changed_final_set": sum(set(r["final"]["A"]) != set(r["final"]["B"]) for r in items),
                "targets": sum(len(r["targets_window"]) for r in items),
                "A_hit": sum(len(r["A_hit"]) for r in items), "B_hit": sum(len(r["B_hit"]) for r in items),
                **{field: sum(len(r[field]) for r in items) for field in ("B_gained", "B_lost", "B_gained_via_selection_unmentioned",
                                                                     "B_gained_via_fill", "B_lost_via_A_fill")}}

    result = {"experiment": EXPERIMENT, "model_calls": 0, "all": summarize(rows),
              "strata": {arm: summarize([r for r in rows if r["stratum"] == arm]) for arm in cohort["strata"]},
              "self_check": data[SAMPLE]["self_check"]}
    (out / "rows.jsonl").write_text("".join(S142.dump(r) + "\n" for r in rows), encoding="utf-8")
    S143.write_json(out / "summary.json", result)
    print(S142.dump({k: v for k, v in result.items() if k != "self_check"}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    prior = {r["iid"]: {k: r[k] for k in ("s1_10", "extra")} for r in S153.jsonl(S127.SOURCE)}
    issues = S153.load_issues(prior)
    tracked = (Path(__file__).resolve(), DEFINITION, *(ROOT / "scripts" / f for f in (
        "2026-12-01-s3-joint-observation-localization.py", "2026-11-30-s3-decision-dependencies.py",
        "2026-11-30-s3-edit-obstruction.py")))
    S153.freeze_file(out / "rules.json", {"rules_sha256": {p.relative_to(ROOT).as_posix(): S153.text_hash(p) for p in tracked}})
    cohort = freeze_cohort(prior, issues, out)
    ids = [iid for values in cohort["strata"].values() for iid in values]
    print(S142.dump({"strata": {k: len(v) for k, v in cohort["strata"].items()}, "pool": cohort["pool_sizes"]}), flush=True)
    execute([SAMPLE, *ids], prior, issues, out)
    data = finalize(ids, issues, out)
    score(cohort, data, out)


if __name__ == "__main__":
    main()
