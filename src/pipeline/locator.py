"""全系统唯一定位入口。

## 用法

    loc = Locator(settings=SETTINGS)
    res = loc.locate("django__django-11049")
    res.pred          # [(path, qname), ...]
    res.report        # 完整报告（含成本、状态、动作流水）
    res.trace         # 轨迹（不含 gold）

## 隔离保证

本模块**不接收 gold**，函数签名里没有这个参数。
pred 与 trace 在 locate() 返回时就已定型，评测是之后独立的一步。

这不是自觉，是构造性的：Locator 只 import 在线层，evaluation 不在
它的依赖闭包里。

## 资源生命周期

每次 locate 用 with 语块管理快照缓存，退出即释放。
理由见 data/cache.py：泄漏的表现是延迟的，前 100 题看起来一切正常。
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..config.settings import SETTINGS, Settings
from ..data.cache import SnapshotCache, check_memory
from ..data.issues import issue_terms
from ..data.snapshot import SnapshotStore
from ..index.file_index import FileIndex
from ..index.function_index import FunctionIndex
from ..ir.text import tokenize_lines
from ..world.access import WorldAccess
from ..world.ledger import Ledger
from ..world.reader import SourceReader
from ..world.trace import Trace
from .single_round import run_single_round


@dataclass
class LocateResult:
    """一次定位的完整产物。"""

    iid: str
    pred: List[Tuple[str, str]] = field(default_factory=list)
    report: Dict = field(default_factory=dict)
    trace: Optional[Trace] = None
    ledger: Optional[Ledger] = None
    wall_s: float = 0.0

    def keys(self) -> List[Tuple[str, str]]:
        return [tuple(p) for p in self.pred]

    def summary(self) -> Dict:
        return {"iid": self.iid,
                "n_pred": len(self.pred),
                "pred": [list(p) for p in self.pred],
                "wall_s": round(self.wall_s, 2),
                "ledger": self.ledger.summary() if self.ledger else {},
                "report_keys": sorted(self.report)}


class Locator:
    """定位器。一次构造可复用（快照缓存挂在实例上）。"""

    def __init__(self, settings: Settings = None, store: SnapshotStore = None,
                 client=None):
        self.s = settings or SETTINGS
        self.store = store or SnapshotStore()
        self.client = client
        self._cache = SnapshotCache(lambda sid: self.store.load(sid))

    # ---------- 建世界 ----------
    def build_world(self, iid: str):
        """建单题的全部索引与访问对象。返回 (world, reader, function_order, file_ranking, terms, text)。"""
        terms, text = issue_terms(iid)
        sid, repo = self.store.lookup(iid)
        data = self._cache.get(sid)

        paths, line_cache, counters, lengths = [], {}, [], []
        for p in data.paths:
            rows = tokenize_lines(data.content[p])
            if not rows:
                continue
            paths.append(p)
            line_cache[p] = rows
            counters.append(Counter(t for _, toks in rows for t in toks))
            lengths.append(sum(len(toks) for _, toks in rows))

        fr = FileIndex(paths, line_cache, counters, lengths,
                       imports=data.imports,
                       units_by_path=data.units_by_path,
                       settings=self.s.retrieval).build(terms)

        fni = FunctionIndex(data.units_by_path, line_cache,
                            settings=self.s.retrieval)
        if self.s.query_method == "multiquery":
            function_order, multi_info = fni.multi_ranked(text, settings=self.s.retrieval)
        else:
            function_order = fni.build(terms)
            multi_info = None

        ledger = Ledger()
        world = WorldAccess(data, ledger=ledger)
        reader = SourceReader(world, ledger=ledger)
        self._last_fni = fni
        self._last_multi_info = multi_info
        return world, reader, function_order, fr, terms, text

    # ---------- 主入口 ----------
    def locate(self, iid: str, trace_on: bool = True) -> LocateResult:
        t0 = time.time()
        world, reader, function_order, fr, terms, text = self.build_world(iid)
        tr = Trace(iid=iid) if trace_on else None

        if self.s.feedback == "evidence":
            from .multi_round import run_multi_round
            rep = run_multi_round(world, reader, self.client, text,
                                  function_order, fr, self.s, trace=tr)
        else:
            rep = run_single_round(world, reader, self.client, text,
                                   function_order, fr, self.s, trace=tr)

        pred = [tuple(p) for p in (rep.get("pred") or [])]
        res = LocateResult(iid=iid, pred=pred, report=rep, trace=tr,
                           ledger=world.ledger, wall_s=time.time() - t0)
        world.ledger.add(wall_s=res.wall_s)
        return res

    def locate_many(self, iids, on_each=None, mem_limit_mb: float = None) -> List[LocateResult]:
        """批量定位。**每题后检查内存并回调落盘**，支持断点续跑。

        on_each(result) 必须是幂等且及时的（写一行 jsonl），
        否则中断会丢结果。
        """
        out: List[LocateResult] = []
        for i, iid in enumerate(iids, 1):
            res = self.locate(iid)
            out.append(res)
            if on_each is not None:
                on_each(res)
            if mem_limit_mb is not None:
                check_memory(mem_limit_mb, note="locate_many %d/%d" % (i, len(iids)))
        return out

    def close(self):
        self._cache.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
