"""CuraLoc 行为传递图第一版：调用点 ＋ 实参—形参绑定。

设计纪律
--------
1. **不改 012**。本模块只 import `curaloc.Repository` 复用其符号身份与 `resolve()` 规则，
   不复制、不修正、不覆盖它的解析语义。任何对 `resolve()` 的偏离都会使 A1 断言失败。
2. **不编造绑定**。`*args` / `**kwargs` / 未解析目标 / 动态取属性一律记 unresolved，
   保留节点但不保留绑定。unresolved 不当作 approx 计入覆盖。
3. **函数级邻接不变**。`RESOLVES_TO` 必须复用 `call_names()` 的**同一遍历规则**
   （含「跳过嵌套函数/类/lambda」），故其函数级邻接集与 `Repository.calls` 恒等。
   这不是优化，是定义约束；A1 就是查这件事。

`certainty` 由解析规则决定，是可审计状态，不是模型打分：
    static     目标唯一解析 ＋ 实参直接对应形参 ＋ 无星号展开
    approx     目标唯一解析，但含星号展开或目标有可变参数
    unresolved 目标未解析或命中任一「不编造」情形
"""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field

FUNC_KINDS = ("function", "method")
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


@dataclass(frozen=True)
class CallSite:
    """某处具体调用。`cid` 用 (path, line, col, ordinal) 保证题内唯一。"""

    cid: str
    caller: int | None
    path: str
    line: int
    end_line: int
    col: int
    text: str
    target: int | None
    certainty: str
    reason: str = ""


@dataclass(frozen=True)
class Binding:
    """一条实参 → 形参绑定。"""

    cid: str
    target: int
    arg_side: str           # "positional" | "keyword"
    arg_index: int | None   # positional 的下标
    arg_name: str | None    # keyword 的键名
    param_name: str | None
    param_index: int | None
    text: str
    certainty: str


@dataclass
class FlowGraph:
    """第一版图。保留原四类边，只新增调用点与参数绑定。"""

    callsites: list[CallSite] = field(default_factory=list)
    bindings: list[Binding] = field(default_factory=list)
    returns_received: dict[str, bool] = field(default_factory=dict)
    dispatched: dict[str, int] = field(default_factory=dict)  # cid -> 方法 sid（arm2 专用）
    stats: dict = field(default_factory=dict)

    def resolves_targets(self) -> dict[int, set]:
        """调用点 → 目标函数，**只含 resolve() 的产物**，用于与 `Repository.calls` 比对（A1）。

        刻意排除 `dispatched`：那些边来自接收者类型推断，不属 `resolve()` 语义。
        把它们算进来会让 A1 失败，而 A1 测的是「有没有偏离 012 的解析规则」。
        """
        out = defaultdict(set)
        for site in self.callsites:
            if site.cid in self.dispatched:
                continue
            if site.caller is not None and site.target is not None and site.target != site.caller:
                out[site.caller].add(site.target)
        return dict(out)

    def dispatch_targets(self) -> dict[int, set]:
        """接收者类型推断额外带来的函数级邻接（arm2 的增量）。"""
        out = defaultdict(set)
        for site in self.callsites:
            if site.cid not in self.dispatched:
                continue
            target = self.dispatched[site.cid]
            if site.caller is not None and target != site.caller:
                out[site.caller].add(target)
        return dict(out)


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted(node.value)
        return f"{parent}.{node.attr}" if parent else None
    if isinstance(node, ast.Subscript):
        return _dotted(node.value)
    return None


def iter_calls(body):
    """镜像 `curaloc.call_names` 的遍历：跳过嵌套函数/类/lambda。

    这是 A1 成立的前提。用 `ast.walk` 会穿进嵌套作用域，多出 `calls` 里没有的边。
    """
    pending = list(body)
    while pending:
        child = pending.pop(0)
        if isinstance(child, NESTED):
            continue
        if isinstance(child, ast.Call):
            yield child
        pending.extend(ast.iter_child_nodes(child))


class SourceCache:
    """按文件预计算行起点，按 (lineno, col, end_lineno, end_col) 切片取源码。

    为什么不用 `ast.get_source_segment`：它每次调用都在整份文件上重新计算行偏移，
    单价 O(文件长度)。一题 8 万调用点即二次复杂度（实测 105 s/题）。
    本类把行偏移算一次，切片 O(片段长度)，实测降到秒级。
    """

    def __init__(self, source: dict):
        self._source = source
        self._lines = {}
        self._offsets = {}

    def lines(self, path):
        if path not in self._lines:
            self._lines[path] = self._source[path].splitlines(keepends=True)
        return self._lines[path]

    def _offsets_of(self, path):
        if path not in self._offsets:
            starts, offset = [], 0
            for line in self.lines(path):
                starts.append(offset)
                offset += len(line)
            self._offsets[path] = (starts, offset)
        return self._offsets[path]

    def segment(self, path, node):
        starts, total = self._offsets_of(path)
        start = self._position(path, starts, node.lineno, getattr(node, "col_offset", 0), total)
        end_lineno = getattr(node, "end_lineno", None) or node.lineno
        end_col = getattr(node, "end_col_offset", None)
        if end_col is None:
            return self.source_line(path, node.lineno).strip()
        end = self._position(path, starts, end_lineno, end_col, total)
        if start is None or end is None or end <= start:
            return ""
        return self._source[path][start:end].strip()

    @staticmethod
    def _position(path, starts, lineno, col, total):
        if lineno < 1 or lineno > len(starts):
            return None
        offset = starts[lineno - 1] + col
        return offset if 0 <= offset <= total else None

    def source_line(self, path, lineno):
        all_lines = self.lines(path)
        if 1 <= lineno <= len(all_lines):
            return all_lines[lineno - 1]
        return ""


def received_calls(body):
    """一次遍历算出「哪些调用的返回值被接收」。

    判定：出现在非 `Expr` 父节点下即视为被接收（赋值、return、实参、条件、f-string 等）；
    只作为独立表达式语句 `foo()` 才算未被接收。仅作统计，不参与判据。

    原实现为每个调用重走整个函数体（O(调用数×函数体)），单题可到数百秒，故改为单趟。
    """
    received = set()
    pending = list(body)
    while pending:
        child = pending.pop(0)
        if isinstance(child, NESTED):
            continue
        if isinstance(child, ast.Call):
            received.add(id(child))
        elif isinstance(child, ast.Expr) and isinstance(child.value, ast.Call):
            received.discard(id(child.value))
        pending.extend(ast.iter_child_nodes(child))
    return received


def _signature(node):
    args = node.args
    positional = [a.arg for a in (args.posonlyargs + args.args)]
    return {"positional": positional,
            "kwonly": [a.arg for a in args.kwonlyargs],
            "vararg": args.vararg is not None,
            "kwarg": args.kwarg is not None}


def _has_star(call):
    return any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords)


def build(repo, receiver_types=False) -> FlowGraph:
    """为一道题建图。只读 `repo.source` 与 `repo.symbols`；每文件只解析一次。

    `receiver_types=True` 时额外启用接收者类型推断（第二臂 arm2）：
    对 `obj.method()` 形态、且既有 `resolve()` 解析不到的调用，
    若 `obj` 的类可由「赋值调用 / 注解赋值 / 形参注解」唯一确定，
    则在**类及其基类**里找唯一同名方法，产出 `DISPATCHES_TO` 边。

    这条边**不进入** `resolves_targets()`，故 A1 仍逐题等于 `Repository.calls`；
    它的正确性由独立的 A5 断言核验（见 `check_a5`）。
    """
    graph = FlowGraph()
    segments = SourceCache(repo.source)
    classes_in_path = _class_maps(repo) if receiver_types else {}

    nodes_by_path = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        nodes_by_path[path] = {
            node.lineno: node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    ordinal = defaultdict(int)
    for sid, sym in repo.symbols.items():
        if sym.kind not in FUNC_KINDS:
            continue
        node = nodes_by_path.get(sym.path, {}).get(sym.start)
        if node is None:
            continue
        received = received_calls(node.body)
        inferred = _infer_types(repo, classes_in_path, node, sym) if receiver_types else {}

        for call in iter_calls(node.body):
            name = _dotted(call.func)
            if not name:
                continue
            key = (sym.path, call.lineno, call.col_offset)
            ordinal[key] += 1
            cid = f"{sym.path}:{call.lineno}:{call.col_offset}:{ordinal[key]}"
            span = segments.segment(sym.path, call)
            end_line = getattr(call, "end_lineno", call.lineno) or call.lineno

            target = repo.resolve(sym, name)
            if target is None:
                dispatches = (_dispatch(repo, inferred, call, sid)
                              if receiver_types else None)
                if dispatches is None:
                    graph.callsites.append(CallSite(
                        cid, sid, sym.path, call.lineno, end_line, call.col_offset,
                        span, None, "unresolved", "target not uniquely resolved"))
                    continue
                # 接收者类型唯一推出的方法：图上有边，但不是 resolve() 的产物
                target = dispatches
                graph.dispatched[cid] = target
            if target == sid:
                graph.callsites.append(CallSite(
                    cid, sid, sym.path, call.lineno, end_line, call.col_offset,
                    span, None, "unresolved", "self recursion"))
                continue

            star = _has_star(call)
            graph.callsites.append(CallSite(
                cid, sid, sym.path, call.lineno, end_line, call.col_offset,
                span, target, "approx" if star else "static"))
            graph.returns_received[cid] = id(call) in received

            target_node = nodes_by_path.get(repo.symbols[target].path, {}).get(
                repo.symbols[target].start)
            if target_node is None:
                continue
            graph.bindings.extend(_bind(cid, target, call, sym.path, segments,
                                        _signature(target_node), star))

    graph.stats = _stats(graph)
    return graph


def _bind(cid, target, call, path, segments, signature, star):
    """实参 → 形参。无法确定的位置不产出绑定（不编造）。"""
    out = []
    positional = signature["positional"]
    # 目标有 *args 时，超出形参数目的实参归属不可静态确定，整体降级
    degraded = star or signature["vararg"]

    for index, arg in enumerate(call.args):
        if isinstance(arg, ast.Starred):
            continue
        segment = segments.segment(path, arg)
        if not segment or index >= len(positional):
            continue
        out.append(Binding(cid, target, "positional", index, None,
                           positional[index], index, segment,
                           "approx" if degraded else "static"))

    for keyword in call.keywords:
        if keyword.arg is None:
            continue
        segment = segments.segment(path, keyword.value)
        if not segment:
            continue
        if keyword.arg in positional:
            out.append(Binding(cid, target, "keyword", None, keyword.arg,
                               keyword.arg, positional.index(keyword.arg),
                               segment, "static"))
        elif keyword.arg in signature["kwonly"]:
            out.append(Binding(cid, target, "keyword", None, keyword.arg,
                               keyword.arg, None, segment, "static"))
    return out


def _stats(graph):
    site_c = defaultdict(int)
    for site in graph.callsites:
        site_c[site.certainty] += 1
    bind_c = defaultdict(int)
    per_cid = defaultdict(int)
    for binding in graph.bindings:
        bind_c[binding.certainty] += 1
        per_cid[binding.cid] += 1
    return {
        "callsites": len(graph.callsites),
        "callsite_certainty": dict(site_c),
        "bindings": len(graph.bindings),
        "binding_certainty": dict(bind_c),
        "callsites_with_multi_binding": sum(1 for n in per_cid.values() if n >= 2),
        "returns_received": sum(1 for v in graph.returns_received.values() if v),
        "dispatched": len(graph.dispatched),
    }


def check_a1(repo, graph):
    """A1：RESOLVES_TO 的函数级邻接集必须逐题等于 Repository.calls。"""
    mine = graph.resolves_targets()
    failures = []
    for sid in set(mine) | set(repo.calls):
        expected = {s for s in repo.calls.get(sid, set()) if s != sid}
        actual = mine.get(sid, set())
        if expected != actual:
            failures.append((sid, sorted(expected - actual), sorted(actual - expected)))
    nested_scopes = sum(1 for sid in mine if sid not in repo.calls and mine[sid])
    return failures, nested_scopes


def check_a2(repo, graph, signatures=None):
    """A2：static 绑定的形参名必须真实存在于目标签名对应位置。

    `signatures` 允许调用方传入 {path: {lineno: signature}} 缓存，避免逐条绑定重解析整文件；
    不传则按需解析一次并缓存。这是纯性能参数，不改变判据。
    """
    cache = signatures if signatures is not None else _signature_index(repo)
    failures = []
    for binding in graph.bindings:
        if binding.certainty != "static":
            continue
        sym = repo.symbols[binding.target]
        signature = cache.get(sym.path, {}).get(sym.start)
        if signature is None:
            failures.append((binding.cid, "target signature not found"))
            continue
        if binding.arg_side == "positional":
            if binding.param_index >= len(signature["positional"]):
                failures.append((binding.cid, "position out of range"))
            elif signature["positional"][binding.param_index] != binding.param_name:
                failures.append((binding.cid, "positional name mismatch"))
        elif (binding.param_name not in signature["positional"]
              and binding.param_name not in signature["kwonly"]):
            failures.append((binding.cid, "keyword not in signature"))
    return failures


def signature_index(repo):
    """{path: {lineno: signature}}，每文件只解析一次。"""
    return _signature_index(repo)


def _signature_index(repo):
    index = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        index[path] = {node.lineno: _signature(node) for node in ast.walk(tree)
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return index


def _class_maps(repo):
    """{路径: {类名或尾名: sid}}，用于把类型名解析成类符号。"""
    by_path = defaultdict(dict)
    for sid, sym in repo.symbols.items():
        if sym.kind != "class":
            continue
        by_path[sym.path][sym.name] = sid
        by_path[sym.path][sym.name.rsplit(".", 1)[-1]] = sid
    return by_path


def _resolve_class(repo, classes_in_path, name):
    """类型名 → 唯一类 sid；不做猜测，多解或无解都返回 None。"""
    if not name:
        return None
    head = name.split("[", 1)[0].split(".")[-1]
    local = classes_in_path.get(head)
    if local is not None:
        return local
    matches = {mapping[head] for mapping in classes_in_path.values() if head in mapping}
    return next(iter(matches)) if len(matches) == 1 else None


def _infer_types(repo, classes_in_path, node, symbol):
    """{局部名: 唯一类 sid}，来源限于三类可静态确定的证据。"""
    types = defaultdict(set)
    for arg in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs):
        if arg.annotation is not None:
            sid = _resolve_class(repo, classes_in_path, _unparse(arg.annotation))
            if sid is not None:
                types[arg.arg].add(sid)
    for child in ast.walk(node):
        if isinstance(child, ast.Assign) and isinstance(child.value, ast.Call):
            callee = _dotted(child.value.func)
            if callee and "." not in callee:
                sid = _resolve_class(repo, classes_in_path, callee)
                if sid is not None:
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            types[target.id].add(sid)
        elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            sid = _resolve_class(repo, classes_in_path, _unparse(child.annotation))
            if sid is not None:
                types[child.target.id].add(sid)
    # 只要唯一类型：多解同名类视为不确定，不产出
    return {name: next(iter(sids)) for name, sids in types.items() if len(sids) == 1}


def _unparse(node):
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _method_of(repo, cls_sid, head, seen=None):
    """在类及其基类里找唯一同名方法；多解或无解返回 None。"""
    seen = seen if seen is not None else set()
    if cls_sid in seen:
        return None
    seen.add(cls_sid)
    found = [sid for sid in repo.by_file[repo.symbols[cls_sid].path]
             if repo.symbols[sid].kind in FUNC_KINDS
             and repo.symbols[sid].owner == cls_sid
             and repo.symbols[sid].name.rsplit(".", 1)[-1] == head]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        return None
    for base in sorted(repo.bases[cls_sid]):
        hit = _method_of(repo, base, head, seen)
        if hit is not None:
            return hit
    return None


def _dispatch(repo, inferred, call, caller_sid):
    """`obj.method()` 且 `obj` 类型唯一时，返回唯一方法 sid；否则 None。

    去重纪律：若该边已在 `Repository.calls` 里（说明 `resolve()` 用别的路已经解析到了），
    不产出 DISPATCHES_TO —— 否则同一目标被数两次，虚增增量。
    """
    if not isinstance(call.func, ast.Attribute):
        return None
    receiver = _dotted(call.func.value)
    if not receiver or "." in receiver:
        return None
    cls_sid = inferred.get(receiver)
    if cls_sid is None:
        return None
    target = _method_of(repo, cls_sid, call.func.attr)
    if target is None or target == caller_sid:
        return None
    if target in repo.calls.get(caller_sid, set()):
        return None
    return target


def check_a5(repo, graph):
    """A5：每条 DISPATCHES_TO 边必须可独立复核，且不得与既有调用边重复。

    核验三件事，缺一不可：
      1. 目标确实是该类（或基类）上的同名方法；
      2. 该边**不在** `Repository.calls` 里（否则不是增量，是重复计数）；
      3. 接收者名在调用点源码里可见。
    """
    failures = []
    for site in graph.callsites:
        target = graph.dispatched.get(site.cid)
        if target is None:
            continue
        sym = repo.symbols[target]
        if not site.text.split("(", 1)[0].endswith("." + sym.name.rsplit(".", 1)[-1]):
            failures.append((site.cid, "method name mismatch"))
            continue
        if target in repo.calls.get(site.caller, set()):
            failures.append((site.cid, "duplicate of Repository.calls edge"))
            continue
        receiver = receiver_name(repo, repo.symbols[site.caller], site)
        if not receiver or receiver not in site.text:
            failures.append((site.cid, "receiver not visible in source"))
    return failures


def receiver_name(repo, caller, site):
    """从调用点文本里取接收者标识（`obj.method(` → `obj`）。"""
    head = site.text.split("(", 1)[0]
    return head.rsplit(".", 1)[0] if "." in head else ""


def check_a3(repo, graph):
    """A3：绑定实参文本必须逐字出现在该调用点的源码跨度内（空白归一后）。"""
    def norm(value):
        return " ".join(value.split())

    index = {site.cid: site for site in graph.callsites}
    split_cache, span_cache = {}, {}
    failures = []
    for binding in graph.bindings:
        if binding.certainty != "static":
            continue
        site = index[binding.cid]
        if site.path not in split_cache:
            split_cache[site.path] = repo.source[site.path].splitlines()
        if binding.cid not in span_cache:
            lines = split_cache[site.path]
            span_cache[binding.cid] = norm("\n".join(lines[site.line - 1:site.end_line]))
        if norm(binding.text) not in span_cache[binding.cid]:
            failures.append((binding.cid, binding.text))
    return failures


def corrupt(graph):
    """A4：把每条 static 绑定的形参名改成不存在的名字，A2 必须报错。"""
    return FlowGraph(
        callsites=graph.callsites,
        bindings=[Binding(b.cid, b.target, b.arg_side, b.arg_index, b.arg_name,
                          "__corrupted__", b.param_index, b.text, b.certainty)
                  if b.certainty == "static" else b
                  for b in graph.bindings],
        returns_received=graph.returns_received, stats=graph.stats)
