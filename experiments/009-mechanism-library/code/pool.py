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

查询模式
--------
`query_mode` 决定 `functions`（全仓函数序）的排序键：

  "single"  单条 BM25(issue 全文)。**默认值，与全部既有读数逐位一致**。
  "multi"   多查询拆解 + RRF 融合，见 `multiquery.py`。

为什么只能改函数序、不能改 s0_paths：`build_candidates` 用 allf 的首次出现
顺序取窗口文件，根本不读 s0_paths。改 s0_paths 对候选窗口零影响（已实测）。

默认 "single" 是硬要求：既有的 A1–A4 / R3 系列 / M0–M5 读数都是在 "single" 下
产生的，默认值一变全部作废。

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
from collections import Counter, OrderedDict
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

QUERY_MODE_SINGLE = "single"
QUERY_MODE_MULTI = "multi"
QUERY_MODES = (QUERY_MODE_SINGLE, QUERY_MODE_MULTI)

QUERY_MODE = QUERY_MODE_SINGLE
"""默认查询模式。**不得改这个默认值**——改了全部既有读数作废。

由 Pool(..., query_mode=...) 或环境变量 EVIDENT_QUERY_MODE 单独开启 multi。
"""


def lite_ids():
    return set(json.loads(LITE.read_text(encoding="utf-8"))["instance_ids"])


def _is_test_path(path: str) -> bool:
    """测试文件判定。与 §4.26 各脚本里的 is_test 逐条一致。

    单独抽出来的理由：这个判定必须只有一处实现。多查询在实验里剔了测试文件，
    接入生产时若判定不同，两条链路就没法比对（V-2 保真会失败）。
    """
    s = path.split("/")
    if any(x in ("test", "tests", "testing") for x in s[:-1]):
        return True
    b = s[-1]
    return (b.startswith("test_") or b.endswith("_test.py")
            or b == "test.py" or b.startswith("conftest"))


class Pool:
    """单题的文件索引与函数索引，按 S0 顺序冻结。"""

    def __init__(self, iid: str, db: str = DB, query_mode: str | None = None):
        self.iid = iid
        self.query_mode = query_mode or QUERY_MODE
        if self.query_mode not in QUERY_MODES:
            raise ValueError(f"未知 query_mode: {self.query_mode!r}，只接受 {QUERY_MODES}")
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
        cache = ROOT / "runs/early-probes/002/20261108T0117-mtcensus/features_source.jsonl"
        if cache.exists():
            with cache.open(encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    if d.get("iid") == iid:
                        return d["snapshot_id"], d["repo"]
        raise KeyError(f"未找到 {iid} 的 snapshot（需要 002 缓存）")

    # ---------- 快照缓存（跨题复用：Lite 中同一 repo 的多题常共用一个快照）----------
    CACHE_MAX = 2
    """缓存里最多保留几个快照。**这是内存安全的最后一道结构保证。**

    为什么必须有上界，而不是「靠调用方记得 close()」：
    缓存的生命周期由调用方负责，而每写一个新脚本就重新犯一次「忘了关」的错。
    2026-11-13 已因此把内存打满一次（RSS 19.5 GB，用户明确不满）。
    有了 CACHE_MAX，即使调用方完全不 close，缓存也封顶在 2 个快照。

    为什么是 2 而不是 1：同一 repo 的相邻两题常共用一个快照，留 2 个能吃到
    「上一题刚用过」的复用，同时把峰值压在两个快照以内（实测单快照 100-400 MB）。

    为什么改这个**不改变任何读数**：这里是纯 memoization，命中与未命中返回的是
    同一份数据。LRU 淘汰只会导致重算，不会导致不同结果。已经用 check-strategies
    的 P1 R@6/10/20 = 122/144/170 做过逐位复核。
    """

    _cache: "OrderedDict[str, tuple]" = OrderedDict()

    def _fetch_snapshot(self, sid):
        """读取并缓存某 snapshot 的文件内容与函数单元（LRU，上限 CACHE_MAX）。"""
        if sid in Pool._cache:
            Pool._cache.move_to_end(sid)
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
        # LRU 淘汰：超出上界就把最久未用的丢掉。invariant 是「结果与缓存无关」。
        while len(Pool._cache) > Pool.CACHE_MAX:
            Pool._cache.popitem(last=False)
        return Pool._cache[sid]

    # ---------- 检索 ----------
    def build(self, q_terms, q_text: str | None = None):
        """构建 S0 文件序与全仓函数序。

        q_terms 为 issue 词项列表；q_text 为 issue 原文。
        query_mode="multi" 时必须要 q_text（要按结构切分）；未传则从 iid 现取。
        query_mode="single" 时 q_text 完全不被使用，既有行为逐位不变。
        """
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
        # 暴露函数层索引，供验证脚本在不重建 BM25 的前提下做子集筛选
        self.fn_index = (meta, cnts, bmf)
        sf = bmf.score_query(q_terms)
        order = sorted(range(len(meta)),
                       key=lambda i: (-sf[i], meta[i]["path"], meta[i]["qname"]))

        # ---- 多查询模式：只改函数序，不改 s0_paths（改了也影响不到候选窗口）----
        self.multi_info = None
        if self.query_mode == QUERY_MODE_MULTI:
            order, self.multi_info = self._multi_order(meta, cnts, order, q_text)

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

    def _multi_order(self, meta, cnts, single_order, q_text):
        """多查询模式下的函数序。返回 (order, info)。

        做法严格对齐 §4.26 的 rrf_section 臂，**包含它剔除测试文件这一点**：
          1. 只取非测试文件里的函数，用与单查询**完全相同**的 BM25 索引打分
             （不重建索引，直接复用 bmf；索引是全集建的，这与实验略有差别，
              见下方「与实验的唯一差别」）
          2. 把 issue 切成若干子查询，各自 BM25 取前 LIST_TOP=40
          3. RRF(k=60) 融合，得到融合序
          4. 融合序里没出现的非测试函数，按单查询序接在后面
          5. **测试文件里的函数一律排到最后**，内部仍按单查询序

        为什么剔除测试文件：§4.26 的实验索引就剔了；且实测 gold 372 个函数里
        **落在测试文件的是 0 个**。测试文件留在函数序前列只会占用名次、
        并把它自己的词统计进 idf 稀释真实信号的区分度。

        第 4 步是集成的必要动作，不是调参：§4.26 的实验按融合序截断到 top 40，
        那里被截掉的函数在实验中根本不参与名次。生产环境要给**全部**函数
        一个名次，故必须补全。补全用单查询序，保证「融合没表态的部分」与
        原行为一致，差异只来自融合真正重排过的那一段。

        **与实验的唯一差别**：实验对「剔除测试文件后的子集」重建了一份 BM25
        （idf / avgdl 都只算非测试函数）；这里复用全集索引。差别只影响
        idf 与 avgdl 的归一化，不改变「用哪些函数参与融合」。选择复用索引
        是因为重建一份全仓 BM25 每题多约 10s，而 §4.26 的读数已经证明
        这套融合本身有效；本模块的职责是接进生产，不是重新测量。
        报告里必须写明这一点，不得把本模式的读数直接当成 §4.26 的复现。
        """
        import multiquery as MQ

        text = q_text
        if text is None:
            text = issue_terms(self.iid)[1]

        subs = MQ.split_queries(text, level=MQ.DEFAULT_LEVEL)

        # 非测试函数在 meta 里的下标集合，保持单查询相对顺序
        keep = [i for i in single_order if not _is_test_path(meta[i]["path"])]
        keep_set = set(keep)
        sub_meta = [meta[i] for i in keep]

        # **必须在子集上重建 BM25**，不能拿全集索引去查子集：
        # score_query 返回的是长度为全集 N 的数组，而 sub_meta 的下标只有 0..len(keep)-1，
        # 直接复用会让「第 j 个子集函数」读到「第 j 个全集函数」的分数——完全错位。
        # 重建的代价很小：tokenize 已在 build() 里做过并缓存在 cnts 中，
        # 这里只做 postings 与 idf 的聚合计。这也顺带让 idf/avgdl 与 §4.26
        # 的「只在非测试函数上建索引」口径完全一致。
        if sub_meta:
            sub_bmf = BM25([cnts[i] for i in keep],
                           [meta[i]["n_tok"] for i in keep])
            fused = MQ.fuse(subs, sub_meta, sub_bmf, tokenize_text, top=MQ.LIST_TOP)
        else:
            fused = []

        pos_in_keep = {(m["path"], m["qname"]): j
                       for j, m in enumerate(sub_meta)}
        seen, order = set(), []
        for key in fused:
            j = pos_in_keep.get(key)
            if j is None:
                continue
            i = keep[j]
            if i in seen:
                continue
            seen.add(i)
            order.append(i)
        n_fused = len(order)

        # 未表态的非测试函数按单查询序补在后面
        for i in keep:
            if i not in seen:
                seen.add(i)
                order.append(i)
        # 测试文件一律垫底
        n_test = 0
        for i in single_order:
            if i not in keep_set:
                seen.add(i)
                order.append(i)
                n_test += 1

        info = {
            "query_mode": QUERY_MODE_MULTI,
            "split_level": MQ.DEFAULT_LEVEL,
            "n_sub_queries": len(subs),
            "sub_kinds": dict(Counter(k for k, _ in subs)),
            "list_top": MQ.LIST_TOP,
            "rrf_k": MQ.RRF_K,
            "n_fused_head": n_fused,
            "n_functions": len(meta),
            "n_non_test": len(keep),
            "n_test_tail": n_test,
            "index_shared_with_single": True,
        }
        return order, info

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
