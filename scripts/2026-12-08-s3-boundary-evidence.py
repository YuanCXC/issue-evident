"""Inspect who applies an issue-specific operation to a value across a call."""

from __future__ import annotations

import ast
from typing import NamedTuple


class Flow(NamedTuple):
    origin: str
    action: tuple[int, ...] = ()


UNKNOWN = object()


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = dotted(node.value)
        return f"{parent}.{node.attr}" if parent else ""
    return ""


def names_read(node):
    return {x.id for x in ast.walk(node) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}


def reads_origin(node, env, origin):
    return any(env[name].origin == origin for name in names_read(node) & env.keys())


def parameters(function):
    args = function.args
    return [*args.posonlyargs, *args.args, *args.kwonlyargs]


def operand(call, function, name, implicit_receiver=False):
    """Bind an explicit argument to a named formal without evaluating the call."""
    args = function.args
    if any(not item.arg for item in call.keywords) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return None
    positional = [arg.arg for arg in (*args.posonlyargs, *args.args)]
    keyword_only = {arg.arg for arg in args.kwonlyargs}
    if name not in positional and name not in keyword_only:
        return None
    supplied = [None] * int(implicit_receiver) + list(call.args)
    if len(supplied) > len(positional) and not args.vararg:
        return None
    assigned = dict(zip(positional, supplied))
    for kw in call.keywords:
        if kw.arg in assigned:
            return None
        if kw.arg in positional[len(args.posonlyargs):] or kw.arg in keyword_only:
            assigned[kw.arg] = kw.value
        elif not args.kwarg:
            return None
    defaults = set(positional[len(positional) - len(args.defaults):])
    defaults.update(arg.arg for arg, default in zip(args.kwonlyargs, args.kw_defaults) if default is not None)
    if (set(positional) | keyword_only) - assigned.keys() - defaults:
        return None
    return assigned.get(name)


def point(node):
    return (node.lineno,) if node.end_lineno == node.lineno else (node.lineno, node.end_lineno)


def move(flow, *points):
    return flow if flow.action else Flow(flow.origin, tuple(sorted(set().union(*map(point, points)))))


def predicate(node, env, origin, literal):
    if literal is UNKNOWN:
        return UNKNOWN
    if isinstance(node, ast.Name) and env.get(node.id) == Flow(origin):
        return bool(literal)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        result = predicate(node.operand, env, origin, literal)
        return UNKNOWN if result is UNKNOWN else not result
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return UNKNOWN
    left, right = node.left, node.comparators[0]
    if isinstance(left, ast.Constant):
        left, right = right, left
    if not isinstance(left, ast.Name) or env.get(left.id) != Flow(origin) or not isinstance(right, ast.Constant):
        return UNKNOWN
    op = node.ops[0]
    if isinstance(op, (ast.Is, ast.IsNot)) and (right.value is None or type(right.value) is bool):
        same = literal is right.value
        return same if isinstance(op, ast.Is) else not same
    if isinstance(op, (ast.Eq, ast.NotEq)) and type(right.value) in (int, float, bool, str, type(None)):
        equal = literal == right.value
        return equal if isinstance(op, ast.Eq) else not equal
    return UNKNOWN


def expression(node, env, operation, literal):
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if operation == "default":
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            first, *tail = node.values
            flow = expression(first, env, operation, literal)
            if flow and not any(reads_origin(other, env, flow.origin) for other in tail):
                if literal is not UNKNOWN and not flow.action and bool(literal):
                    return flow
                if len(tail) == 1 and isinstance(tail[0], ast.Constant) and type(tail[0].value) is type(literal) and tail[0].value == literal:
                    return flow
                return move(flow, node)
        if isinstance(node, ast.IfExp):
            left = expression(node.body, env, operation, literal)
            right = expression(node.orelse, env, operation, literal)
            if bool(left) == bool(right):
                return left if left == right else None
            flow, alternate = (left, node.orelse) if left else (right, node.body)
            if not reads_origin(node.test, env, flow.origin) or reads_origin(alternate, env, flow.origin):
                return None
            branch = predicate(node.test, env, flow.origin, literal)
            if branch is UNKNOWN and literal is not UNKNOWN:
                return None
            if branch is not UNKNOWN and branch == bool(left):
                return flow
            if isinstance(alternate, ast.Constant) and type(alternate.value) is type(literal) and alternate.value == literal:
                return flow
            return move(flow, node)
    elif isinstance(node, ast.Call):
        name = dotted(node.func)
        if not name or (name != operation and ("." in operation or name.rsplit(".", 1)[-1] != operation)):
            return None
        candidate_nodes = list(node.args) + [keyword.value for keyword in node.keywords]
        if isinstance(node.func, ast.Attribute):
            candidate_nodes.append(node.func.value)
        flows = {flow for child in candidate_nodes if (flow := expression(child, env, operation, literal))}
        if len(flows) == 1:
            return move(next(iter(flows)), node)
    return None


def own_nodes(node):
    """Yield expressions in this scope, without recursing into nested execution."""
    if not isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, ast.stmt):
                yield from own_nodes(child)


def simple_assignment(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, node.value
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return node.target.id, node.value
    return None


def step_environments(fn, operation, literal, origin=None):
    """Use straight-line local bindings, plus a single guarded default assignment."""
    current = {arg.arg: Flow(arg.arg) for arg in parameters(fn) if origin is None or arg.arg == origin}
    for statement in fn.body:
        names_assigned_inside = any(isinstance(node, ast.NamedExpr) for node in ast.walk(statement))
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return, ast.Raise)) and not names_assigned_inside:
            yield statement, current.copy()
        assigned = simple_assignment(statement) if not names_assigned_inside else None
        if assigned:
            target, value = assigned
            flow = expression(value, current, operation, literal)
            if flow and flow.action:
                flow = Flow(flow.origin, tuple(sorted({*flow.action, *point(statement)})))
            current.pop(target, None)
            if flow:
                current[target] = flow
            continue
        if operation == "default" and isinstance(statement, ast.If) and not statement.orelse and len(statement.body) == 1 and not names_assigned_inside:
            branch = simple_assignment(statement.body[0])
            if branch:
                target, fallback = branch
                flow = current.get(target)
                if flow and not flow.action:
                    known_form = predicate(statement.test, current, flow.origin, None) is not UNKNOWN
                    if known_form and not reads_origin(fallback, current, flow.origin):
                        condition = predicate(statement.test, current, flow.origin, literal)
                        unchanged = isinstance(fallback, ast.Constant) and type(fallback.value) is type(literal) and fallback.value == literal
                        if condition is not False and not unchanged:
                            current[target] = move(flow, statement.test, statement.body[0])
                        continue
        for child in ast.walk(statement):
            if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                current.pop(child.id, None)
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                current.pop(child.name, None)
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                for name in child.names:
                    current.pop(name, None)
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                for alias in child.names:
                    current.pop(alias.asname or alias.name.split(".")[0], None)
            if isinstance(child, ast.ExceptHandler):
                current.pop(child.name, None)
        if isinstance(statement, (ast.Return, ast.Raise)):
            break


def changed_use(fn, parameter, operation, literal):
    records = []
    for statement, env in step_environments(fn, operation, literal, origin=parameter):
        uses = []
        if isinstance(statement, (ast.Return, ast.Raise)):
            uses.extend(own_nodes(statement))
        for node in own_nodes(statement):
            if isinstance(node, ast.Call):
                uses.extend(node.args)
                uses.extend(kw.value for kw in node.keywords)
        for use in uses:
            flow = expression(use, env, operation, literal)
            if flow and flow.origin == parameter and flow.action:
                records.append(tuple(sorted({*flow.action, *point(use), statement.lineno})))
    return min(records, key=lambda lines: (len(lines), lines)) if records else ()


def static_check(caller, call, env, callee, parameter, operation, literal, implicit_receiver=False):
    actual = operand(call, callee, parameter, implicit_receiver)
    flow = expression(actual, env, operation, literal)
    if not flow:
        return "unknown_argument", (), ()
    before = tuple(sorted({caller.lineno, *point(call), *flow.action}))
    if flow.action:
        return "caller", before, (callee.lineno,)
    after = changed_use(callee, parameter, operation, literal)
    if after:
        return "callee", before, tuple(sorted({callee.lineno, *after}))
    return "unknown_consumer", (), ()


def self_test():
    def compare(src, literal, operation="default"):
        caller, callee = ast.parse(src).body
        sites = [(call, env) for stmt, env in step_environments(caller, operation, literal)
                 for call in own_nodes(stmt) if isinstance(call, ast.Call) and dotted(call.func) == "use"]
        call, env = sites[0]
        return static_check(caller, call, env, callee, "limit", operation, literal)[0]

    before = "def send(cap):\n v = cap or 100\n return use(limit=v)\ndef use(limit):\n return limit\n"
    after = "def send(cap):\n return use(cap)\ndef use(limit):\n return list(range(limit or 100))\n"
    guard = "def send(cap):\n return use(cap)\ndef use(limit):\n if limit is None:\n  limit = 100\n return list(range(limit))\n"
    checks = [compare(before, 0) == "caller", compare(before, 2) == "unknown_consumer",
              compare(after, 0) == "callee", compare(after, 2) == "unknown_consumer",
              compare(guard, None) == "callee", compare(guard, 0) == "unknown_consumer",
              compare(after.replace("use(cap)", "use(*cap)"), 0) == "unknown_argument",
              compare(after.replace("use(cap)", "use(transform(cap))"), 0) == "unknown_argument",
              compare(after.replace(" return use(cap)", " if enabled:\n  cap = sanitize(cap)\n return use(cap)"), 0) == "unknown_argument",
              compare(after.replace(" return use(cap)", " if enabled:\n  cap = sanitize(cap)\n  print(cap)\n return use(cap)"), 0) == "unknown_argument",
              compare(before.replace("cap or 100", "int(cap)"), UNKNOWN, "int") == "caller"]
    assert all(checks), checks
    return len(checks)
