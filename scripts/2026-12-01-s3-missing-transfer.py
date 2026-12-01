"""Freeze static handoff nominations before reading historical ranks or targets."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import re
import time
import warnings
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s155", ROOT / "scripts/2026-12-01-s3-behavior-difference.py")
S155 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S155)
S154, S153, S147, S146, S140 = S155.S154, S155.S153, S155.S147, S155.S146, S155.S140
memguard = S155.memguard
EXPERIMENT = "156-s3-missing-transfer"
RUN_155 = S154.S142.RUNS / "155-s3-behavior-difference/20261201T190000-blind"
WORD = r"[A-Za-z_]\w*"
CALL_NAME = rf"{WORD}(?:\.{WORD})*"
REQUESTS = [re.compile(pattern, re.I) for pattern in (
    rf"\b(?:add|pass|send|forward|propagate|provide|supply)\s+(?:the\s+)?[`']?(?P<field>{WORD})[`']?"
    rf"(?:\s+(?:argument|parameter|keyword|field|attribute|option|value))?\s+(?:to|into)\s+[`']?"
    rf"(?P<call>{CALL_NAME})\s*\(",
    rf"\b[`']?(?P<field>{WORD})[`']?(?:\s+(?:argument|parameter|keyword|field|attribute|option))?\s+"
    rf"(?:should|must|needs to)\s+be\s+(?:passed|sent|forwarded|propagated|supplied)\s+"
    rf"(?:to|into)\s+[`']?(?P<call>{CALL_NAME})\s*\(",
    rf"\b[`']?(?P<call>{CALL_NAME})\s*\([^\n)]*\)[`']?\s+(?:should|must|needs to)\s+"
    rf"(?:receive|be passed|be given)\s+(?:the\s+)?[`']?(?P<field>{WORD})\b",
)]
PARTIAL_ERROR = re.compile(r"AttributeError:\s+['\"](?:functools\.)?partial['\"] object has no attribute ['\"](\w+)['\"]")
REGISTRATION = re.compile(rf"@(?P<api>{CALL_NAME})\(\s*(?P<callback>{WORD})\s*\)")
METADATA = {"__name__", "__qualname__", "__annotations__"}


def name(node):
    return S146.dotted_name(node)


def lexical(nodes):
    return S147.lexical(nodes, skip_comprehensions=True)


def assignment(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        return name(node.targets[0]), node.value
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return name(node.target), node.value
    return None, None


def scope(fn):
    return set(S147.bindings(fn.body)) | {node.arg for node in ast.walk(fn.args) if isinstance(node, ast.arg)}


def positionals(fn):
    return [p.arg for p in (*fn.args.posonlyargs, *fn.args.args)]


def keyword_position(fn, field):
    if field in {p.arg for p in fn.args.kwonlyargs}:
        return -1
    return next((i for i, arg in enumerate(positionals(fn))
                 if arg == field and i >= len(fn.args.posonlyargs)), None)


def explicit_requests(issue):
    seen = set()
    for line in issue.splitlines():
        for pattern in REQUESTS:
            for hit in pattern.finditer(line):
                key = (hit["call"], hit["field"])
                if key not in seen:
                    seen.add(key)
                    yield *key, line.strip()


def callback_requests(issue):
    for error in PARTIAL_ERROR.finditer(issue):
        field = error[1]
        if field not in METADATA:
            continue
        for reg in REGISTRATION.finditer(issue):
            definitions = list(re.finditer(rf"(?m)^\s*def {re.escape(reg['callback'])}\(\s*({WORD})\s*[,)]", issue))
            if len(definitions) != 1:
                continue
            read = re.search(rf"\b{definitions[0][1]}\.{re.escape(field)}\b", issue[definitions[0].end():reg.start()])
            if read is not None:
                start = definitions[0].end() + read.start()
                end = issue.find("\n", start)
                yield reg["api"], field, [reg[0], issue[issue.rfind("\n", 0, start)+1:end].strip(), error[0]]


class Locator:
    def __init__(self, world, files):
        self.files = files
        content = {path: world.content[path] for path in files}
        blocks = []
        i = 0
        for path in files:
            members = []
            for unit in sorted(world.units_by_path.get(path, ()), key=lambda u: (u["start_line"], u["end_line"], u["qualified_name"])):
                i += 1
                members.append({"id": i, "qname": unit["qualified_name"], "start": unit["start_line"], "end": unit["end_line"]})
            blocks.append({"path": path, "members": members})
        self.calls = S147.Calls({"blocks": blocks}, content)
        self.source = self.calls.source
        self.classes = {(path, node): cls for path, tree in self.source.trees.items() if tree is not None
                        for cls in tree.body if isinstance(cls, ast.ClassDef)
                        for node in cls.body if isinstance(node, S146.TYPES)}
        self.fn_calls = {i: [c for c in lexical(fn.body) if isinstance(c, ast.Call)]
                         for i, fn in self.source.nodes.items() if fn is not None}
        self.graph = {}

    def module_path(self, module):
        paths = self.calls.modules.get(module, ())
        return paths[0] if len(paths) == 1 else None

    def declaration(self, path, expression, seen=()):
        """Resolve only unique module definitions, imports and simple aliases."""
        if not expression or path not in self.calls.module_bindings or (path, expression) in seen:
            return None
        names = self.calls.module_bindings[path]
        first, _, tail = expression.partition(".")
        if "*" in names or len(names.get(first, ())) != 1:
            return None
        token, alias = names[first][0]
        tree = self.source.trees[path]
        if alias is not None and token in tree.body:
            imported = S146.expand(expression, S146.import_bindings([token]))
            if not imported:
                return None
            module, _, symbol = imported.rpartition(".")
            return self.declaration(self.module_path(module), symbol, (*seen, (path, expression)))
        if tail:
            return None
        if token in tree.body and isinstance(token, (ast.ClassDef, *S146.TYPES)):
            return path, token
        for stmt in tree.body:
            target, value = assignment(stmt)
            if target == first:
                return self.declaration(path, name(value), (*seen, (path, expression)))
        return None

    def class_member(self, path, cls, member, seen=()):
        if (path, cls.name) in seen or cls.keywords or cls.decorator_list or len(cls.bases) > 1:
            return None
        found = S147.bindings(cls.body).get(member, ())
        if len(found) == 1:
            node, alias = found[0]
            if alias is None and node in cls.body:
                return path, node
            for stmt in cls.body:
                if assignment(stmt)[0] == member:
                    return path, stmt
            return None
        if found or not cls.bases:
            return None
        base = self.declaration(path, name(cls.bases[0]))
        if base and isinstance(base[1], ast.ClassDef):
            return self.class_member(*base, member, (*seen, (path, cls.name)))
        return None

    def default_factory(self, path, cls, field):
        member = self.class_member(path, cls, field)
        if member is None:
            return None
        # A visible instance assignment supersedes the class default.
        for method in cls.body:
            if isinstance(method, S146.TYPES) and positionals(method):
                attr = positionals(method)[0] + "." + field
                if any(isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del))
                       and name(n) == attr for n in lexical(method.body)):
                    return None
        declaration_path, stmt = member
        target, value = assignment(stmt)
        if target == field:
            resolved = self.declaration(declaration_path, name(value))
            if resolved and isinstance(resolved[1], ast.ClassDef):
                return resolved, self.line(declaration_path, stmt)
        return None

    def line(self, path, node, owner=None):
        row = {"path": path, "line": node.lineno, "end_line": node.end_lineno,
               "source": ast.get_source_segment(self.source.source[path], node)}
        if owner is not None:
            row["function"] = self.source.members[owner][1]["qname"]
        return row

    def point(self, vid):
        path, m = self.source.members[vid]
        return [path, m["qname"]]

    def signature(self, vid):
        path, node = self.source.members[vid][0], self.source.nodes[vid]
        return self.line(path, node.args, vid) if hasattr(node.args, "lineno") else {
            "path": path, "function": self.point(vid)[1], "line": node.lineno,
            "signature": ast.unparse(node.args)}

    def call_target(self, vid, call):
        path, fn = self.source.members[vid][0], self.source.nodes[vid]
        symbol = name(call.func)
        if not symbol:
            return None
        key = (vid, call)
        if key not in self.graph:
            self.graph[key] = self.calls.resolve(path, symbol, scope(fn))
        direct = self.graph[key]
        if direct is not None:
            return direct, False, []
        if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
            return None
        obj = call.func.value.id
        cls = self.classes.get((path, fn))
        if cls and positionals(fn) and obj == positionals(fn)[0] and obj not in S147.bindings(fn.body):
            found = self.class_member(path, cls, call.func.attr)
            return self.method_target(found, [])
        writes = S147.bindings(fn.body).get(obj, ())
        if len(writes) != 1:
            return None
        bindings = [stmt for stmt in fn.body if assignment(stmt)[0] == obj and stmt.end_lineno < call.lineno]
        if len(bindings) != 1:
            return None
        stmt = bindings[0]
        _, value = assignment(stmt)
        if not isinstance(value, ast.Call):
            return None
        factory_name = name(value.func)
        if not factory_name:
            return None
        evidence = [self.line(path, stmt, vid)]
        head, _, attr = factory_name.partition(".")
        if cls and positionals(fn) and head == positionals(fn)[0] and attr and "." not in attr:
            default = self.default_factory(path, cls, attr)
            if default is None:
                return None
            instance, proof = default
            evidence.append(proof)
        elif head not in scope(fn):
            instance = self.declaration(path, factory_name)
        else:
            return None
        if instance and isinstance(instance[1], ast.ClassDef):
            return self.method_target(self.class_member(*instance, call.func.attr), evidence)
        return None

    def method_target(self, match, evidence):
        if match and isinstance(match[1], S146.TYPES) and not match[1].decorator_list:
            found = self.calls.ids.get(match)
            if found is not None:
                return found, True, evidence
        return None

    def dict_keys(self, vid, value, before):
        fn = self.source.nodes[vid]
        path = self.source.members[vid][0]
        proof, bound = [], []
        if isinstance(value, ast.Name):
            writes = S147.bindings(fn.body).get(value.id, ())
            assignments = [stmt for stmt in fn.body if assignment(stmt)[0] == value.id and stmt.end_lineno < before]
            if len(writes) != 1 or len(assignments) != 1:
                return None
            stmt = assignments[0]
            if any(isinstance(n, ast.Name) and n.id == value.id and isinstance(n.ctx, ast.Load)
                   and stmt.end_lineno < n.lineno < before for n in lexical(fn.body)):
                return None
            proof.append(self.line(path, stmt, vid))
            value = assignment(stmt)[1]
        if isinstance(value, ast.Call):
            resolved = self.call_target(vid, value)
            if not resolved:
                return None
            receiver, _, locations = resolved
            target = self.source.nodes[receiver]
            body = [stmt for stmt in target.body if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))]
            if len(body) != 1 or not isinstance(body[0], ast.Return):
                return None
            proof.extend([*locations, self.line(self.point(receiver)[0], body[0], receiver)])
            bound.append(receiver)
            value = body[0].value
        if not isinstance(value, ast.Dict) or not all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in value.keys):
            return None
        return {k.value for k in value.keys}, proof, bound

    def field_transfer(self, request, issue_lines, unknown):
        expected_call, field, quote = request
        leaf = expected_call.rsplit(".", 1)[-1]
        for vid, calls in self.fn_calls.items():
            path, fn = self.source.members[vid][0], self.source.nodes[vid]
            if S140.P0._is_test_path(path):
                continue
            for call in calls:
                called = name(call.func)
                if not called or called.rsplit(".", 1)[-1] != leaf:
                    continue
                target = self.call_target(vid, call)
                if target is None:
                    unknown["receiver_unbound"] += 1
                    continue
                receiver, method, proof = target
                if "." in expected_call and called != expected_call and not self.point(receiver)[1].endswith(expected_call):
                    continue
                receiver_fn = self.source.nodes[receiver]
                refs = [vid, receiver]
                interface = {"issue_quotes": [quote], "field": field, "receiver": self.signature(receiver),
                             "handoff": self.line(path, call, vid), "binding": proof}
                field_position = keyword_position(receiver_fn, field)
                if field_position is not None:
                    expanded = [self.dict_keys(vid, kw.value, call.lineno) for kw in call.keywords if kw.arg is None]
                    if any(x is None for x in expanded) or any(isinstance(arg, ast.Starred) for arg in call.args):
                        unknown["argument_expansion_unbound"] += 1
                        continue
                    for keys, binding, extra in expanded:
                        # An override named by the issue invalidates the constant-method assumption.
                        if any(re.search(rf"\bdef\s+{re.escape(self.source.nodes[i].name)}\s*\(", issue_lines) for i in extra):
                            break
                        proof += binding
                        refs.extend(extra)
                    else:
                        if field not in {kw.arg for kw in call.keywords} and all(field not in keys for keys, _, _ in expanded):
                            if field_position == -1 or field_position >= len(call.args) + method:
                                interface.update(kind="missing_field", handoff_id=vid,
                                                 interfaces=[self.point(i) for i in dict.fromkeys(refs)])
                                yield interface
                                continue
                wrong = self.wrong_object(vid, fn, call, receiver, method, field)
                if wrong:
                    interface.update(kind="different_object", handoff_id=vid, object_evidence=wrong,
                                     interfaces=[self.point(i) for i in refs])
                    yield interface
                else:
                    unknown["no_confirmed_missing_transfer"] += 1

    def wrong_object(self, vid, fn, call, receiver, method, field):
        path = self.point(vid)[0]
        if any(kw.arg is None for kw in call.keywords) or any(isinstance(arg, ast.Starred) for arg in call.args):
            return None
        receiving = self.source.nodes[receiver]
        parameters = positionals(receiving)[int(method):]
        args = dict(zip(parameters, call.args)) | {kw.arg: kw.value for kw in call.keywords}
        for stmt in S147.child_statement_lists(fn):
            for i, handoff in enumerate(stmt):
                if i < 3 or not isinstance(handoff, (ast.Expr, ast.Return)) or handoff.value is not call:
                    continue
                first, second, write = stmt[i-3:i]
                left, make_left = assignment(first)
                right, make_right = assignment(second)
                written, _ = assignment(write)
                if not left or not right or left == right or written not in {f"{left}.{field}", f"{right}.{field}"}:
                    continue
                if not all(isinstance(v, ast.Call) and not v.args and not v.keywords for v in (make_left, make_right)):
                    continue
                types = [self.declaration(path, name(v.func)) for v in (make_left, make_right)]
                if not all(t and isinstance(t[1], ast.ClassDef) and not (t[1].bases or t[1].keywords or t[1].decorator_list)
                           and all(isinstance(n, ast.Pass) for n in t[1].body) for t in types):
                    continue
                sent = right if written.startswith(left + ".") else left
                for parameter, value in args.items():
                    reads = [n for n in lexical(receiving.body) if isinstance(n, ast.Attribute)
                             and isinstance(n.ctx, ast.Load) and name(n) == f"{parameter}.{field}"]
                    if name(value) == sent and reads:
                        return [self.line(path, n, vid) for n in (first, second, write)] + [
                            self.line(self.point(receiver)[0], reads[0], receiver)]
        return None

    def imported_as(self, path, expression, local):
        if expression and expression.split(".")[0] not in local:
            return S146.expand(expression, S146.import_bindings(self.source.trees[path].body))
        return None

    def returned_function(self, fn):
        if not fn.body or not isinstance(fn.body[-1], ast.Return):
            return None
        returned = name(fn.body[-1].value)
        local = S147.bindings(fn.body)
        return next((n for n in fn.body if isinstance(n, S146.TYPES) and n.name == returned
                     and not n.decorator_list and len(local[n.name]) == 1), None)

    def callback_transfer(self, api_name, field, quotes, unknown):
        api = self.source.named(api_name)
        fn = self.source.nodes.get(api)
        if fn is None or not positionals(fn):
            unknown["callback_api_unbound"] += 1
            return
        root = self.point(api)[0]
        register = self.returned_function(fn)
        if register is None or not positionals(register):
            unknown["callback_registration_unbound"] += 1
            return
        incoming, decorated = positionals(fn)[0], positionals(register)[0]
        if incoming in S147.bindings(fn.body) or decorated in S147.bindings(register.body):
            return
        for stmt in lexical(register.body):
            if not isinstance(stmt, ast.Return) or not isinstance(stmt.value, ast.Call):
                continue
            invoke = stmt.value
            if invoke.keywords or [name(arg) for arg in invoke.args] != [incoming, decorated]:
                continue
            symbol = name(invoke.func)
            local = scope(fn) | scope(register)
            helper = self.calls.resolve(root, symbol, local) if symbol else None
            if helper is None:
                continue
            path, adapt = self.point(helper)[0], self.source.nodes[helper]
            handler = self.returned_function(adapt)
            if handler is None or len(positionals(adapt)) < 2:
                continue
            callbacks, original = positionals(adapt)[:2]
            wrapper = self.calls.ids.get((path, handler))
            if wrapper is None or original in S147.bindings(adapt.body) or original in scope(handler):
                continue
            copy = [s.value for s in adapt.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
                    and handler.end_lineno < s.lineno < adapt.body[-1].lineno and not s.value.keywords
                    and [name(arg) for arg in s.value.args] == [handler.name, original]
                    and self.imported_as(path, name(s.value.func), scope(adapt)) == "functools.update_wrapper"]
            normalized = self.callback_collection(adapt, callbacks)
            if len(copy) != 1 or normalized is None:
                continue
            for idx, stmt in enumerate(handler.body[:-1]):
                bound, value = assignment(stmt)
                loop = handler.body[idx + 1]
                if not bound or not isinstance(value, ast.Call) or not isinstance(loop, ast.For) or name(loop.iter) != callbacks:
                    continue
                if self.imported_as(path, name(value.func), scope(handler) | scope(adapt)) != "functools.partial":
                    continue
                if len(value.args) != 1 or value.keywords or not isinstance(value.args[0], ast.Call):
                    continue
                binding = value.args[0]
                if name(binding.func) != f"{original}.__get__" or not positionals(handler) or not binding.args or name(binding.args[0]) != positionals(handler)[0]:
                    continue
                if len(loop.body) != 1 or not isinstance(loop.body[0], ast.Assign):
                    continue
                replaced, handoff = assignment(loop.body[0])
                if (replaced != bound or not isinstance(handoff, ast.Call) or handoff.keywords
                        or name(handoff.func) != name(loop.target) or [name(a) for a in handoff.args] != [bound]
                        or callbacks in scope(handler)):
                    continue
                register_id = self.calls.ids.get((root, register))
                records = [api, helper, wrapper] + ([register_id] if register_id is not None else [])
                yield {"kind": "different_object", "field": field, "issue_quotes": quotes,
                       "receiver": {"kind": "issue_callback", "registration": quotes[0], "attribute_read": quotes[1]},
                       "binding": [self.line(root, invoke, register_id), self.line(path, normalized, helper)],
                       "object_evidence": [self.line(path, copy[0], helper), self.line(path, stmt, wrapper)],
                       "handoff": self.line(path, handoff, wrapper), "handoff_id": wrapper,
                       "interfaces": [self.point(i) for i in records if not S140.P0._is_test_path(self.point(i)[0])]}
                return
        unknown["callback_object_flow_unbound"] += 1

    @staticmethod
    def callback_collection(fn, callbacks):
        for stmt in fn.body:
            if not isinstance(stmt, ast.If) or len(stmt.orelse) != 1 or not isinstance(stmt.test, ast.Call):
                continue
            call = stmt.test
            assigned, value = assignment(stmt.orelse[0])
            if (name(call.func) == "hasattr" and len(call.args) == 2 and not call.keywords
                    and name(call.args[0]) == callbacks and isinstance(call.args[1], ast.Constant)
                    and call.args[1].value == "__iter__" and assigned == callbacks and isinstance(value, ast.List)
                    and [name(n) for n in value.elts] == [callbacks]
                    and all(stmt.lineno <= n.lineno <= stmt.end_lineno for n, _ in S147.bindings(fn.body)[callbacks])):
                return stmt
        return None

    def evaluate(self, issue):
        requests = list(explicit_requests(issue))
        callbacks = list(callback_requests(issue))
        unknown = Counter()
        if not (requests or callbacks):
            unknown["no_explicit_transfer_observation"] += 1
        findings = [item for request in requests for item in self.field_transfer(request, issue, unknown)]
        for api, field, quotes in callbacks:
            findings.extend(self.callback_transfer(api, field, quotes, unknown))
        locations = {(r["handoff_id"], r["handoff"]["line"], r["handoff"]["end_line"]) for r in findings}
        sources = {tuple(self.point(i)): self.source.members[i][1]["start"] for i in self.source.members}
        common = sorted({tuple(interface) for item in findings for interface in item["interfaces"] if tuple(interface) in sources
                         and not S140.P0._is_test_path(interface[0])}, key=lambda r: (self.files.index(r[0]), sources[r], r[1]))
        if len(locations) > 1:
            unknown["multiple_handoff_locations"] += 1
        a = b = None
        if len(locations) == 1:
            b = self.point(next(iter(locations))[0])
            a = common[0]
        return {"explicit_requests": len(requests), "callback_requests": len(callbacks), "common_interfaces": common,
                "a": a, "b": b, "evidence": findings, "unknown": dict(unknown)}


def freeze_cohort(out, windows, issues):
    previous = S155.read(RUN_155 / "sample.json")
    dev = previous["ids"]
    exclusions = set(previous["exclusions"]) | set(dev)
    formal = sorted(iid for iid in windows if iid not in exclusions and not S154.STACK.search(issues[iid]))
    if len(dev) != 24 or len(formal) != 188 or set(dev) & set(formal):
        raise ValueError("Unexpected split of the frozen no-trace pool")
    manifest = {"development": dev, "formal": formal, "exclusions": previous["exclusions"],
                "issue_sha256": {iid: S146.sha(issues[iid]) for iid in sorted([*dev, *formal])},
                "window_sha256": {iid: S146.sha(json.dumps(windows[iid])) for iid in sorted([*dev, *formal])}}
    S153.freeze_file(out / "sample.json", manifest)
    return manifest


def identity_rules(out):
    dependencies = [Path(__file__).resolve(), ROOT / "experiments" / EXPERIMENT / "README.md",
                    ROOT / "scripts/2026-11-30-s3-edit-obstruction.py",
                    ROOT / "scripts/2026-11-30-s3-decision-dependencies.py",
                    ROOT / "scripts/2026-12-01-s3-value-use-requirements.py",
                    ROOT / "scripts/2026-12-01-s3-behavior-difference.py"]
    S153.freeze_file(out / "rules.json", {"sha256": {p.relative_to(ROOT).as_posix(): S153.text_hash(p) for p in dependencies}})


def select(phase, out, ids, windows, issues):
    path = out / phase / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        world = locator = None
        try:
            assert len(windows[iid]) == 15
            world = S140.P1.P1World(iid, query_mode="single")
            locator = Locator(world, windows[iid])
            row = locator.evaluate(issues[iid])
            S140.append(path, {"iid": iid, "snapshot_id": world.snapshot_id, "files": windows[iid],
                              "source_sha256": {p: S146.sha(world.content[p]) for p in windows[iid]}, **row})
        finally:
            if world is not None:
                world.close()
            del world, locator
            gc.collect()
        S153.progress(phase, n, len(ids), iid, started)
    rows = S153.clean_stage(path, ids)
    assert set(rows) == set(ids)
    found = [row for row in rows.values() if row["b"] is not None]
    repositories = Counter(iid.split("__")[0] for iid in ids)
    positives = Counter(row["iid"].split("__")[0] for row in found)
    summary = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "confirmable": len(found),
               "confirmed_cases": [{k: r[k] for k in ("iid", "a", "b")} for r in found],
               "selection_changes": sum(r["a"] != r["b"] for r in found),
               "issues_with_observation": sum(r["explicit_requests"] > 0 or r["callback_requests"] > 0 for r in rows.values()),
               "evidence_kinds": dict(Counter(v["kind"] for r in found for v in r["evidence"])),
               "by_repo": {p: {"tasks": c, "confirmable": positives[p]} for p, c in sorted(repositories.items())},
               "unknown": dict(sum((Counter(r["unknown"]) for r in rows.values()), Counter()))}
    S153.freeze_file(path.with_name("freeze.json"), summary)
    print(S154.S142.dump(summary), flush=True)


def prepend(picks, nomination):
    return picks if nomination is None or nomination in picks else [nomination, *picks][:10]


def rebind_127(iid, issue, files, old, prompt_hash):
    world = None
    try:
        world = S140.P1.P1World(iid, query_mode="single")
        original = {"n_func": old["n_func"], "budget": old["per_func_tok"], "kept": old["arms"]["A"]["picks"]}
        task = S146.task_for_holdout(iid, world, original, prompt_hash,
                    {"s1_10": files[:10], "extra": files[10:]}, S140.P0.tokenize_text(issue), issue)
        keys = {m["id"]: (b["path"], m["qname"]) for b in task["blocks"] for m in b["members"]}
        return set(keys.values()), [keys[v] for v in original["kept"][:10]]
    finally:
        if world is not None:
            world.close()
        del world
        gc.collect()


def score(out, ids, issues):
    source = out / "formal/rows.jsonl"
    data = S153.clean_stage(source, ids)
    freeze = S155.read(source.with_name("freeze.json"))
    assert set(data) == set(ids) and freeze["rows_sha256"] == S153.text_hash(source)
    history = {r["iid"]: r for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in data}
    affected = {iid for iid in ids if data[iid]["b"] is not None}
    hashes = {r["iid"]: r["prompt_sha256"] for r in S153.jsonl(S153.HISTORY / "requests.jsonl")
              if r["iid"] in affected and r["stage"] == "A" and r["status"] == "ok"}
    labels = S140.S.E.load_gold(set(ids))
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        row = data[iid]
        old = history[iid]
        raw_hits = old["arms"]["A"]["hits"]["10"]
        nominations = {arm: tuple(row[arm]) if row[arm] is not None else None for arm in ("a", "b")}
        counts = dict.fromkeys(("a", "b", "original"), raw_hits)
        deltas = {ref: {k: [] for k in ("gain", "loss", "gain_unmentioned")} for ref in ("a", "original")}
        outputs = None
        if iid in affected:
            candidates, picks = rebind_127(iid, issues[iid], row["files"], old, hashes[iid])
            assert all(p in candidates for p in nominations.values()), (iid, nominations)
            outputs = {arm: prepend(picks, p) for arm, p in nominations.items()}
            outputs["original"] = picks
            gold = set(labels[iid]["targets"])
            hits = {arm: set(output) & gold for arm, output in outputs.items()}
            assert len(hits["original"]) == raw_hits
            counts = {arm: len(h) for arm, h in hits.items()}
            for ref in deltas:
                gain = hits["b"] - hits[ref]
                deltas[ref] = {"gain": sorted(gain), "loss": sorted(hits[ref] - hits["b"]),
                               "gain_unmentioned": sorted(k for k in gain if not S154.names_issue(issues[iid], k))}
        S140.append(path, {"iid": iid, "confirmable": iid in affected, "nominations": nominations,
                          "outputs": outputs, "hits": counts, "B_vs": deltas})
        S153.progress("score", n, len(ids), iid, started)
    rows = list(S153.jsonl(path))
    contrasts = {ref: {k: sum(len(r["B_vs"][ref][k]) for r in rows) for k in ("gain", "loss", "gain_unmentioned")}
                 for ref in ("a", "original")}
    for contrast in contrasts.values():
        contrast["net"] = contrast["gain"] - contrast["loss"]
    gates = {"net_B_vs_A_positive": contrasts["a"]["net"] > 0,
             "net_B_vs_127_positive": contrasts["original"]["net"] > 0,
             "unmentioned_gain_cases": [r["iid"] for r in rows if any(delta["gain_unmentioned"] for delta in r["B_vs"].values())],
             "independent_review": "pending" if any(contrast["gain_unmentioned"] for contrast in contrasts.values()) else "no_candidate"}
    summary = {"tasks": len(rows), "confirmable": len(affected), "model_calls": 0, "issue_executions": 0,
               "hits_all": {arm: sum(r["hits"][arm] for r in rows) for arm in ("a", "b", "original")},
               "hits_confirmable": {arm: sum(r["hits"][arm] for r in rows if r["confirmable"]) for arm in ("a", "b", "original")},
               "B_vs": contrasts, "gates": gates}
    S153.freeze_file(out / "summary.json", summary)
    print(S154.S142.dump(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("development", "formal", "score"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    args.outdir.mkdir(parents=True, exist_ok=True)
    windows = S155.original_windows()
    issues = S153.load_issues(windows)
    cohort = freeze_cohort(args.outdir, windows, issues)
    if args.phase != "development":
        identity_rules(args.outdir)
    if args.phase == "score":
        score(args.outdir, cohort["formal"], issues)
    else:
        select(args.phase, args.outdir, cohort[args.phase], windows, issues)


if __name__ == "__main__":
    main()
