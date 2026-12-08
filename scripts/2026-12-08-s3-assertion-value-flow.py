"""Bind the actual operand of a test assertion to a static production return."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from typing import NamedTuple


class Origin(NamedTuple):
    call: ast.Call
    projection: tuple
    definitions: tuple


def name_of(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (head := name_of(node.value)):
        return head + "." + node.attr
    return ""


def assigned(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, node.value
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return node.target.id, node.value
    return None


def position(node):
    return node.lineno, node.col_offset


def simple_definitions(function, writes):
    result = {}
    for stmt in function.body:
        binding = assigned(stmt)
        if binding and len(writes.get(binding[0], ())) == 1:
            result[binding[0]] = stmt, binding[1]
    return result


def element(node, step):
    kind, value = step
    if kind != "item":
        return None
    if isinstance(node, (ast.Tuple, ast.List)) and type(value) is int and 0 <= value < len(node.elts):
        if not any(isinstance(item, ast.Starred) for item in node.elts):
            return node.elts[value]
    if isinstance(node, ast.Dict) and type(value) is str and all(
            isinstance(key, ast.Constant) and type(key.value) is str for key in node.keys):
        selected = [item for key, item in zip(node.keys, node.values) if key.value == value]
        if len(selected) == 1:
            return selected[0]
    return None


def find_call(expr, use, definitions, statements, nodes, projection=()):
    """Only follow definitions whose value reaches this use without a competing access."""
    trail = []
    for _ in range(12):
        if isinstance(expr, ast.Name):
            definition, value = definitions.get(expr.id, (None, None))
            if definition is None or position(definition) >= position(use) or len(trail) >= 2:
                return None
            intervening = (stmt for stmt in statements if position(definition) < position(stmt)
                           and (stmt.end_lineno, stmt.end_col_offset) <= position(use))
            if any(isinstance(node, ast.Name) and node.id == expr.id
                   for stmt in intervening for node in nodes([stmt], skip_comprehensions=True)):
                return None
            trail.append(definition)
            expr, use = value, definition
        elif isinstance(expr, ast.Attribute):
            projection = (("attribute", expr.attr), *projection)
            expr = expr.value
        elif isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant) and type(expr.slice.value) in (str, int):
            projection = (("item", expr.slice.value), *projection)
            expr = expr.value
        elif isinstance(expr, ast.Call):
            return Origin(expr, projection, tuple(reversed(trail)))
        elif projection and (value := element(expr, projection[0])) is not None:
            expr, projection = value, projection[1:]
        else:
            return None
    return None


def observed(stmt, receiver):
    if isinstance(stmt, ast.Assert):
        value = stmt.test
        if isinstance(value, ast.Compare) and len(value.comparators) == 1:
            return (value.left, value.comparators[0])
        if isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not):
            return (value.operand,)
        if isinstance(value, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)):
            return (value,)
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        if receiver and name_of(call.func) == receiver + ".assertEqual" and len(call.args) in (2, 3):
            if not any(isinstance(arg, ast.Starred) for arg in call.args):
                return tuple(call.args[:2])
    return ()


def imported_name(entries, name, body, path, use=None):
    head, dot, rest = name.partition(".")
    choices = entries.get(head, ())
    if len(choices) != 1 or "*" in entries:
        return ""
    node, alias = choices[0]
    if alias is None or node not in body or (use is not None and position(node) >= position(use)):
        return ""
    if isinstance(node, ast.Import):
        base = alias.name if alias.asname else alias.name.split(".")[0]
        return base + dot + rest
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level:
            path = path.split("/", 1)[1] if path.startswith(("src/", "lib/", "python/")) else path
            package = path.rsplit("/", 1)[0].replace("/", ".") if "/" in path else ""
            try:
                module = resolve_name("." * node.level + module, package)
            except (ImportError, ValueError):
                return ""
        return ".".join(part for part in (module, alias.name, rest) if part)
    return ""


def test_target(index, path, function, call, writes, module, module_writes, lookup):
    args = {node.arg for node in ast.walk(function.args) if isinstance(node, ast.arg)}

    def resolve(call_node):
        name = name_of(call_node.func)
        root = name.partition(".")[0]
        if not name or root in args:
            return None
        if root in writes:
            qualified = imported_name(writes, name, function.body, path, call_node)
        else:
            qualified = imported_name(module_writes, name, module.body, path)
        return index.public(qualified) if qualified else None

    direct = resolve(call)
    if direct is not None or not isinstance(call.func, ast.Attribute):
        return direct, ()
    origin = find_call(call.func.value, call, simple_definitions(function, writes), function.body, lookup.S147.lexical)
    if origin is None or origin.projection:
        return None, ()
    owner = resolve(origin.call)
    if owner is None or not isinstance(owner[1], ast.ClassDef):
        return None, ()
    cls = owner[1]
    if cls.bases or cls.keywords or cls.decorator_list:
        return None, ()
    bindings = lookup.S147.bindings(cls.body)
    method = call.func.attr
    if {"__new__", "__getattribute__", "__getattr__", "__setattr__"} & bindings.keys():
        return None, ()
    if any(isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)) and n.attr == method
           or isinstance(n, ast.Call) and name_of(n.func) in {"setattr", "delattr"} for n in ast.walk(cls)):
        return None, ()
    found = bindings.get(method, ())
    if len(found) == 1:
        node, _ = found[0]
        if isinstance(node, ast.FunctionDef) and node in cls.body and not node.decorator_list:
            return (owner[0], node), (*origin.definitions, origin.call)
    return None, ()


def return_sites(function, nodes):
    if not isinstance(function, ast.FunctionDef) or not isinstance(function.body[-1], ast.Return):
        return []
    returns = []
    for node in nodes(function.body, skip_comprehensions=True):
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return []
        if isinstance(node, ast.Return):
            if node.value is None:
                return []
            returns.append(node)
    return returns


def follow_returns(index, entry, projection, lookup, max_hops):
    nodes = lookup.S147.lexical
    current = entry
    trail = []
    visited = {index.names[entry]}
    for _ in range(max_hops):
        path, function = current
        writes = lookup.S147.bindings(function.body)
        definitions = simple_definitions(function, writes)
        local = lookup.local_names(function)
        proved = []
        sites = return_sites(function, nodes)
        for statement in sites:
            local_definitions = definitions if statement in function.body else {}
            origin = find_call(statement.value, statement, local_definitions, function.body, nodes, projection)
            target = index.call_entity(path, origin.call.func, local) if origin else None
            if target is None or not isinstance(target[1], ast.FunctionDef) or index.names[target] in visited:
                break
            proved.append((target, origin, statement))
        if not proved or len(proved) != len(sites):
            break
        if len({(target, origin.projection) for target, origin, _ in proved}) != 1:
            break
        target, origin, _ = proved[0]
        trail.append({"caller": index.names[current], "callee": index.names[target],
                      "returns": [{"source": [index.point(path, n) for n in (*value.definitions, stmt)],
                                   "call": index.point(path, value.call)} for _, value, stmt in proved]})
        current, projection = target, origin.projection
        visited.add(index.names[current])
    return current, trail


def self_check(lookup):
    sources = {"pkg/__init__.py": "", "pkg/api.py": """\
def leaf():
    return 4

def decoy():
    return 0

def forward():
    value = leaf()
    return value

def public():
    return forward()

def by_field():
    return {'correct': leaf(), 'other': decoy()}

def unrelated():
    decoy()
    return 1

def ambiguous(cond):
    if cond:
        return leaf()
    return decoy()

def shared(cond):
    if cond:
        return leaf()
    return leaf()

def reassigned():
    x = leaf()
    x = decoy()
    return x

class Holder:
    def get(self):
        return leaf()

class Rebound:
    def __init__(self):
        self.get = decoy

    def get(self):
        return leaf()
"""}
    nodes = lookup.S147.lexical
    index = lookup.SourceIndex(sources, {})
    cases = (
        ("from pkg.api import public\ndef test():\n    assert public() == 4", "leaf", 2),
        ("import pkg.api as m\ndef test(self):\n    result = m.public()\n    self.assertEqual(result, 4)", "leaf", 2),
        ("def test():\n    from pkg.api import by_field\n    assert by_field()['correct'] == 4", "leaf", 1),
        ("from pkg.api import by_field\ndef test():\n    assert by_field()['other'] == 0", "decoy", 1),
        ("from pkg.api import by_field\ndef test():\n    r = by_field()\n    r['correct'] = 3\n    assert r['correct'] == 4", None, 0),
        ("from pkg.api import public\ndef test(public):\n    assert public() == 4", None, 0),
        ("from pkg.api import ambiguous\ndef test():\n    assert ambiguous(True) == 4", "ambiguous", 0),
        ("from pkg.api import shared\ndef test():\n    assert shared(True) == 4", "leaf", 1),
        ("from pkg.api import reassigned\ndef test():\n    assert reassigned() == 4", "reassigned", 0),
        ("from pkg.api import unrelated\ndef test():\n    assert unrelated() == 1", "unrelated", 0),
        ("from pkg.api import Holder\ndef test():\n    obj = Holder()\n    assert obj.get() == 4", "leaf", 1),
        ("from pkg.api import Rebound\ndef test():\n    assert Rebound().get() == 4", None, 0),
    )
    for text, expected, length in cases:
        tree = ast.parse(text)
        test = tree.body[-1]
        statement = test.body[-1]
        writes = lookup.S147.bindings(test.body)
        defs = simple_definitions(test, writes)
        expr = observed(statement, "self")[0]
        proof = find_call(expr, statement, defs, test.body, nodes)
        result, _ = test_target(index, "pkg/tests/test_demo.py", test, proof.call, writes, tree,
                                lookup.S147.bindings(tree.body), lookup) if proof else (None, ())
        if expected is None:
            assert result is None, text
        else:
            assert result is not None, text
            target, trail = follow_returns(index, result, proof.projection, lookup, 2)
            assert index.names[target] == ("pkg/api.py", expected) and len(trail) == length, text
    return len(cases)
