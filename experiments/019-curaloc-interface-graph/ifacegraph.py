"""接口—实现映射图的静态构建：从「用户可观察的接口标识」连到「实现符号」。

与 CuraLoc 原图的区别
--------------------
原图连的是「函数 → 函数」（调用、继承、重写、导入），节点是代码单位。
本图连的是「接口标识 → 实现符号」，接口标识是**源码中作为字面量出现的字符串**
或**唯一的公开符号名**。

关键纪律：**接口与实现的连接必须由代码结构给出，不得凭名称相似构造。**
故每条边都带源码证据；目标解析要求唯一，多解一律不产出。

接口类型（六类）
----------------
api        唯一的公开符号名 → 自身
attrkey    `_format_name = "qdp"` 之类**字符串类属性** → 所属类
decorator  `@register("json-v2")` 的字符串实参 → 被装饰符号
dispatch   `TABLE = {"k": fn}` / `TABLE["k"] = fn` 的键 → 值所引用的函数
regcall    `register("k", Impl)` 之类调用的字符串实参与符号实参 → 该符号
message    `raise E("literal")` 的消息文本 → 所在函数
setting    `settings.UPPER_NAME` 的读取 → 所在函数

`attrkey` 与 `regcall` 是抽样核对后补上的：astropy 的 ascii 格式注册用的是
`class QDP: _format_name = "qdp"`，既不是装饰器也不是字典，只有 `api` 时
`ascii.qdp` 这个 issue 标识完全抓不到（实测 0 命中）。

`api` 一类为什么必须有：本数据里 issue 的可见标识多数是函数/方法名，
若只做字符串键式接口，适用面会被系统性低估——那是口径缺陷，不是发现。

不做的
------
- 不按名称相似构造实现关系（`qdp` 不会因为 `qdp.py` 文件存在就连过去）。
- 不解析 f-string 拼接的消息（无稳定字面量）。
- 不跨文件解析目标；`regcall` 的符号实参必须是本文件内唯一解析。
"""
from __future__ import annotations

import ast
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field

try:
    from pool import _is_test_path
except ImportError:
    sys.path.insert(0, "experiments/009-mechanism-library/code")
    from pool import _is_test_path

FUNC_KINDS = ("function", "method")
SETTING_RE = re.compile(r"^[A-Z][A-Z0-9_]{5,}$")
KINDS = ("api", "attrkey", "decorator", "dispatch", "regcall", "message", "setting")
MIN_KEY = 3
"""接口键的最短长度。

=3 而不是 4：`qdp`、`cvs` 这类短格式名恰恰是最典型的注册键，
门槛设 4 会把它们整体丢掉（实测 `astropy-14365` 的 `_format_name = "qdp"`
就是这样被漏掉的）。短键带来的误命中风险由「必须受引号束缚精确相等」兜住。
"""
MIN_MESSAGE = 25


@dataclass(frozen=True)
class InterfaceNode:
    """一个接口标识及其实现绑定。`target` 为 None 时表示绑定未解析。"""

    kind: str
    key: str
    path: str
    line: int
    target: int | None
    evidence: str
    certainty: str


@dataclass
class InterfaceGraph:
    nodes: list[InterfaceNode] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def by_key(self):
        index = defaultdict(list)
        for node in self.nodes:
            if node.target is not None:
                index[(node.kind, node.key)].append(node)
        return index

    def public_keys(self):
        """{(kind, key)}，仅已解析。"""
        return {key for key, nodes in self.by_key().items() if nodes}


def normalize(text):
    """匹配用规范形：折叠空白、去引号、小写。"""
    return " ".join(str(text).split()).strip("\"'`").strip().lower()


def _string_of(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _walk_owned(node):
    """yield (child, 最近的函数节点 or None)。显式栈携带 owner。"""
    stack = [(child, None) for child in reversed(list(ast.iter_child_nodes(node)))]
    while stack:
        child, owner = stack.pop()
        yield child, owner
        next_owner = child if isinstance(
            child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
        for sub in reversed(list(ast.iter_child_nodes(child))):
            stack.append((sub, next_owner))


def _callee_tail(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def build(repo) -> InterfaceGraph:
    """扫全仓，产出接口—实现边。只用 AST 与符号表，零模型调用。"""
    graph = InterfaceGraph()
    lines = {path: text.splitlines() for path, text in repo.source.items()}
    symbols_at = {}
    for sid, sym in repo.symbols.items():
        symbols_at.setdefault((sym.path, sym.start), sid)

    internal = set()
    for sym in repo.symbols.values():
        internal.add(sym.name.rsplit(".", 1)[-1])
    for path in repo.source:
        module = repo.module(path)
        for cut in range(len(module.split("."))):
            internal.add(module.split(".")[cut])

    def head_internal(node):
        while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
            node = node.func if isinstance(node, ast.Call) else node.value
        return isinstance(node, ast.Name) and node.id in internal

    def resolve_name(path, name):
        found = repo.lookup.get((path, name), [])
        return found[0] if len(found) == 1 else None

    def segment(path, node):
        text = lines.get(path, [])
        line = getattr(node, "lineno", 1)
        return text[line - 1].strip()[:140] if 1 <= line <= len(text) else ""

    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        seen = set()

        def emit(kind, key, line, target, evidence):
            if len(key) < MIN_KEY or (kind, key, line, path) in seen:
                return
            seen.add((kind, key, line, path))
            graph.nodes.append(InterfaceNode(
                kind, key if kind == "setting" else normalize(key), path, line,
                target, evidence, "static" if target is not None else "unresolved"))

        for node, owner in _walk_owned(tree):
            # ---- decorator：字符串实参 → 被装饰符号 ----
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                decorated = symbols_at.get((path, node.lineno))
                for dec in node.decorator_list:
                    if not isinstance(dec, ast.Call) or not head_internal(dec.func):
                        continue
                    for arg in dec.args:
                        if not isinstance(arg, ast.Constant):
                            continue
                        value = _string_of(arg)
                        if value:
                            emit("decorator", value, dec.lineno, decorated,
                                 segment(path, dec))
                continue

            # ---- attrkey：类体里的字符串属性赋值 ----
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                enclosing = _enclosing_class(tree, node)
                if enclosing is not None:
                    cls_sid = symbols_at.get((path, enclosing.lineno))
                    for target_node in node.targets:
                        if isinstance(target_node, ast.Name):
                            emit("attrkey", node.value.value, node.lineno, cls_sid,
                                 segment(path, node))
                continue
            # ---- dispatch：字典字面量，值须过半为本文件函数 ----
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                entries = [(k, v) for k, v in zip(node.value.keys, node.value.values)
                           if _string_of(k) is not None and len(_string_of(k)) >= MIN_KEY]
                if not entries:
                    continue
                callables = sum(1 for _, v in entries
                                if isinstance(v, ast.Name) and resolve_name(path, v.id) is not None)
                if callables * 2 < len(entries):
                    continue
                for key_node, value_node in entries:
                    target = (resolve_name(path, value_node.id)
                              if isinstance(value_node, ast.Name) else None)
                    emit("dispatch", _string_of(key_node), node.lineno, target,
                         segment(path, node))
                continue

            # ---- dispatch：下标赋值 TABLE["k"] = fn ----
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Subscript)):
                key = _string_of(node.targets[0].slice)
                if key is None or len(key) < MIN_KEY:
                    continue
                target = (resolve_name(path, node.value.id)
                          if isinstance(node.value, ast.Name) else None)
                emit("dispatch", key, node.lineno, target, segment(path, node))
                continue

            # ---- regcall：register("k", Impl) 形式 ----
            # 只在被调函数名以 register/add/subscribe/install 起头时认，
            # 否则普通函数的字符串实参会全部被当成注册键（实测噪声极大）。
            if isinstance(node, ast.Call):
                tail = (_callee_tail(node.func) or "").lower()
                if any(tail.startswith(prefix) for prefix in
                       ("register", "add_", "subscribe", "install", "_register")):
                    strings = [a for a in node.args if isinstance(a, ast.Constant)
                               and isinstance(a.value, str) and len(a.value) >= MIN_KEY]
                    symbols = [a for a in node.args if isinstance(a, ast.Name)
                               and resolve_name(path, a.id) is not None]
                    if strings and symbols:
                        target = resolve_name(path, symbols[0].id)
                        for arg in strings:
                            emit("regcall", arg.value, node.lineno, target,
                                 segment(path, node))
                continue

            # ---- message：raise 的字面量消息 ----
            if isinstance(node, ast.Raise) and node.exc is not None:
                args = node.exc.args if isinstance(node.exc, ast.Call) else []
                if args:
                    value = _string_of(args[0])
                    if value and len(value) >= MIN_MESSAGE:
                        target = symbols_at.get((path, owner.lineno)) if owner else None
                        emit("message", value, node.lineno, target, segment(path, node))
                continue

            # ---- setting：本仓对象上的大写常量读取 ----
            if (isinstance(node, ast.Attribute) and SETTING_RE.match(node.attr)
                    and isinstance(node.value, ast.Name) and node.value.id in internal):
                target = symbols_at.get((path, owner.lineno)) if owner else None
                emit("setting", node.attr, node.lineno, target, segment(path, node))

    # ---- api：唯一的公开符号名 → 自身 ----
    # **唯一性必须按 `normalize` 后计数**：匹配时用 normalize，故 `Kernel` 与 `kernel`
    # 会合并成同一个键。若按原始大小写计数，两个不同符号会产生同一 key，
    # 匹配时同时命中两个目标——这正是 A1 抓到的缺陷。
    candidates, tail_count, qual_count = [], defaultdict(int), defaultdict(int)
    for sid, sym in repo.symbols.items():
        if sym.kind not in ("function", "method", "class"):
            continue
        tail = sym.name.rsplit(".", 1)[-1]
        if tail.startswith("_") or _is_test_path(sym.path):
            continue
        tail_count[normalize(tail)] += 1
        if "." in sym.name:
            qual_count[normalize(sym.name)] += 1
        candidates.append((sid, sym, tail))

    for sid, sym, tail in candidates:
        line = lines.get(sym.path, [])
        evidence = line[sym.start - 1].strip()[:140] if 1 <= sym.start <= len(line) else ""
        if tail_count[normalize(tail)] == 1 and len(tail) >= MIN_KEY:
            graph.nodes.append(InterfaceNode(
                "api", normalize(tail), sym.path, sym.start, sid, evidence, "static"))
        if "." in sym.name and qual_count[normalize(sym.name)] == 1:
            graph.nodes.append(InterfaceNode(
                "api", normalize(sym.name), sym.path, sym.start, sid, evidence, "static"))

    graph.stats = summarize(graph)
    return graph


def _enclosing_class(tree, target):
    """target 所在的最近 ClassDef，但**只认类体直接子节点**。

    不进入函数体：`def f(self): msg1 = 'xxx'` 里的赋值是局部变量，
    不是类属性。A2 抓到的正是这一类（`ConfigItem` 的 `rootname`、
    `physical_constants` 的 `_value` 都出现在方法内）。
    实现方式是逐层下降时遇到 FunctionDef 就不再往下找。
    """
    found = []

    def visit(node, current):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef) or isinstance(child, ast.AsyncFunctionDef):
                continue                      # 不进入函数体
            if isinstance(child, ast.ClassDef):
                visit(child, child)
            elif isinstance(child, ast.Lambda):
                continue
            else:
                if child is target:
                    found.append(current)
                else:
                    visit(child, current)

    visit(tree, None)
    return found[0] if found else None


def summarize(graph):
    by_kind, resolved = defaultdict(int), defaultdict(int)
    for node in graph.nodes:
        by_kind[node.kind] += 1
        if node.target is not None:
            resolved[node.kind] += 1
    return {"nodes": len(graph.nodes), "by_kind": dict(by_kind),
            "resolved_by_kind": dict(resolved),
            "resolved": sum(resolved.values()),
            "distinct_resolved_keys": len(graph.by_key())}


# ---------------------------------------------------------------- 问题侧匹配

IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
BACKTICK_RE = re.compile(r"`([^`\n]{2,160})`")
QUOTED_RE = re.compile(r"[`'\"]([A-Za-z_][\w.\-/]{3,120})[`'\"]")
CALL_TAIL_RE = re.compile(r"\([^()]*\)\s*$")


def _strip_call(text):
    return CALL_TAIL_RE.sub("", text).strip()


def issue_tokens(text):
    """issue → 可匹配片段。四种形态，均不做语义猜测。

    backtick  反引号内原文 + 去调用括号形态
    quoted    引号内（含 `format='ascii.qdp'` 这类赋值右值）
    ident     标识符原样（保大小写），供 setting 精确匹配
    normalized 全文规范形，供 message 包含匹配
    """
    raw = {m.group(1).strip() for m in BACKTICK_RE.finditer(text)}
    back = {normalize(x) for x in raw} | {normalize(_strip_call(x)) for x in raw}
    back.discard("")
    quoted = {normalize(m.group(1)) for m in QUOTED_RE.finditer(text)}
    idents = {m.group(0) for m in IDENT_RE.finditer(text)}
    return {"backtick": back, "quoted": quoted, "ident": idents,
            "normalized": " ".join(text.split()).lower()}


def match_issue(graph, text, strict=True):
    """接口图 × issue → 命中节点。

    `api` / `attrkey` / `decorator` / `dispatch` / `regcall` 一律要求
    **受引号束缚的精确相等**——自由文本里的裸词不算，否则 `transform`、`run`
    这类常见词会把噪声当信号。

    `strict=False` 时额外允许「点号后缀」形态：token 为 `ascii.qdp`、key 为 `qdp`，
    视为命中。两个 token 集合都要查——`ascii.qdp` 这类在 issue 里常写在
    `format='ascii.qdp'` 的引号内，只查 backtick 会漏掉。
    这条放宽依赖 `模块.名` 的书写惯例，故只作对照报，判定用 strict。

    `message` 用全文包含；`setting` 用标识符原样精确匹配。
    """
    tokens = issue_tokens(text)
    keys = graph.by_key()
    hits = []
    for (kind, key), nodes in keys.items():
        if kind in ("api", "attrkey", "decorator", "dispatch", "regcall"):
            if key in tokens["backtick"] or key in tokens["quoted"]:
                hits.extend(nodes)
            elif not strict and any(
                    token.endswith("." + key) or token == key
                    for token in tokens["backtick"] | tokens["quoted"]):
                hits.extend(nodes)
        elif kind == "setting":
            if key in tokens["ident"]:
                hits.extend(nodes)
        elif kind == "message":
            if len(key) >= MIN_MESSAGE and key in tokens["normalized"]:
                hits.extend(nodes)
    return hits


# ---------------------------------------------------------------- 断言

def check_a1(repo, graph):
    """A1：每条 api 节点的键在全仓符号尾名中恰好出现 1 次。

    这条直接检验「唯一性纪律」是否真的被执行——若它恒真，说明统计口径错了。
    """
    tail_count = defaultdict(int)
    qual_count = defaultdict(int)
    for sym in repo.symbols.values():
        if sym.kind not in ("function", "method", "class"):
            continue
        tail = sym.name.rsplit(".", 1)[-1]
        if tail.startswith("_") or _is_test_path(sym.path):
            continue
        tail_count[normalize(tail)] += 1
        if "." in sym.name:
            qual_count[normalize(sym.name)] += 1
    failures = []
    for node in graph.nodes:
        if node.kind != "api":
            continue
        hits = tail_count[node.key] + qual_count[node.key]
        if hits != 1:
            failures.append((node.key, hits, node.path, node.line))
    return failures


def check_a2(graph, repo):
    """A2：attrkey 节点声明的目标类，必须真的是该赋值语句的**最近类体**。

    不检查「同一行含类名」——类名通常在定义行，赋值在类体内另一行，
    那会误报（实测 A2 首版就是这样把 `_value = 'test'` 全判成失败）。
    正确做法是重新解析源码，独立复算归属，再与节点声明的 target 比对。
    """
    failures = []
    wanted = {}
    for node in graph.nodes:
        if node.kind == "attrkey" and node.target is not None:
            wanted.setdefault((node.path, node.line), []).append(node)

    for path in {key[0] for key in wanted}:
        text = repo.source.get(path)
        if text is None:
            failures.append(("missing source", path))
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            failures.append(("unparsable", path))
            continue
        symbols_at = {}
        for sid, sym in repo.symbols.items():
            if sym.path == path:
                symbols_at.setdefault(sym.start, sid)

        for node in ast.walk(tree):
            # 只认赋值节点：同一源码行还有 Name / Constant 等节点，按行号匹配会把
            # 它们也算进来，导致「not a string assign」误报（A2 首版正是这个缺陷）。
            if not isinstance(node, ast.Assign):
                continue
            key = (path, node.lineno)
            if key not in wanted:
                continue
            if not (isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                failures.append(("not a string assign", key))
                continue
            enclosing = _enclosing_class(tree, node)
            expected = symbols_at.get(enclosing.lineno) if enclosing is not None else None
            for entry in wanted[key]:
                if expected != entry.target:
                    failures.append((entry.key, entry.target, expected))
    return failures


def check_a4(graph, repo):
    """A4：把命中键改成 `键 + "_nope"` 后，匹配器必须对全部条目返回空。

    与 017 的 A4 同源：证明匹配器有判别力，不是恒真。
    """
    failures = []
    for node in graph.nodes[:3000]:
        if node.target is None:
            continue
        fake = node.key + "_nope"
        probe = InterfaceGraph(nodes=[InterfaceNode(
            node.kind, fake, node.path, node.line, node.target, node.evidence, node.certainty)])
        # 用一个包含真实键的文本去测，必须不命中 fake
        text = f"See `{node.key}` for details."
        if match_issue(probe, text, strict=False):
            failures.append((node.kind, node.key))
    return failures


def check_a6(graph, text_that_must_not_hit="`__definitely_not_an_interface_key_xyz__`"):
    """A6：负对照——注入不存在于图的键后，match_issue 必须不命中。"""
    return match_issue(graph, text_that_must_not_hit, strict=False)
