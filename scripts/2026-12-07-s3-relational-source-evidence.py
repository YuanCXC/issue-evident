"""Find source evidence for ordered, model-written code checks."""
from __future__ import annotations

import ast
from collections import defaultdict
from typing import NamedTuple


class Witness(NamedTuple):
    kind: str
    first: ast.AST
    second: ast.AST
    subjects: frozenset[str]
    branch: str = ""


SCOPE = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
ACTION = (ast.Return, ast.Raise, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)
CONTROL = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.Match, ast.With, ast.AsyncWith)


def lexical(node):
    pending = [node]
    while pending:
        current = pending.pop()
        if isinstance(current, SCOPE):
            continue
        yield current
        pending.extend(reversed(list(ast.iter_child_nodes(current))))


def name_of(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        root = name_of(node.value)
        if root:
            return root + "." + node.attr
    return ""


def reads(node):
    return frozenset(
        name_of(part) for part in lexical(node)
        if isinstance(part, (ast.Name, ast.Attribute)) and isinstance(part.ctx, ast.Load) and name_of(part)
    )


def statement_blocks(statements):
    pending = [statements]
    while pending:
        block = pending.pop()
        yield block
        for stmt in block:
            if isinstance(stmt, SCOPE):
                continue
            for field in ("body", "orelse", "finalbody"):
                nested = getattr(stmt, field, None)
                if isinstance(nested, list) and nested and isinstance(nested[0], ast.stmt):
                    pending.append(nested)
            pending.extend(handler.body for handler in getattr(stmt, "handlers", ()))
            pending.extend(case.body for case in getattr(stmt, "cases", ()))


def assignment(stmt):
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        return stmt.targets[0].id, stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
        return stmt.target.id, stmt.value
    return None


def effects(stmt):
    if isinstance(stmt, ACTION) and not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
        return stmt
    return None


def collect(function):
    """Keep local, syntactically explicit relationships and their source positions."""
    result = []
    for block in statement_blocks(function.body):
        bindings = {}
        for stmt in block:
            if isinstance(stmt, SCOPE):
                bindings.pop(getattr(stmt, "name", ""), None)
                continue
            if isinstance(stmt, ast.If):
                subject = reads(stmt.test)
                for branch, children in (("then", stmt.body), ("else", stmt.orelse)):
                    for child in children:
                        action = effects(child)
                        if action is not None:
                            result.append(Witness("guard", stmt.test, action, subject | reads(action), branch))
            if isinstance(stmt, CONTROL):
                bindings.clear()
                continue
            if isinstance(stmt, ACTION):
                for name in sorted(reads(stmt) & bindings.keys()):
                    result.append(Witness("flow", bindings[name], stmt, frozenset({name})))
                for call in lexical(stmt):
                    if not isinstance(call, ast.Call):
                        continue
                    for argument in call.args:
                        result.append(Witness("handoff", argument, call.func, reads(argument)))
                    for kw in call.keywords:
                        names = reads(kw.value)
                        if kw.arg is not None:
                            names = names | {kw.arg}
                        result.append(Witness("handoff", kw, call.func, names))
            for node in lexical(stmt):
                if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    bindings.pop(node.id, None)
            if bound := assignment(stmt):
                bindings[bound[0]] = stmt
            elif not isinstance(stmt, ACTION):
                bindings.clear()
    return result


class SourceEvidence:
    def __init__(self, case, contents, definitions, tokenize):
        self.contents = {path: text.splitlines() for path, text in contents.items()}
        self.definitions = {path: definitions(text) for path, text in contents.items()}
        self.tokenize = tokenize
        self.cards = {}
        self.facts = defaultdict(tuple)
        for card in case["library"][:len(case["bound"])]:
            key = tuple(card["key"])
            path, name = key
            if path not in self.definitions:
                continue
            source_lines = card["source_lines"]
            matches = [fn for fn in self.definitions[path].get(name, ())
                       if fn.lineno <= min(source_lines) and max(source_lines) <= fn.end_lineno]
            if len(matches) != 1:
                continue
            self.cards[key] = card
            facts = []
            for witness in collect(matches[0]):
                left = frozenset(tokenize(ast.unparse(witness.first)))
                right = frozenset(tokenize(ast.unparse(witness.second)))
                subjects = set(witness.subjects)
                subjects.update(value.rsplit(".", 1)[-1] for value in witness.subjects)
                facts.append((witness, left, right, frozenset(subjects)))
            self.facts[key] = tuple(facts)

    def excerpt(self, key, witness, left, right):
        card = self.cards[key]
        lines = self.contents[key[0]]
        selected = set()
        for node, matched in [(witness.first, left), (witness.second, right)]:
            at = range(node.lineno, node.end_lineno + 1)
            selected.add(node.lineno)
            selected.add(max(at, key=lambda ln: (len(set(self.tokenize(lines[ln - 1])) & matched), -ln)))
        rows = [(n, lines[n - 1]) for n in sorted(selected) if lines[n - 1].strip()]
        body = "\n".join(f"{n}: {line}" for n, line in rows)
        return {"key": list(key), "id": card["id"], "source_lines": [n for n, _ in rows],
                "text": f"{card['id']} {key[0]}::{key[1]}\n{body}\n\n"}
