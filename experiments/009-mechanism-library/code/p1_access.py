"""P1 权限底座：开放候选获取 + 结构关系查询 + 源码证据读取 + 统一成本账本。

设计目标
--------
P0（冻结池 `U_200`）把**信息权限**和**机制能力**混成了一个数：池外的目标一律
记为「机制的失败」，于是任何 P0 机制都只显示出三成多的能力。P1 提供 P0 缺失的
四种能力，让机制在其**真正需要的条件**下被评价。

四种能力
--------
1. 开放候选获取  `all_functions()` 给出全仓函数序（不截断到 200）；
                  `by_file()` / `by_name()` 允许按文件或符号名取候选。
2. 结构关系查询  `containment()` 类—函数包含关系（来自 `parent_evidence_id`）；
                  `imports_of()` / `importers_of()` 文件级 import 边（来自
                  `file_versions.payload.imports`）。
3. 源码证据读取  `read_function()` 返回真实函数体（按行切片）；
                  `read_lines()` 返回任意行区间；`signature_of()` 只取签名。
4. 统一成本账本  `Ledger` 记录检索、模型调用、源码阅读、词元与耗时。

**P1 没有的能力（必须如实标注）**
- **没有 call 图**：数据库 `evidence_units` 只有 `parent_evidence_id`（包含关系），
  `file_versions.imports` 只有文件级 import，**没有任何调用边**。故任何依赖
  调用图（caller/callee）的机制（如 Rivet 的 Utility Linking 一半、CoSIL 的
  调用图搜索）在 P1 下**仍无法忠实复现**。
- **没有符号引用边**（symbol-ref）：同文件内的符号引用需要解析，库里没有。
- **没有跨文件类型解析**：`imports` 只到 module 粒度，无法解析到具体符号。

这几条是数据本身的限制，不是实现取舍。依赖它们的机制必须降到 F2 或等待新数据源。

退化一致性（P1 的硬性验收条件）
----------------------------
**P1 的全部新增能力关闭时，结果必须与 P0 逐题一致。**
实现方式是 `P1World(enable=...)`：能力用开关控制，全关时 `all_functions()`
只返回与 `U_200` 相同的 200 条、`read_function()` 返回空、结构查询返回空。
`verify_p1_degenerate()` 逐题比对，用于证明后续收益来自机制而非底座漂移。

成本
----
实测（Lite 300，297 个唯一快照）：
  全仓内容合计 ≈ 4.11M token/快照 × 297 = **1220M token** → 全量编码不可行
  按需读取 ≈ 每次 10 函数 × 60 token = 600 token
            294 题 × 10 次查询 ≈ **1.76M token** → 可行
故 P1 **一律按需读取**，不提供全仓向量化接口。这不是偷懒，是唯一可行的口径：
若允许全仓编码，成本会回到 11 亿 token 量级，实验做不完，且与「机制是否有效」
这个科学问题无关。

用法
----
    from p1_access import P1World

    w = P1World("astropy__astropy-12907")
    w.build(terms)                 # 建全仓函数序（与 P0 同一实现，不截断）
    funcs = w.all_functions()      # 全仓，非 top-200
    body  = w.read_function(funcs[0])
    kids  = w.containment(funcs[0])
    imps  = w.imports_of(funcs[0]["path"])
    print(w.ledger.summary())
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DB = f"file:{ROOT / 'data/原始数据/repository_runtime_benchmark.sqlite3'}?mode=ro&immutable=1"


# ---------------------------------------------------------------- 成本账本
@dataclass
class Ledger:
    """统一成本账本。P1 的每一次读操作都必须在这里记账。

    为什么必须记：只说「机制 X 提升 3pp」而不报它多读了 50 倍源码，等于把
    成本藏起来。P0 机制零调用、零读取，其分数是「免费」的；P1 机制的分数
    必须配着成本一起看，否则不可比。
    """

    retrievals: int = 0        # 结构/索引查询次数
    gen_calls: int = 0         # 生成式模型调用次数
    embed_tokens: int = 0      # embedding token
    gen_prompt_tokens: int = 0
    gen_output_tokens: int = 0
    funcs_read: int = 0        # 读取的完整函数数
    lines_read: int = 0        # 读取的总行数
    chars_read: int = 0        # 读取的总字符数
    wall_s: float = 0.0

    @property
    def read_tokens(self) -> int:
        """按字符数 /4 粗估源码读取的 token 量。"""
        return self.chars_read // 4

    def add(self, **kw):
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError(f"Ledger 无字段 {k}")
            setattr(self, k, getattr(self, k) + v)

    def summary(self) -> dict:
        return {
            "retrievals": self.retrievals,
            "gen_calls": self.gen_calls,
            "embed_tokens": self.embed_tokens,
            "gen_prompt_tokens": self.gen_prompt_tokens,
            "gen_output_tokens": self.gen_output_tokens,
            "funcs_read": self.funcs_read,
            "lines_read": self.lines_read,
            "chars_read": self.chars_read,
            "read_tokens_est": self.read_tokens,
            "wall_s": round(self.wall_s, 3),
            "total_tokens_est": (self.read_tokens + self.embed_tokens
                                 + self.gen_prompt_tokens + self.gen_output_tokens),
        }


# ---------------------------------------------------------------- P1 世界
class P1World:
    """单题的全仓访问视图。

    与 `Pool`（P0 底座）的关系：**函数序用同一实现**，只是不截断到 200。
    这是退化一致性的前提——P0 的 top-200 必须恰好等于 P1 全仓序的前 200。
    """

    def __init__(self, iid: str, db: str = DB,
                 enable=("open_pool", "structure", "source"),
                 trace=None, query_mode=None):
        import pool as _P0
        self.iid = iid
        self.query_mode = query_mode or _P0.QUERY_MODE
        if self.query_mode not in _P0.QUERY_MODES:
            raise ValueError(f"未知 query_mode: {self.query_mode!r}")
        self.enable = set(enable)      # 可单独关闭，用于退化一致性测试
        self.ledger = Ledger()
        # 检查轨迹：**纯观察者**。None 表示不开（默认），开了也不改变任何行为。
        # 见 trace.py 的五条约束。只记录事实，判断槽位恒为 undetermined。
        self._trace = trace
        if trace is not None and getattr(trace, "iid", None) != iid:
            raise ValueError("trace.iid 与 world.iid 不一致")
        self._con = sqlite3.connect(db, uri=True)
        sid, repo = self._lookup(iid)
        self.snapshot_id = sid
        self.repo = repo
        self._load(sid)

    # ---------- 快照定位（复用 P0 的 002 缓存口径）----------
    @staticmethod
    def _lookup(iid):
        cache = ROOT / "runs/early-probes/002/20261108T0117-mtcensus/features_source.jsonl"
        with cache.open(encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if d.get("iid") == iid:
                    return d["snapshot_id"], d["repo"]
        raise KeyError(f"未找到 {iid} 的 snapshot")

    def _load(self, sid):
        cur = self._con.cursor()
        files = cur.execute(
            "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f ON f.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE '%.py'", (sid,)
        ).fetchall()
        units = cur.execute(
            "SELECT m.path, e.payload_json, e.evidence_id, e.unit_type "
            "FROM snapshot_file_memberships m "
            "JOIN evidence_units e ON e.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE '%.py' "
            "AND e.unit_type IN ('function','method','class')", (sid,)
        ).fetchall()

        self.paths, self.content, self.imports = [], {}, {}
        for path, pj in files:
            try:
                d = json.loads(pj)
            except Exception:
                continue
            c = d.get("content") or ""
            if not c:
                continue
            self.paths.append(path)
            self.content[path] = c
            self.imports[path] = [i.get("module") for i in (d.get("imports") or [])
                                  if isinstance(i, dict) and i.get("module")]

        # units: 只保留函数/方法（供候选），class 单独存（供包含关系）
        # 注意：`unit_type` 只在**表列**里，payload_json 中没有该键。
        # 早先按 `payload.get("unit_type")` 判定导致 class_of 恒空、
        # containment 全部返回 None——必须以列值 ut 为准。
        self.units_by_path = {}
        self.class_of = {}          # evidence_id -> payload（类）
        self.eid_of = {}            # (path, qname) -> evidence_id
        self.children_of = {}       # parent_evidence_id -> [unit]（**索引**）
        self.by_qname = {}          # (path, qualified_name) -> unit
        for path, pj, eid, ut in units:
            try:
                u = json.loads(pj)
            except Exception:
                continue
            u = dict(u)
            u["path"] = path
            u["evidence_id"] = eid
            u["unit_type"] = ut
            pid = u.get("parent_evidence_id")
            if pid:
                self.children_of.setdefault(pid, []).append(u)
            if ut == "class":
                self.class_of[eid] = u
            else:
                self.units_by_path.setdefault(path, []).append(u)
                self.eid_of[(path, u.get("qualified_name"))] = eid
                self.by_qname[(path, u.get("qualified_name"))] = u

        self._built = False
        self._by_id = {}

    # ---------- 1. 开放候选获取 ----------
    def build(self, q_terms, q_text: str | None = None):
        """建全仓函数序。**复用 pool.Pool.build 的同一实现**，只是不截断。

        退化一致性：P0 的 `pool(200)` 必须与 `all_functions()[:200]` 逐项相同。
        为做到这一点，这里直接调用 P0 的 build，然后取完整列表。

        `self._p0` 同时暴露给验证脚本使用——P0 视图就是同一个 Pool 的
        `pool(200)`，不需要再建一次索引。

        `query_mode` 由 P1World 构造参数决定，透传给 Pool。默认 single，
        与全部既有读数一致；multi 只在显式开启时生效，且此时需要 q_text。
        """
        import pool as P
        p = P.Pool(self.iid, query_mode=self.query_mode)
        p.build(q_terms, q_text=q_text)
        # P0 的 functions 已是全仓序（只截断在 pool() 里）
        self.functions = p.functions
        self._p0 = p
        self._built = True
        self._by_id = {(f["path"], f["qname"]): f for f in self.functions}
        return self

    def all_functions(self):
        """全仓函数序。**这是 P1 相对 P0 的核心放宽**。"""
        if "open_pool" in self.enable:
            self.ledger.add(retrievals=1)
            return self.functions
        # 能力关闭：退化为 P0 的 top-200
        self.ledger.add(retrievals=1)
        return self.functions[:200]

    def by_file(self, path):
        """取某文件内全部函数（P0 做不到：池内可能只剩几个）。"""
        if "open_pool" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        return [f for f in self.functions if f["path"] == path]

    def by_name(self, name):
        """按符号名精确/后缀匹配（P0 做不到：名字不在池内就查不到）。"""
        if "open_pool" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        n = name.lower()
        out = []
        for f in self.functions:
            q = (f.get("qname") or "").lower()
            if q == n or q.endswith("." + n) or q.endswith("_" + n):
                out.append(f)
        return out

    def function(self, path, qname):
        return self._by_id.get((path, qname))

    # ---------- 2. 结构关系查询 ----------
    def containment(self, func):
        """包含关系：该函数所属的类，以及该类内的兄弟函数。

        数据来源 `parent_evidence_id`。**没有调用边**——见模块 docstring。

        性能：用 `children_of` / `by_qname` 索引直接查，O(k) 而非 O(n)。
        早先用「遍历该文件全部 unit 找父类」的写法，对每题 2 万 unit 是 O(n²)，
        300 题 × 20 抽样跑近 2 小时才暴露——**能力可用性测试本身就是性能测试**。
        """
        if "structure" not in self.enable:
            return {"class": None, "siblings": []}
        self.ledger.add(retrievals=1)
        path, qn = func["path"], func["qname"]
        u = self.by_qname.get((path, qn))
        pid = u.get("parent_evidence_id") if u else None
        if not pid:
            return {"class": None, "siblings": []}
        cls = self.class_of.get(pid)
        if not cls:
            return {"class": None, "siblings": []}
        sibs = [s for s in self.children_of.get(pid, [])
                if s.get("qualified_name") != qn]
        return {
            "class": {"qname": cls.get("qualified_name"),
                      "start": cls.get("start_line"),
                      "end": cls.get("end_line")},
            "siblings": [{"qname": s.get("qualified_name"),
                          "start": s.get("start_line"),
                          "end": s.get("end_line"),
                          "path": path} for s in sibs],
        }

    def imports_of(self, path):
        """该文件 import 了哪些 module（文件级，非符号级）。"""
        if "structure" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        return list(self.imports.get(path) or [])

    def importers_of(self, module):
        """哪些文件 import 了这个 module（反向边）。需扫全库，成本记在账本里。"""
        if "structure" not in self.enable:
            return []
        self.ledger.add(retrievals=len(self.imports))
        return [p for p, mods in self.imports.items() if module in mods]

    # ---------- 3. 源码证据读取 ----------
    def read_lines(self, path, start, end, _op="read_lines", _func=None):
        """读任意行区间（1-based，闭区间）。

        **这是全模块唯一的源码内容出口，也是唯一的轨迹落点点。**
        `read_function` / `signature_of` / `compact_summary` 都经由这里，
        只是把 `_op` 与 `_func` 透传下来，用于在轨迹里标注这次读取属于哪个
        公开接口、针对哪个函数。二者**都不参与任何逻辑分支**。
        """
        if "source" not in self.enable:
            return ""
        self.ledger.add(retrievals=1)
        target = {"path": path}
        if _func:
            target["qname"] = _func.get("qname")
            target["start"] = _func.get("start")
            target["end"] = _func.get("end")

        def _miss(reason, span):
            if self._trace is not None:
                self._trace.record_access(_op, target=target, lines=span,
                                          reason=reason,
                                          budget_after=self.ledger.summary())

        c = self.content.get(path)
        if not c:
            _miss("no_content", (int(start), int(end)))
            return ""
        lines = c.splitlines()
        s = max(1, int(start))
        e = min(len(lines), int(end))
        if s > e:
            _miss("empty_span", (s, e))
            return ""
        out = "\n".join(lines[s - 1:e])
        self.ledger.add(lines_read=e - s + 1, chars_read=len(out))
        if self._trace is not None:
            self._trace.record_read(_op, target=target, lines=(s, e),
                                    content=out,
                                    budget_after=self.ledger.summary())
        return out

    def read_function(self, func, max_lines=None, _op="read_function"):
        """读真实函数体。P0 完全做不到（池内无函数体）。"""
        s, e = func.get("start"), func.get("end")
        if not s or not e:
            if self._trace is not None:
                self._trace.record_access(
                    _op, target={"path": func.get("path"),
                                 "qname": func.get("qname")},
                    reason="no_line_span",
                    budget_after=self.ledger.summary())
            return ""
        if max_lines:
            e = min(e, s + max_lines - 1)
        body = self.read_lines(func["path"], s, e, _op=_op, _func=func)
        if body:
            self.ledger.add(funcs_read=1)
        return body

    def signature_of(self, func):
        """只取签名（定义行到冒号行），用于 Rivet 的表示阶梯。

        注意：这是「从真实源码截取签名」，不是重新解析 AST。
        """
        if "source" not in self.enable:
            return ""
        self.ledger.add(retrievals=1)
        body = self.read_function(func, max_lines=6, _op="signature_of")
        if not body:
            return ""
        lines = body.splitlines()
        out = []
        for ln in lines:
            out.append(ln)
            if ln.rstrip().endswith(":"):
                break
        return "\n".join(out)

    def compact_summary(self, func, n_lines=3):
        """紧凑摘要：签名 + 前 n 行 docstring/主体。对应 Rivet 的 compact summary。

        **这是本框架的近似**，论文未写 compact summary 的具体生成方式
        （见核心操作清单的存疑项）。故凡使用它的机制不得定级 F1。

        注意：本方法会**真的读两次源码**（签名一次、主体一次），轨迹里就记两条。
        这是如实记录，不做合并——合并会让「读了多少」失真。
        """
        sig = self.signature_of(func)
        body = self.read_function(func, max_lines=12, _op="compact_summary")
        if not body:
            return sig
        rest = body.splitlines()
        i = 0
        while i < len(rest) and rest[i].rstrip().endswith(":"):
            i += 1
        tail = [x for x in rest[i:] if x.strip()][:n_lines]
        return (sig + "\n" + "\n".join(tail)).strip()

    # ---------- 生命周期 ----------
    def close(self):
        """释放连接**以及**共享快照缓存。

        **必须清 `Pool._cache`**：`pool.Pool._cache` 是类级字典，按 snapshot_id
        缓存整个快照的文件内容与分词（单快照可达数十 MB）。Lite 300 有 **297 个
        唯一快照**，全跑一遍若不清理，进程会累积到十几 GB。
        2026-11-09 实测：300 题跑到 250 题时 RSS 17.7 GB、系统可用内存仅 0.2 GB，
        濒临 OOM。这不是小问题，是**必须**的清理。

        清掉的代价是同一快照被多次使用时需重建；但 Lite 300 里
        每快照对应题数中位数为 1，复用收益本来就极小。
        """
        try:
            self._con.close()
        except Exception:
            pass
        try:
            import pool as _P
            _P.Pool._cache.clear()
        except Exception:
            pass
        # 断开自身对快照数据的大引用，便于 GC 回收
        self.content = {}
        self.imports = {}
        self.units_by_path = {}
        self.children_of = {}
        self.class_of = {}
        self.by_qname = {}
        self._p0 = None

    # ---------- 声明 ----------
    CAPABILITIES = {
        "open_pool": "全仓函数序、按文件/符号名取候选（P0 只有 top-200）",
        "structure": "类—函数包含关系、文件级 import 边（**无调用边**）",
        "source": "真实函数体、任意行区间、签名、紧凑摘要（P0 无函数体）",
    }

    NOT_AVAILABLE = {
        "call_graph": "库中无任何调用边，依赖 caller/callee 的机制无法在 P1 忠实复现",
        "symbol_ref": "无符号引用边，同文件符号引用需自行解析",
        "cross_file_symbol": "imports 只到 module 粒度，无法解析到具体符号",
    }
