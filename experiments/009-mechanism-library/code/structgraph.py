"""结构图：从 DB 快照 payload 构造文件级 / 类级 / 函数级关系。

为什么需要这个模块
--------------------
仓库级定位在文件层用 4 路 RRF（内容 BM25 / 路径 BM25 / 符号匹配 / PRF）排序。
要研究「高词面相关但无修复责任」的干扰文件，词面信号不够——需要结构关系
判断两个文件之间是否存在责任转移线索（谁 import 谁、谁继承谁、谁调用谁）。

DB 里没有独立边表（scripts/2026-11-09-db-edge-probe.py 已证实），但有两样可用：
  1. file_versions.payload_json 的 imports 字段（list of declared_at_line + module）
  2. evidence_units.payload_json（unit_type 为 class / function / method，
     带 qualified_name / symbol / start_line / end_line）
本模块只读这两样与文件正文，零 gold、零模型调用、零网络。

三类边的可靠度
--------------
  import 边      高可靠。DB 已解析过 import 语句，只需把 module 串映射到 path。
                 相对导入（点开头）按 PEP 328 从源文件所在包解析。
  inherit 边     中等。从 class X(A, B) 的第一个括号取基类名，再在同 repo 内
                 按唯一同名类解析。多继承解析、条件定义、动态基类会漏。
  call 边        启发式。AST 遍历函数体取 Call 节点的被调名，再解析到目标函数；
                 同名多处一律记不可解析，不猜。解析失败率必须报。

接口（下游脚本直接用）
----------------------
    g = StructGraph(pool)          # pool 是已 build 的 pool.Pool
    g.file_imports(path)           # list[str]  原样 module 串
    g.import_edges()               # [(src_path, dst_path)]  两端都在 pool 内的
    g.importers_of(path)           # list[str]
    g.class_bases(path)            # {qname: [base_name, ...]}
    g.inherit_edges()              # [(child_qname, base_qname)]
    g.callees_of(path, qname)      # list[str] 未解析的被调名
    g.call_edges(resolve=True)     # [((sp, sq), (dp, dq))]
    g.relation(a_path, b_path)     # dict，见 docstring
    g.stats()                      # dict，覆盖率与解析成功率

审计纪律
--------
本模块所有解析不出来的地方都计数，不静默丢弃：
  imports_unresolved    module 串映射不到 pool 内 path 的次数
  ast_parse_failed      ast.parse 失败的函数或类数（会回退到正则并单独计数）
  inherit_unresolved    基类名在同 repo 内找不到唯一匹配的次数
  call_unresolved       被调名找不到唯一目标函数的次数（含同名多处）
这些数必须随结果一起报，否则会把解析失败读成不存在关系。
"""
from __future__ import annotations

import ast
import json
import re
import sqlite3
import textwrap
from functools import lru_cache

import pool as _pool

# 单元源码最长取多少行做 AST 解析。unit 的 end_line 偶有异常大的值，
# 直接切片会拖慢 ast.parse；超过此值时按此上限截断并计数。
MAX_UNIT_LINES = 4000

# 正则回退：匹配名字后跟左括号。
_CALL_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")

_KEYWORDS = frozenset(
    "if else elif for while with try except finally return yield assert del "
    "raise import from as pass lambda not and or in is class def global "
    "nonlocal await async".split()
)

_BUILTINS = frozenset(
    "print len range str int float bool list dict set tuple sorted sum min max "
    "any all enumerate zip map filter isinstance issubclass getattr setattr "
    "hasattr super type object repr format open iter next abs round id hash "
    "Exception ValueError TypeError KeyError RuntimeError AttributeError "
    "NotImplementedError StopIteration".split()
)


# ---------------------------------------------------------------- DB 读取
@lru_cache(maxsize=8)
def _load_snapshot_payload(db_uri, snapshot_id):
    """读一个 snapshot 的全部文件 payload，返回 {path: {content, imports}}。

    用 lru_cache 按 snapshot_id 缓存。Lite 里同一 repo 的多题共用一个快照，
    每题重开连接会把 2000 多个文件的 payload 反复读一遍，代价明显。
    DB 以 mode=ro and immutable=1 打开，只读无锁。
    """
    con = sqlite3.connect(db_uri, uri=True)
    try:
        cur = con.cursor()
        rows = cur.execute(
            "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f ON f.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE ?",
            (snapshot_id, "%.py")).fetchall()
    finally:
        con.close()
    out = {}
    for path, pj in rows:
        try:
            d = json.loads(pj)
        except Exception:
            continue
        out[path] = {
            "content": d.get("content") or "",
            "imports": list(d.get("imports") or []),
        }
    return out


@lru_cache(maxsize=8)
def _load_class_units(db_uri, snapshot_id):
    """读一个 snapshot 的全部 class 单元，返回 {path: [unit, ...]}。

    unit 字段：qualified_name / symbol / start_line / end_line。
    只取 unit_type 为 class 的；function 与 method 由 pool.units_by_path 提供。
    """
    con = sqlite3.connect(db_uri, uri=True)
    try:
        cur = con.cursor()
        rows = cur.execute(
            "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
            "JOIN evidence_units e ON e.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE ? AND e.unit_type = ?",
            (snapshot_id, "%.py", "class")).fetchall()
    finally:
        con.close()
    by_path = {}
    for path, pj in rows:
        try:
            d = json.loads(pj)
        except Exception:
            continue
        by_path.setdefault(path, []).append(d)
    return by_path


def _module_to_paths(module, src_path, path_set, pkg_index):
    """把 import 的 module 串映射成 pool 内的 path 列表。

    解析规则（按优先级）：
      1. 相对导入（点开头）：按 PEP 328 相对源文件所在包解析。
         一个点是当前包，两个点是上一级，依此类推。
      2. 绝对导入：module 直接等于某 path 去扩展名，或等于某 __init__ 所在包。
      3. 绝对导入但带 repo 前缀：如 src 布局下 repo 名作前缀，去掉后重试。

    返回空列表表示解析不到——调用方必须计数，不能当「没有关系」。
    """
    if not module:
        return []
    cands = []
    if module.startswith("."):
        # 相对导入：计算源文件所在包
        dots = len(module) - len(module.lstrip("."))
        rest = module[dots:]
        parts = src_path.split("/")[:-1]  # 去掉文件名，得到所在目录
        # 一个点 = 当前目录；n 个点 = 上溯 n-1 级
        up = dots - 1
        if up > 0:
            if up >= len(parts):
                return []
            parts = parts[: len(parts) - up]
        base = "/".join(parts)
        rel = rest.replace(".", "/") if rest else ""
        for suffix in ("/" + rel + ".py" if rel else "",
                       "/" + rel + "/__init__.py" if rel else ""):
            p = base + suffix
            if p in path_set:
                cands.append(p)
        if cands:
            return cands
        # 包目录本身（rest 为空或指向目录）
        p_dir = (base + "/" + rel).strip("/")
        p = p_dir + "/__init__.py" if p_dir else base + "/__init__.py"
        if p in path_set:
            return [p]
        return []

    dotted = module.replace(".", "/")
    for p in (dotted + ".py", dotted + "/__init__.py"):
        if p in path_set:
            cands.append(p)
    if cands:
        return cands
    # src 布局：去掉首段 repo 名再试
    if "/" in dotted:
        rest = dotted.split("/", 1)[1]
        for p in (rest + ".py", rest + "/__init__.py"):
            if p in path_set:
                cands.append(p)
    if cands:
        return cands
    # 兜底：按包名后缀匹配（可能多处命中，全部返回）
    tail = dotted.split("/")[-1]
    for idx_key, ps in pkg_index.items():
        if idx_key == dotted or idx_key.endswith("/" + dotted):
            for p in ps:
                if p not in cands:
                    cands.append(p)
    return cands


# ---------------------------------------------------------------- 主类
class StructGraph:
    """三类结构关系的只读视图。构造后所有查询都命中已加载的缓存。"""

    def __init__(self, pool):
        """pool：已 build 的 pool.Pool 实例。

        这里不重新读文件内容——pool 已把每文件的 token 行缓存在 line_cache，
        但 AST 解析需要原文，故另从 DB payload 取 content（同一快照只取一次）。
        """
        self.pool = pool
        self.iid = getattr(pool, "iid", None)
        self.snapshot_id = getattr(pool, "snapshot_id", None)
        if not self.snapshot_id:
            raise ValueError("pool 缺少 snapshot_id；请先用 pool.Pool(iid) 构造")

        self.db_uri = getattr(_pool, "DB", None)
        if not self.db_uri:
            raise ValueError("pool 模块缺少 DB 常量")

        self.paths = list(getattr(pool, "paths", []) or [])
        self.path_set = set(self.paths)
        self._payload = _load_snapshot_payload(self.db_uri, self.snapshot_id)
        self._class_units = _load_class_units(self.db_uri, self.snapshot_id)

        # 审计计数。所有解析失败都必须落到这里。
        self._cnt = {
            "imports_total": 0,
            "imports_unresolved": 0,
            "ast_parse_failed": 0,
            "regex_fallback_used": 0,
            "inherit_unresolved": 0,
            "call_unresolved": 0,
            "call_builtin_skipped": 0,
            "unit_sliced": 0,
        }

        # 包名 -> path 的索引（绝对导入兜底用）
        self._pkg_index = {}
        for p in self.paths:
            if p.endswith("/__init__.py"):
                key = p[: -len("/__init__.py")]
            elif p.endswith(".py"):
                key = p[:-3]
            else:
                continue
            self._pkg_index.setdefault(key, []).append(p)

        # 函数符号索引：(path, 尾段名) -> [qname]；以及全局尾段名 -> [(path, qname)]
        self._func_by_tail = {}
        self._func_global_tail = {}
        for path, units in (getattr(pool, "units_by_path", {}) or {}).items():
            for u in units:
                qn = u.get("qualified_name") or u.get("symbol") or ""
                if not qn:
                    continue
                tail = qn.split(".")[-1]
                self._func_by_tail.setdefault((path, tail), []).append(qn)
                self._func_global_tail.setdefault(tail, []).append((path, qn))

        # 类名索引：尾段名 -> [(path, qname)]
        self._class_by_tail = {}
        for path, units in self._class_units.items():
            for u in units:
                qn = u.get("qualified_name") or u.get("symbol") or ""
                if not qn:
                    continue
                tail = qn.split(".")[-1]
                self._class_by_tail.setdefault(tail, []).append((path, qn))

        self._imports_cache = None
        self._inherit_cache = None
        self._call_cache = None

    # ---------------- 源码切片
    def _file_content(self, path):
        d = self._payload.get(path)
        return (d or {}).get("content") or ""

    def _slice_lines(self, path, start, end):
        """按 1-based 行号切片。start/end 来自 unit 的 start_line/end_line。"""
        content = self._file_content(path)
        if not content:
            return ""
        lines = content.splitlines()
        try:
            s = max(1, int(start))
            e = int(end)
        except (TypeError, ValueError):
            return ""
        if e < s:
            return ""
        if e - s + 1 > MAX_UNIT_LINES:
            e = s + MAX_UNIT_LINES - 1
            self._cnt["unit_sliced"] += 1
        src = "\n".join(lines[s - 1 : e])
        # **必须 dedent**：method 单元的切片保留了类内缩进，直接 ast.parse
        # 会抛 IndentationError。实测 django 快照 21971/23448 次解析失败，
        # 几乎全是这个原因（不是源码语法错误）。
        return textwrap.dedent(src)

    # ---------------- 文件级：import
    def file_imports(self, path):
        """该文件 import 的 module 字符串，原样返回（不做路径解析）。"""
        d = self._payload.get(path)
        if not d:
            return []
        return [str(it.get("module") or "") for it in d.get("imports") or []
                if it.get("module")]

    def _import_pairs_raw(self):
        """(src_path, module) 的平铺列表，并累积审计计数。"""
        if self._imports_cache is not None:
            return self._imports_cache
        pairs, resolved = [], []
        for path in self.paths:
            for mod in self.file_imports(path):
                self._cnt["imports_total"] += 1
                pairs.append((path, mod))
                dsts = _module_to_paths(mod, path, self.path_set, self._pkg_index)
                if not dsts:
                    self._cnt["imports_unresolved"] += 1
                    continue
                for dst in dsts:
                    if dst != path:
                        resolved.append((path, dst))
        self._imports_cache = (pairs, resolved)
        return self._imports_cache

    def import_edges(self):
        """(src_path, dst_path)，只保留两端都在 pool.paths 里的边，去重后排序。"""
        _pairs, resolved = self._import_pairs_raw()
        seen = set()
        out = []
        for a, b in resolved:
            if a in self.path_set and b in self.path_set and (a, b) not in seen:
                seen.add((a, b))
                out.append((a, b))
        out.sort()
        return out

    def importers_of(self, path):
        """谁 import 了我。按 module 到 path 的反查结果给出。"""
        return sorted({a for a, b in self.import_edges() if b == path})

    # ---------------- 类级：继承
    def class_bases(self, path):
        """{class_qname: [base_name, ...]}。基类名保持源码里的写法，不做解析。"""
        out = {}
        for u in self._class_units.get(path) or []:
            qn = u.get("qualified_name") or u.get("symbol") or ""
            if not qn:
                continue
            src = self._slice_lines(path, u.get("start_line"), u.get("end_line"))
            out[qn] = _parse_class_bases(src, qn.split(".")[-1])
        return out

    def inherit_edges(self):
        """(child_qname, base_qname)，只保留能在同 repo 内解析到唯一点的。

        解析规则：基类名尾段 -> 若全 repo 内唯一命中则给出；
        多处命中记 inherit_unresolved，不猜。
        """
        if self._inherit_cache is not None:
            return self._inherit_cache
        edges = []
        for path in self.paths:
            for child, bases in self.class_bases(path).items():
                for base in bases:
                    tail = base.split(".")[-1].split("[")[0].strip()
                    if not tail or not tail[:1].isalpha() and tail[:1] != "_":
                        continue
                    hits = self._class_by_tail.get(tail) or []
                    uniq = sorted({h[1] for h in hits})
                    if len(uniq) == 1 and uniq[0] != child:
                        edges.append((child, uniq[0]))
                    elif len(uniq) > 1:
                        self._cnt["inherit_unresolved"] += 1
                    else:
                        # 内建基类或跨 repo 基类，不计数为 unresolved
                        pass
        seen = set()
        out = []
        for a, b in edges:
            if (a, b) not in seen:
                seen.add((a, b))
                out.append((a, b))
        out.sort()
        self._inherit_cache = out
        return out

    # ---------------- 函数级：调用
    def _units_of(self, path):
        return (getattr(self.pool, "units_by_path", {}) or {}).get(path) or []

    def _callee_names(self, path, unit):
        """取一个函数单元里的被调名。优先 AST，失败回退正则并计数。"""
        src = self._slice_lines(path, unit.get("start_line"), unit.get("end_line"))
        if not src.strip():
            return []
        names = []
        try:
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    if isinstance(f, ast.Name):
                        names.append(f.id)
                    elif isinstance(f, ast.Attribute):
                        names.append(f.attr)
        except Exception:
            self._cnt["ast_parse_failed"] += 1
            self._cnt["regex_fallback_used"] += 1
            for m in _CALL_RE.finditer(src):
                names.append(m.group(1))
        out = []
        for n in names:
            if not n or n in _KEYWORDS:
                continue
            if n in _BUILTINS:
                self._cnt["call_builtin_skipped"] += 1
                continue
            out.append(n)
        return out

    def callees_of(self, path, qname):
        """该函数的被调名列表（未解析、去重、保持首次出现序）。"""
        for u in self._units_of(path):
            qn = u.get("qualified_name") or u.get("symbol") or ""
            if qn == qname:
                seen = set()
                out = []
                for n in self._callee_names(path, u):
                    if n in seen:
                        continue
                    seen.add(n)
                    out.append(n)
                return out
        return []

    def _resolve_callee(self, src_path, name):
        """把被调名解析到 ((path, qname)) 或 None。

        顺序：同文件内尾段名唯一命中 > 全 repo 内尾段名唯一命中。
        同文件内多处命中视为不可解析（可能有同名嵌套函数）。
        全 repo 多处命中一律不可解析——不猜。
        """
        same = self._func_by_tail.get((src_path, name)) or []
        if len(same) == 1:
            return (src_path, same[0])
        if len(same) > 1:
            return None
        glob = self._func_global_tail.get(name) or []
        uniq = sorted({g for g in glob})
        if len(uniq) == 1:
            return uniq[0]
        return None

    def call_edges(self, resolve=True):
        """[((src_path, src_qname), (dst_path, dst_qname))]。

        resolve=False 时只返回被调名解析不到的部分会被丢弃；
        无论哪种，解析失败都计入 call_unresolved。
        """
        if self._call_cache is not None:
            return self._call_cache
        edges = []
        for path in self.paths:
            for u in self._units_of(path):
                qn = u.get("qualified_name") or u.get("symbol") or ""
                if not qn:
                    continue
                for name in self._callee_names(path, u):
                    if not resolve:
                        edges.append(((path, qn), ("", name)))
                        continue
                    dst = self._resolve_callee(path, name)
                    if dst is None:
                        self._cnt["call_unresolved"] += 1
                        continue
                    if dst == (path, qn):
                        # 自递归不算跨函数边
                        continue
                    edges.append(((path, qn), dst))
        seen = set()
        out = []
        for e in edges:
            if e not in seen:
                seen.add(e)
                out.append(e)
        out.sort()
        self._call_cache = out
        return out

    # ---------------- 汇总关系（下游主要入口）
    def relation(self, a_path, b_path):
        """a 与 b 之间的结构关系。

        返回：
          import       a 是否 import b
          imported_by  b 是否 import a
          same_module_dir  a 与 b 在同一包目录下（dirname 相同）
          calls        a 里有多少函数调用了 b 里的符号
          called_by    b 里有多少函数调用了 a 里的符号
          inherits     a 里有类继承自 b 里的类
          inherited_by b 里有类继承自 a 里的类

        注意：calls/called_by 是**函数对**的计数，同一对 (f,g) 只算一次。
        这些计数依赖 call_edges 的符号解析，同名多处会被丢弃，故是下界。
        """
        if not a_path or not b_path:
            return {k: (0 if k in ("calls", "called_by") else False)
                    for k in ("import", "imported_by", "same_module_dir",
                              "calls", "called_by", "inherits", "inherited_by")}
        imp = set(self.import_edges())
        calls = self.call_edges(resolve=True)
        inh = set(self.inherit_edges())

        # 同文件对（a_path == b_path）时，calls 与 called_by 会因自反关系而重复，
        # 语义上也不该问「a 调用了 b」——两个文件属性相同。此时两者都记 0，
        # 由 same_module_dir 表达「同目录」这一事实。
        if a_path == b_path:
            a_funcs = b_funcs = set()
        else:
            a_funcs = {(a_path, (u.get("qualified_name") or u.get("symbol") or ""))
                       for u in self._units_of(a_path)}
            b_funcs = {(b_path, (u.get("qualified_name") or u.get("symbol") or ""))
                       for u in self._units_of(b_path)}
        a_cls = {(a_path, (u.get("qualified_name") or u.get("symbol") or ""))
                 for u in (self._class_units.get(a_path) or [])}
        b_cls = {(b_path, (u.get("qualified_name") or u.get("symbol") or ""))
                 for u in (self._class_units.get(b_path) or [])}

        n_ab = len({e for e in calls if e[0] in a_funcs and e[1] in b_funcs})
        n_ba = len({e for e in calls if e[0] in b_funcs and e[1] in a_funcs})
        dh_a = a_path.rsplit("/", 1)[0] if "/" in a_path else ""
        dh_b = b_path.rsplit("/", 1)[0] if "/" in b_path else ""

        return {
            "import": (a_path, b_path) in imp,
            "imported_by": (b_path, a_path) in imp,
            "same_module_dir": dh_a == dh_b,
            "calls": n_ab,
            "called_by": n_ba,
            "inherits": any((ca[1], cb[1]) in inh for ca in a_cls for cb in b_cls),
            "inherited_by": any((cb[1], ca[1]) in inh for ca in a_cls for cb in b_cls),
        }

    # ---------------- 审计汇总
    def stats(self):
        """覆盖率与解析成功率。**必须随结果一起报。**"""
        self._import_pairs_raw()
        imp_edges = self.import_edges()
        inh_edges = self.inherit_edges()
        call_edges = self.call_edges(resolve=True)

        n_files = len(self.paths)
        n_with_imp = sum(1 for p in self.paths if self.file_imports(p))
        n_units = sum(len(self._units_of(p)) for p in self.paths)
        n_class = sum(len(v) for v in self._class_units.values())
        n_class_with_base = 0
        for path in self.paths:
            n_class_with_base += sum(1 for bs in self.class_bases(path).values() if bs)

        c = dict(self._cnt)
        tot_imports = c["imports_total"]
        tot_calls = len(call_edges) + c["call_unresolved"]
        return {
            "snapshot_id": self.snapshot_id,
            "iid": self.iid,
            "n_files": n_files,
            "n_files_with_imports": n_with_imp,
            "imports_total_statements": tot_imports,
            "imports_unresolved": c["imports_unresolved"],
            "import_resolve_rate": (round(1 - c["imports_unresolved"] / tot_imports, 4)
                                    if tot_imports else None),
            "n_import_edges": len(imp_edges),
            "n_class_units": n_class,
            "n_class_with_base": n_class_with_base,
            "n_inherit_edges": len(inh_edges),
            "inherit_unresolved": c["inherit_unresolved"],
            "n_func_units": n_units,
            "ast_parse_failed": c["ast_parse_failed"],
            "regex_fallback_used": c["regex_fallback_used"],
            "n_call_edges": len(call_edges),
            "call_unresolved": c["call_unresolved"],
            "call_resolve_rate": (round(len(call_edges) / tot_calls, 4)
                                  if tot_calls else None),
            "call_builtin_skipped": c["call_builtin_skipped"],
            "unit_sliced": c["unit_sliced"],
        }


def _parse_class_bases(src, class_name):
    """从类源码里取基类名列表。优先 AST，失败回退正则。

    只取该类自身那一行（class X(...) ），不进入方法体，避免把方法里的
    调用误当基类。
    """
    if not src.strip():
        return []
    try:
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                out = []
                for b in node.bases:
                    out.extend(_dotted_names(b))
                return out
        # 类名对不上（切片可能从装饰器开始），退而取第一个 ClassDef
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                out = []
                for b in node.bases:
                    out.extend(_dotted_names(b))
                return out
        return []
    except Exception:
        m = re.search(r"^\s*class\s+[A-Za-z_][A-Za-z0-9_]*\s*\(([^)]*)\)",
                      src, re.MULTILINE)
        if not m:
            return []
        out = []
        for part in m.group(1).split(","):
            name = part.split("=")[0].strip()
            if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", name):
                out.append(name)
        return out


def _dotted_names(node):
    """把 AST 基类节点转成名字串列表（支持 Name / Attribute / Subscript）。"""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        parts = []
        cur = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return [".".join(reversed(parts))] if parts else []
    if isinstance(node, ast.Subscript):
        return _dotted_names(node.value)
    return []


# ---------------------------------------------------------------- 自检
def _selfcheck():
    """对 3 个 iid 打印覆盖率、解析成功率与 relation 样例。

    必须 finally 关 world：P1World 的 close 会清 class 级 Pool._cache，
    不清会把整仓文件内容留在内存里，连跑几题就 OOM。
    """
    import sys

    import evaluate as E
    import p1_access as P1
    import pool as P0

    prefer = ["astropy__astropy-12907", "django__django-11099",
              "sympy__sympy-20590"]
    try:
        lite = P0.lite_ids()
    except Exception:
        lite = set()
    iids = [x for x in prefer if not lite or x in lite]
    if not iids:
        iids = sorted(lite)[:3]
    if not iids:
        print("没有可用 iid")
        return 1

    for iid in iids:
        print("=" * 78)
        print("iid:", iid)
        print("=" * 78)
        w = None
        try:
            terms, _text = P0.issue_terms(iid)
            w = P1.P1World(iid)
            w.build(terms)
            g = StructGraph(w._p0)
            s = g.stats()
            print("  文件数                    %d" % s["n_files"])
            print("  有 imports 的文件数        %d" % s["n_files_with_imports"])
            print("  import 语句总数            %d" % s["imports_total_statements"])
            print("  import 解析失败            %d (解析率 %s)" % (
                  s["imports_unresolved"], s["import_resolve_rate"]))
            print("  import 边数                %d" % s["n_import_edges"])
            print("  class 单元数               %d" % s["n_class_units"])
            print("  有基类的 class             %d" % s["n_class_with_base"])
            print("  inherit 边数               %d (不可解析 %d)" % (
                  s["n_inherit_edges"], s["inherit_unresolved"]))
            print("  函数单元数                 %d" % s["n_func_units"])
            print("  ast 解析失败               %d (正则回退 %d)" % (
                  s["ast_parse_failed"], s["regex_fallback_used"]))
            print("  call 边数                  %d (解析率 %s)" % (
                  s["n_call_edges"], s["call_resolve_rate"]))
            print("  call 不可解析              %d" % s["call_unresolved"])
            print("  内建被跳过                 %d" % s["call_builtin_skipped"])
            print("  超长单元截断               %d" % s["unit_sliced"])

            # relation 样例优先用**确实有关系**的文件对，否则随机对全是 false，
            # 看不出函数是否工作。先取 import 边，再补一条同目录对做对照。
            paths = list(g.paths)
            sample = []
            imp_e = g.import_edges()
            for a, b in imp_e[:2]:
                sample.append((a, b, "import 边"))
            inh_e = g.inherit_edges()
            if inh_e:
                # 从 inherit 边找一条对应的文件对
                child_q = inh_e[0][0]
                for pa in paths:
                    if child_q.split(".")[-1] in {
                            (u.get("qualified_name") or "").split(".")[-1]
                            for u in (g._class_units.get(pa) or [])}:
                        pb = next((x for x in paths if x != pa
                                   and x.rsplit("/", 1)[0] == pa.rsplit("/", 1)[0]),
                                  paths[0] if paths[0] != pa else paths[-1])
                        sample.append((pa, pb, "同目录对（inherit 参照）"))
                        break
            while len(sample) < 3 and len(paths) >= 2:
                sample.append((paths[len(sample)], paths[-(len(sample) + 1)],
                               "任意对"))
            print()
            print("  relation() 样例:")
            for a, b, why in sample:
                r = g.relation(a, b)
                print("    [%s]" % why)
                print("      %s" % a)
                print("      -> %s" % b)
                print("      %s" % json.dumps(r, ensure_ascii=False))
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print("  [error] %s: %s" % (type(exc).__name__, exc))
        finally:
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(_selfcheck())
