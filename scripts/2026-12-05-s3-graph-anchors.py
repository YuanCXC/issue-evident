"""Bind issue clues to three source graphs inside the frozen S3 window."""

from __future__ import annotations

import ast
import re
from collections import defaultdict, deque
from pathlib import PurePosixPath


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef, ast.Lambda, ast.ListComp, ast.DictComp,
          ast.SetComp, ast.GeneratorExp)
ENDPOINTS = (ast.Return, ast.Raise, ast.Assert)
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
DOTTED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b")
CALL = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*(?=\()")
QUOTED = re.compile(r"`([^`\r\n]{1,180})`|['\"]([A-Za-z_]\w{2,})['\"]")
STACK = re.compile(r'''File\s+["']([^"'\n]+\.py)["'],\s+line\s+(\d+),\s+in\s+([.\w]+)''')
ERROR = re.compile(r"\b[A-Z]\w*(?:Error|Exception|Warning)\b")
CONSTANT = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
VAGUE = {"args", "kwargs", "self", "cls", "foo", "bar", "test", "None", "True", "False"}


def expressions(nodes):
    for node in nodes:
        if not isinstance(node, (ast.stmt, *SCOPES, ast.ExceptHandler, ast.match_case)):
            yield node
            yield from expressions(ast.iter_child_nodes(node))


def walk_statements(body, ancestors=()):
    for stmt in body:
        if isinstance(stmt, (*FUNCTIONS, ast.ClassDef)):
            continue
        yield stmt, ancestors
        for _, items in ast.iter_fields(stmt):
            if isinstance(items, list):
                nested = [item for item in items if isinstance(item, ast.stmt)]
                yield from walk_statements(nested, (*ancestors, stmt))
                for item in items:
                    if isinstance(item, (ast.ExceptHandler, ast.match_case)):
                        yield from walk_statements(item.body, (*ancestors, stmt))


def source_range(node):
    # Compound statements contribute the predicate or the header, not their entire suite.
    if isinstance(node, (ast.If, ast.While, ast.For, ast.AsyncFor, ast.Match)):
        part = getattr(node, "test", getattr(node, "iter", getattr(node, "subject", None)))
        return node.lineno, min(node.lineno + 3, part.end_lineno)
    if isinstance(node, (ast.With, ast.AsyncWith, ast.Try, ast.TryStar)):
        return node.lineno, node.lineno
    return node.lineno, min(node.lineno + 3, node.end_lineno)


def params(fn):
    args = fn.args
    return {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs,
                                args.vararg, args.kwarg] if arg is not None}


def names_of(issue):
    quoted = {left or right for left, right in QUOTED.findall(issue)}
    mentions = set(DOTTED.findall(issue)) | {match.strip() for match in CALL.findall(issue)}
    for part in quoted:
        mentions.update(IDENTIFIER.findall(part))
        mentions.update(DOTTED.findall(part))
    names = {name.rsplit(".", 1)[-1] for name in mentions} | set(CONSTANT.findall(issue))
    return mentions, {name for name in names if len(name) >= 3 and name not in VAGUE}


class Flow:
    """A conservative local dependency slice with at most one resolved call edge."""

    def __init__(self, fn):
        self.statements = list(walk_statements(fn.body))
        self.expressions = defaultdict(list)
        self.writers = defaultdict(list)
        self.readers = defaultdict(set)
        for stmt, _ in self.statements:
            for item in expressions(ast.iter_child_nodes(stmt)):
                self.expressions[stmt].append(item)
                if isinstance(item, ast.Name):
                    if isinstance(item.ctx, ast.Store):
                        self.writers[item.id].append(stmt)
                    elif isinstance(item.ctx, ast.Load):
                        self.readers[stmt].add(item.id)
            if isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                self.readers[stmt].add(stmt.target.id)
        self.controls = dict(self.statements)

    def at_line(self, line):
        return min((stmt for stmt, _ in self.statements
                    if stmt.lineno <= line <= stmt.end_lineno),
                   key=lambda stmt: (stmt.end_lineno - stmt.lineno, -stmt.col_offset), default=None)

    def slice(self, seed):
        queue, selected = deque([(seed, 0)]), []
        seen = {seed}
        while queue and len(selected) < 7:
            stmt, depth = queue.popleft()
            selected.append(stmt)
            if depth == 2:
                continue
            prior = list(reversed(self.controls[stmt]))
            for name in sorted(self.readers[stmt]):
                defs = [writer for writer in self.writers[name] if writer.lineno < stmt.lineno]
                prior.extend(reversed(defs[-2:]))
            for node in prior:
                if node not in seen:
                    queue.append((node, depth + 1))
                    seen.add(node)
        return selected


class WindowGraphs:
    def __init__(self, source_index, window, members, original, issue, helpers):
        self.index = source_index
        self.window = window
        self.issue = issue
        self.mentions, self.named = names_of(issue)
        self.words = helpers.words(issue)
        self.issue_names = set(IDENTIFIER.findall(issue))
        self.exceptions = set(ERROR.findall(issue))
        self.original_rank = {helpers.key_of(card): rank for rank, card in enumerate(original)}
        self.file_order = {path: rank for rank, path in enumerate(window)}
        self.lexical = helpers.S174.S147.lexical
        self.binding = helpers.S174.S147.bindings
        self.dotted = helpers.S174.S169.dotted
        self.calls = helpers.Calls(source_index, members, issue)
        self.qualified = defaultdict(list)
        self.functions, self.owner, self.class_members, self.locals = {}, {}, defaultdict(dict), {}
        self.flows = {}
        for path in window:
            self.index.read_file(path)
            tree = self.index.trees.get(path)
            if tree is not None:
                for node in ast.walk(tree):
                    if isinstance(node, ast.ClassDef):
                        for member in node.body:
                            if isinstance(member, FUNCTIONS):
                                self.owner[path, member] = (path, node)
        for key, span in members.items():
            fn = self.index.definition(key, span)
            if fn is None:
                continue
            self.functions[key] = fn
            self.qualified[fn.name].append(key)
            owner = self.owner.get((key[0], fn))
            if owner is not None:
                self.class_members[owner].setdefault(fn.name, []).append(key)

    def rank(self, key):
        return self.original_rank.get(key, 20), self.file_order[key[0]], self.functions[key].lineno, key

    def local_bindings(self, key):
        if key not in self.locals:
            fn = self.functions[key]
            self.locals[key] = self.binding(fn.body), params(fn)
        return self.locals[key]

    def receiver_scope(self, key, expression):
        path = key[0]
        fn = self.functions[key]
        local, arguments = self.local_bindings(key)
        owner = self.owner.get((path, fn))
        chain = self.dotted(expression)
        if not chain:
            return None
        head, _, tail = chain.partition(".")
        pos = fn.args.posonlyargs + fn.args.args
        if owner and pos and head == pos[0].arg and head in {"self", "cls"} and head not in local:
            return path, f"{owner[1].name}@{owner[1].lineno}.{tail}".rstrip(".")
        module = self.index.module_bindings[path].get(head, [])
        if (not tail and head not in arguments and (head not in local or
                any(isinstance(n, ast.Global) for n, _ in local[head]))
                and any(isinstance(n, ast.Name) and alias is None for n, alias in module)):
            return path, head
        return None

    def accesses(self, key, node):
        if isinstance(node, ast.Attribute) and node.attr in self.named:
            scope = self.receiver_scope(key, node.value)
            if scope is not None:
                yield (*scope, node.attr), node.attr, isinstance(node.ctx, (ast.Store, ast.Del))
        elif isinstance(node, ast.Name) and node.id in self.named:
            scope = self.receiver_scope(key, node)
            if scope is not None:
                yield (*scope, ""), node.id, isinstance(node.ctx, (ast.Store, ast.Del))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            value = node.slice.value
            if isinstance(value, str) and value in self.named:
                scope = self.receiver_scope(key, node.value)
                if scope is not None:
                    yield (*scope, f"[{value}]"), value, isinstance(node.ctx, (ast.Store, ast.Del))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args
              and node.func.attr in {"get", "pop", "setdefault"} and isinstance(node.args[0], ast.Constant)):
            value = node.args[0].value
            if isinstance(value, str) and value in self.named:
                scope = self.receiver_scope(key, node.func.value)
                if scope is not None:
                    yield (*scope, f"[{value}]"), value, node.func.attr != "get"

    def read_write(self):
        groups = defaultdict(lambda: defaultdict(list))
        names = {}
        for key, fn in self.functions.items():
            for node in self.lexical(fn.body, skip_comprehensions=True):
                for symbol, mentioned, write in self.accesses(key, node):
                    names[symbol] = mentioned
                    groups[symbol][key].append((write, source_range(node)))
        for symbol, hits in groups.items():
            path, context, field = symbol
            ordered = sorted(hits, key=lambda key: (not any(x[0] for x in hits[key]), self.rank(key)))
            has_write = any(w for refs in hits.values() for w, _ in refs)
            refs = [(key, [span for _, span in sorted(set(hits[key]), key=lambda x: (not x[0], x[1]))][:5])
                    for key in ordered]
            label = f"{PurePosixPath(path).name} {context}{'.' if field and not field.startswith('[') else ''}{field}"
            score = (1 + int(not has_write), -min(len(ordered), 6), self.rank(ordered[0]), names[symbol])
            yield score, label, refs

    def matching_functions(self):
        explicit = defaultdict(list)
        for mention in sorted(self.mentions):
            leaf = mention.rsplit(".", 1)[-1]
            if leaf not in self.named:
                continue
            hits = self.qualified.get(leaf, [])
            if "." in mention:
                qualified = [key for key in hits if (key[1] == mention or
                             ("." in key[1] and mention.endswith("." + key[1])))]
                hits = qualified or hits
            if len(hits) == 1:
                explicit[hits[0]].append(mention)
        return explicit

    def flow(self, key):
        if key not in self.flows:
            self.flows[key] = Flow(self.functions[key])
        return self.flows[key]

    def traced(self):
        for raw, line, name in STACK.findall(self.issue):
            traced = raw.replace("\\", "/")
            files = [p for p in self.window if traced == p or traced.endswith("/" + p)]
            if len(files) != 1:
                continue
            at = int(line)
            hits = [key for key in self.qualified.get(name.rsplit(".", 1)[-1], [])
                    if key[0] == files[0] and self.functions[key].lineno <= at <= self.functions[key].end_lineno]
            if len(hits) == 1:
                key = hits[0]
                stmt = self.flow(key).at_line(at)
                if stmt is not None:
                    yield key, stmt

    def dependency_candidates(self, key, stmt):
        flow = self.flow(key)
        selected = flow.slice(stmt)
        yield key, list(dict.fromkeys(map(source_range, selected)))
        path = key[0]
        fn = self.functions[key]
        owner = self.owner.get((path, fn))
        local, arguments = self.local_bindings(key)
        seen = {key}
        for part in selected:
            for node in flow.expressions[part]:
                if not isinstance(node, ast.Call):
                    continue
                entity, _ = self.calls.target(path, fn, owner[1] if owner else None,
                                              set(local) | arguments, node)
                if entity is None:
                    continue
                candidate = self.index.names.get(entity)
                if candidate not in self.functions or candidate in seen:
                    continue
                seen.add(candidate)
                fn2 = self.functions[candidate]
                outputs = [source_range(s) for s, _ in walk_statements(fn2.body) if isinstance(s, ENDPOINTS)]
                yield candidate, outputs[:3] or [(fn2.lineno, fn2.lineno)]

    def dependencies(self):
        sites = {(key, stmt): 0 for key, stmt in self.traced()}
        exact = self.matching_functions()
        raised = defaultdict(list)
        if self.exceptions:
            for key, fn in self.functions.items():
                for node in self.lexical(fn.body, skip_comprehensions=True):
                    if isinstance(node, ast.Raise) and node.exc is not None:
                        expr = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
                        target = (self.dotted(expr) or "").rsplit(".", 1)[-1]
                        if target in self.exceptions:
                            raised[target].append((key, node))
            for hits in raised.values():
                for key, node in hits:
                    if len(hits) == 1 or key in exact:
                        sites.setdefault((key, node), 1)
        for key in exact:
            endpoints = [stmt for stmt, _ in self.flow(key).statements if isinstance(stmt, ENDPOINTS)]
            path, _ = key
            if endpoints:
                endpoint = min(endpoints, key=lambda s: (
                    -len(self.words & set(w.lower() for w in IDENTIFIER.findall(
                        self.index.lines[path][s.lineno - 1]))),
                    not isinstance(s, ast.Return), s.lineno, s.col_offset))
                sites.setdefault((key, endpoint), 2)
        for (key, stmt), priority in sites.items():
            path, name = key
            node = type(stmt).__name__.lower()
            cue = ("trace", "error", "named function")[priority]
            label = f"{cue} {PurePosixPath(path).name}:{stmt.lineno} {name} {node}"
            refs = list(self.dependency_candidates(key, stmt))
            yield (priority, -min(len(refs), 6), self.rank(key), stmt.lineno, stmt.col_offset), label, refs

    def class_edges(self):
        parents = defaultdict(set)
        for path in self.window:
            tree = self.index.trees.get(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                for base in node.bases:
                    entity = self.index.entity(path, self.dotted(base) or "")
                    if entity and isinstance(entity[1], ast.ClassDef):
                        parents[path, node].add(entity)
                        parents[entity].add((path, node))
        return parents

    def overrides(self):
        hits = [(key, self.owner.get((key[0], fn)), fn) for key, fn in self.functions.items()
                if fn.name in self.named]
        roots = [(key, cls, fn) for key, cls, fn in hits if cls is not None and (
            key[1] in self.mentions or cls[1].name in self.issue_names or len(self.qualified[fn.name]) == 1)]
        if not roots:
            return
        edges = self.class_edges()
        for key, owner, fn in roots:
            queue, seen = deque([(owner, 0)]), {owner}
            family = []
            while queue:
                cls, distance = queue.popleft()
                family.extend((distance, candidate) for candidate in self.class_members[cls].get(fn.name, []))
                if distance < 2:
                    for parent in sorted(edges[cls] - seen, key=lambda c: (c[0], c[1].lineno)):
                        queue.append((parent, distance + 1))
                        seen.add(parent)
            if len(family) < 2:
                continue
            refs = []
            for _, candidate in sorted(family, key=lambda item: (item[0], self.rank(item[1]))):
                impl = self.functions[candidate]
                body = [stmt for stmt in impl.body if not (isinstance(stmt, ast.Expr)
                        and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))]
                refs.append((candidate, [(impl.lineno, impl.lineno), *map(source_range, body[:2])]))
            label = f"{PurePosixPath(key[0]).name} {key[1]} and related overrides"
            yield (int(key[1] not in self.mentions), -min(len(family), 6), self.rank(key)), label, refs

    def options(self, per_graph, per_anchor):
        menu = []
        for graph, generator in (("R", self.read_write), ("D", self.dependencies), ("H", self.overrides)):
            seen = set()
            for priority, label, candidates in sorted(generator(), key=lambda row: row[0]):
                candidates = candidates[:per_anchor]
                fingerprint = tuple(sorted((key, tuple(refs)) for key, refs in candidates))
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                menu.append({"id": graph + str(len(seen)), "label": label[:150],
                             "candidates": candidates, "priority": priority[:2]})
                if len(seen) == per_graph:
                    break
        return sorted(menu, key=lambda option: (*option["priority"], option["id"][1:], option["id"][0]))
