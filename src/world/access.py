"""文件 / 函数 / 符号的结构查询。**不读源码内容**。

## 与 reader 的边界

本模块只回答「有哪些」「在哪里」——文件清单、函数清单、所属类、兄弟函数、
import 关系。它不返回任何源码文本。

取源码一律走 reader.SourceReader，那里才记账。

这样分的理由：候选构造需要遍历成千上万个函数（只问位置），
若每次遍历都记一次「读」，账本会被检索开销淹没，看不出真实读取成本。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from ..data.snapshot import SnapshotData
from .ledger import Ledger


class WorldAccess:
    """单题的结构查询视图。"""

    def __init__(self, data: SnapshotData, ledger: Ledger = None,
                 enable: Sequence[str] = ("open_pool", "structure", "source")):
        self.data = data
        self.ledger = ledger or Ledger()
        self.enable = set(enable)
        self._by_key: Dict[tuple, dict] = {}
        for path, units in data.units_by_path.items():
            for u in units:
                self._by_key[(path, u.get("qualified_name"))] = u

    # ---------- 文件与函数清单 ----------
    def paths(self) -> List[str]:
        return list(self.data.paths)

    def units_of_file(self, path: str) -> List[dict]:
        """某文件的全部函数单元（语料顺序，非排名序）。"""
        if "open_pool" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        return list(self.data.units_by_path.get(path) or [])

    def unit_of(self, path: str, qname: str) -> Optional[dict]:
        return self._by_key.get((path, qname))

    def by_name(self, name: str, limit: int = 0) -> List[tuple]:
        """按符号名精确/后缀匹配，返回 [(path, qname)]。

        后缀匹配用于处理 a.b.c 与 c 的差异：issue 里常只写短名。
        """
        if "open_pool" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        n = (name or "").lower()
        out = []
        for (path, qn) in self._by_key:
            q = (qn or "").lower()
            if q == n or q.endswith("." + n) or q.endswith("_" + n):
                out.append((path, qn))
                if limit and len(out) >= limit:
                    break
        return out

    # ---------- 结构关系 ----------
    def containment(self, path: str, qname: str) -> dict:
        """包含关系：所属类 + 该类内兄弟函数。

        数据来源 parent_evidence_id。**没有调用边**——P1 权限拿不到调用图。

        **性能必须走索引**：早先写成「遍历该文件全部 unit 找父类」，
        对每题 2 万 unit 是 O(n^2)，300 题抽样跑近 2 小时才暴露。
        能力可用性测试本身就是性能测试。
        """
        if "structure" not in self.enable:
            return {"class": None, "siblings": []}
        self.ledger.add(retrievals=1)
        u = self._by_key.get((path, qname))
        pid = u.get("parent_evidence_id") if u else None
        if not pid:
            return {"class": None, "siblings": []}
        cls = self.data.class_of.get(pid)
        if not cls:
            return {"class": None, "siblings": []}
        sibs = [s for s in self.data.children_of.get(pid, [])
                if s.get("qualified_name") != qname]
        return {
            "class": {"qname": cls.get("qualified_name"),
                      "start": cls.get("start_line"),
                      "end": cls.get("end_line")},
            "siblings": [{"qname": s.get("qualified_name"),
                          "start": s.get("start_line"),
                          "end": s.get("end_line"),
                          "path": path} for s in sibs],
        }

    def imports_of(self, path: str) -> List[str]:
        """该文件 import 了哪些模块（文件级，非符号级）。"""
        if "structure" not in self.enable:
            return []
        self.ledger.add(retrievals=1)
        return list(self.data.imports.get(path) or [])

    def importers_of(self, module: str) -> List[str]:
        """哪些文件 import 了这个模块（反向边）。需扫全库，成本如实记账。"""
        if "structure" not in self.enable:
            return []
        self.ledger.add(retrievals=len(self.data.imports))
        return [p for p, mods in self.data.imports.items() if module in mods]
