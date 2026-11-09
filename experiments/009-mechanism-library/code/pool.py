"""机制库公共底座：候选池与数据结构。

设计原则
--------
1. **池内计算**：全仓 embedding 需 11 亿 token（不可行），池内仅为其 1.3%。
   所有机制一律先在冻结的 BM25 池内工作。
2. **口径唯一**：池口径与 004/005 的 `U_200` 完全一致，保证与既有结果可比。
3. **零 oracle**：本模块不接收 ground truth；gold 只在评测阶段由 `evaluate.py` 读取。

复用既有实现
------------
`BM25` / `rrf` / `tokenize_text` / `tokenize_lines` / `slice_tokens` 直接取自
`experiments/004-full-coverage-necessity/code/coverage004.py`，不重写，
以保证与 001–007 的排序逐位一致。

用法
----
    from pool import Pool
    p = Pool("astropy__astropy-12907")
    p.files          # [path, ...] 按 S0 顺序
    p.functions      # [{"path","qname","s0_rank","in_file_rank","body_tokens"}]
    p.pool(top=200)  # 冻结池内的函数（供机制消费）
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DB = f"file:{ROOT / 'data/原始数据/repository_runtime_benchmark.sqlite3'}?mode=ro&immutable=1"
LITE = ROOT / "data/处理数据/公开基准/swebenchlitevalidated.json"

_cov = SourceFileLoader(
    "coverage004",
    str(ROOT / "experiments/004-full-coverage-necessity/code/coverage004.py"),
).load_module()

tokenize_text = _cov.tokenize_text
tokenize_lines = _cov.tokenize_lines
slice_tokens = _cov.slice_tokens
BM25 = _cov.BM25
rrf = _cov.rrf

POOL_DEFAULT = 200


def lite_ids():
    return set(json.loads(LITE.read_text(encoding="utf-8"))["instance_ids"])


class Pool:
    """单题的文件索引与函数索引，按 S0 顺序冻结。"""

    def __init__(self, iid: str, db: str = DB):
        self.iid = iid
        self._con = sqlite3.connect(db, uri=True)
        cur = self._con.cursor()
        sid, repo = self._lookup(cur, iid)
        self.snapshot_id = sid
        self.repo = repo

        (self.paths, self.line_cache, self.counters,
         self.lengths, self.units_by_path) = self._fetch_snapshot(sid)
        self._q = None

    @staticmethod
    def _lookup(cur, iid):
        """iid 到 snapshot 的映射：优先 002 缓存，否则按 repo+commit 查库。"""
        cache = ROOT / "runs/002/20261108T0117-mtcensus/features_source.jsonl"
        if cache.exists():
            with cache.open(encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    if d.get("iid") == iid:
                        return d["snapshot_id"], d["repo"]
        raise KeyError(f"未找到 {iid} 的 snapshot（需要 002 缓存）")

    # ---------- 快照缓存（跨题复用：Lite 中同一 repo 的多题常共用一个快照）----------
    _cache: dict = {}

    def _fetch_snapshot(self, sid):
        """读取并缓存某 snapshot 的文件内容与函数单元。"""
        if sid in Pool._cache:
            return Pool._cache[sid]
        cur = self._con.cursor()
        files = cur.execute(
            "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f ON f.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE '%.py'", (sid,)
        ).fetchall()
        units = cur.execute(
            "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
            "JOIN evidence_units e ON e.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path LIKE '%.py' "
            "AND e.unit_type IN ('function','method')", (sid,)
        ).fetchall()
        by_path = {}
        for path, pj in units:
            by_path.setdefault(path, []).append(json.loads(pj))
        paths, line_cache, counters, lengths = [], {}, [], []
        for path, pj in files:
            try:
                content = json.loads(pj).get("content") or ""
            except Exception:
                continue
            if not content:
                continue
            rows = tokenize_lines(content)
            if not rows:
                continue
            paths.append(path)
            line_cache[path] = rows
            counters.append(Counter(t for _, toks in rows for t in toks))
            lengths.append(sum(len(toks) for _, toks in rows))
        Pool._cache[sid] = (paths, line_cache, counters, lengths, by_path)
        return Pool._cache[sid]

    # ---------- 检索 ----------
    def build(self, q_terms):
        """构建 S0 文件序与全仓函数序。q_terms 为 issue 词项列表。"""
        self._q = q_terms
        qset = set(q_terms)
        bm1 = BM25(self.counters, self.lengths)
        s1 = bm1.score_query(q_terms)
        rank1 = sorted(range(len(self.paths)), key=lambda i: (-s1[i], i))

        pc = [Counter(tokenize_text(p)) for p in self.paths]
        bm2 = BM25([Counter({t: 3 * c for t, c in x.items()}) for x in pc],
                   [max(1, 3 * sum(x.values())) for x in pc])
        s2 = bm2.score_query(q_terms)
        rank2 = sorted(range(len(self.paths)), key=lambda i: (-s2[i], i))

        idx = {p: i for i, p in enumerate(self.paths)}
        sym = [0.0] * len(self.paths)
        for path, ul in self.units_by_path.items():
            i = idx.get(path)
            if i is None:
                continue
            for u in ul:
                toks = set(tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
                sym[i] += len(toks & qset)
        rank3 = sorted(range(len(self.paths)), key=lambda i: (-sym[i], i))

        prf = list(q_terms)
        extra = Counter()
        for i in rank1[:5]:
            for t, c in self.counters[i].items():
                if t in qset or t not in bm1.idf:
                    continue
                extra[t] += bm1.idf[t] * c
        prf.extend(t for t, _ in extra.most_common(10))
        s4 = bm1.score_query(prf)
        rank4 = sorted(range(len(self.paths)), key=lambda i: (-s4[i], i))

        self.s0_paths = [self.paths[i] for i in rrf([rank1, rank2, rank3, rank4])]
        self.s0_rank_of = {p: i + 1 for i, p in enumerate(self.s0_paths)}

        # 全仓函数序（与 coverage004.py 逐条对齐：空 token 过滤 + 元组 tie-break）
        meta, cnts = [], []
        for path, ul in self.units_by_path.items():
            rows = self.line_cache.get(path)
            if not rows:
                continue
            for u in ul:
                s, e = u.get("start_line"), u.get("end_line")
                if not s or not e:
                    continue
                body = slice_tokens(rows, s, e)
                qn = u.get("qualified_name") or u.get("symbol") or ""
                toks = tokenize_text(qn) * 2 + body
                if not toks:
                    continue
                meta.append({"path": path, "qname": qn, "n_tok": len(toks),
                             "start": s, "end": e})
                cnts.append(Counter(toks))
        bmf = BM25(cnts, [m["n_tok"] for m in meta])
        sf = bmf.score_query(q_terms)
        order = sorted(range(len(meta)),
                       key=lambda i: (-sf[i], meta[i]["path"], meta[i]["qname"]))

        self.functions = []
        for pos, i in enumerate(order, 1):
            m = dict(meta[i])
            m["s0_rank"] = pos
            m["score"] = sf[i]
            self.functions.append(m)
        # 文件内名次
        seen = Counter()
        for m in self.functions:
            seen[m["path"]] += 1
            m["in_file_rank"] = seen[m["path"]]
        self._bm1 = bm1
        return self

    def pool(self, top: int = POOL_DEFAULT):
        """冻结池：全仓函数序的前 top 个。机制只能在这个集合内工作。"""
        if not hasattr(self, "functions"):
            raise RuntimeError("先调用 build(q_terms)")
        return self.functions[:top]

    def close(self):
        self._con.close()


_ISSUE_CACHE: dict = {}


def issue_terms(iid: str, test_jsonl: Path | None = None):
    """取 issue 正文并分词（与既有口径一致）。按 iid 缓存，避免每题重读 2294 行。"""
    if iid in _ISSUE_CACHE:
        return _ISSUE_CACHE[iid]
    p = test_jsonl or (ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl")
    with p.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["instance_id"] == iid:
                text = d.get("problem_statement") or ""
                val = (tokenize_text(text), text)
                _ISSUE_CACHE[iid] = val
                return val
    raise KeyError(iid)
