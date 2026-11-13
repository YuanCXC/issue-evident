"""检查动作引擎：决定读谁、暂停谁、扩张谁。

## 五动作与优先级

  pre_judge / multi_round:  expand -> continue -> switch -> pause
  其它阶段:                  pause -> expand

为什么前两阶段全开：它们是「下一次读谁」的唯一决定点。
若这里不给 continue/switch，多轮就退化成「按 BM25 补读」。

## 三处必须用 s0_rank 兜底

continue / switch / expand 的 argmax 都有平局的可能。
若不平局兜底，同分候选的相对次序取决于 dict 迭代序，
同一输入两次运行会读出不同函数——历史读数无法复现。
故一律 max(key=(score, -s0_rank))。

## 本层不调模型

动作选择是纯程序。模型只在 reasoning 层回答「这个函数与这条约束是什么关系」。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set

from ..index.file_index import is_test_path
from .linking import LINK_MODE_NAME_ONLY, auto_link
from .state import (CERTIFIED, EvidenceState, FuncState, ST_INSPECTED,
                    ST_PAUSED, ST_QUEUED, ST_RESUMED, ST_UNCHECKED,
                    VALUE_EPS)

ACT_READ = "read"
ACT_CONTINUE = "continue"
ACT_PAUSE = "pause"
ACT_SWITCH = "switch"
ACT_RESUME = "resume"
ACT_EXPAND = "expand"
ACTIONS = (ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH, ACT_RESUME, ACT_EXPAND)

EXPAND_PER_ROUTE = 3
MAX_EXPAND_CIDS = 6
MAX_EXPAND_ADDED = 12


class ActionEngine:
    """动作引擎。持有状态、候选池、读取器。"""

    def __init__(self, state: EvidenceState,
                 reader: Callable[[str, str], str] = None,
                 siblings_of: Callable[[str, str], Sequence[dict]] = None,
                 link_mode: str = LINK_MODE_NAME_ONLY,
                 expand_per_route: int = EXPAND_PER_ROUTE,
                 max_expand_cids: int = MAX_EXPAND_CIDS,
                 max_expand_added: int = MAX_EXPAND_ADDED,
                 enable: Sequence[str] = ACTIONS,
                 max_steps: int = 200):
        self.st = state
        self.reader = reader
        self.siblings_of = siblings_of
        self.link_mode = link_mode
        self.expand_per_route = expand_per_route
        self.max_expand_cids = max_expand_cids
        self.max_expand_added = max_expand_added
        self.enable = tuple(enable)
        self.max_steps = max_steps

        self.cands: Dict[tuple, FuncState] = {}
        self.read_keys: Set[tuple] = set()
        self.read_seq: List[tuple] = []
        self.current: Optional[tuple] = None
        self.log: List[dict] = []
        self.expand_added = 0
        self.expand_exhausted: Set[str] = set()
        self.step_count = 0

    # ---------- 候选管理 ----------
    def add(self, path: str, qname: str, s0_rank: int = 10 ** 9) -> bool:
        k = (path, qname)
        if k in self.cands:
            return False
        fs = self.st.ensure(path, qname, s0_rank)
        self.cands[k] = fs
        sibs = self.siblings_of(path, qname) if self.siblings_of else None
        auto_link(self.st, path, qname, siblings=sibs, link_mode=self.link_mode)
        return True

    def add_many(self, records: Sequence) -> int:
        return sum(1 for f in records
                   if self.add(f.path, f.qname, getattr(f, "s0_rank", 10 ** 9)))

    def _unread(self):
        return [k for k in self.cands if k not in self.read_keys]

    def _usable(self):
        return [k for k in self._unread() if self.st.funcs[k].status != ST_PAUSED]

    # ---------- 打分 ----------
    def score(self, key: tuple) -> float:
        return self.st.value(key, CERTIFIED)

    def _rec(self, action: str, phase: str, cids=(), reason: str = "",
             detail: dict = None) -> dict:
        key = self.current
        return {"phase": phase, "action": action,
                "current": list(key) if key else None,
                "cids": list(cids), "reason": reason,
                "value": round(self.st.value(key, CERTIFIED), 6) if key else None,
                "score": round(self.score(key), 6) if key else None,
                "detail": detail or {}}

    # ---------- 动作实现 ----------
    def _act_continue(self, phase: str) -> Optional[dict]:
        """同文件内仍有未读、且 linked 到 unresolved 的函数。"""
        if not self.current or self.current not in self.cands:
            return None
        cur = self.cands[self.current]
        unres = set(self.st.unresolved(CERTIFIED))
        pool = [k for k in self._usable()
                if self.cands[k].path == cur.path and k != self.current
                and (self.st.funcs[k].linked & unres)]
        if not pool:
            return None
        pick = max(pool, key=lambda k: (self.score(k),
                                        -self.st.funcs[k].s0_rank))
        self.current = pick
        self.st.funcs[pick].status = ST_QUEUED
        return self._rec(ACT_CONTINUE, phase,
                         cids=sorted(self.st.funcs[pick].linked & unres),
                         reason="same_file_unread_linked_to_unresolved")

    def _act_switch(self, phase: str) -> Optional[dict]:
        """存在未读候选 value 严格高于 current。"""
        pool = [k for k in self._usable() if k != self.current]
        if not pool:
            return None
        cur_val = self.score(self.current) if self.current else -1e18
        best = max(pool, key=lambda k: (self.score(k),
                                        -self.st.funcs[k].s0_rank))
        bv = self.score(best)
        if bv <= cur_val + VALUE_EPS:
            return None
        prev = self.current
        self.current = best
        self.st.funcs[best].status = ST_QUEUED
        return self._rec(ACT_SWITCH, phase,
                         cids=sorted(self.st.funcs[best].linked),
                         reason="strict_value_advantage",
                         detail={"from": list(prev) if prev else None})

    def _act_pause(self, phase: str) -> Optional[dict]:
        """当前函数的所有关联约束都已被别处覆盖，则暂停它。"""
        if not self.current or self.current not in self.cands:
            return None
        fs = self.st.funcs[self.current]
        unres = set(self.st.unresolved(CERTIFIED))
        if fs.linked & unres:
            return None
        if fs.status == ST_PAUSED:
            return None
        fs.status = ST_PAUSED
        return self._rec(ACT_PAUSE, phase,
                         reason="all_linked_cids_already_covered")

    def _act_expand(self, phase: str) -> Optional[dict]:
        """按未解决约束扩张候选（名字路优先）。"""
        if self.expand_added >= self.max_expand_added:
            return None
        unres = sorted(self.st.unresolved(CERTIFIED))[:self.max_expand_cids]
        for cid in unres:
            if cid in self.expand_exhausted:
                continue
            added = 0
            for k, fs in list(self.st.funcs.items()):
                if added >= self.expand_per_route:
                    break
                if k in self.cands:
                    continue
                if cid in fs.linked:
                    if self.add(k[0], k[1], fs.s0_rank):
                        added += 1
                        self.expand_added += 1
            if added:
                return self._rec(ACT_EXPAND, phase, cids=[cid],
                                 reason="unresolved_cid_linked_pool",
                                 detail={"added": added})
            self.expand_exhausted.add(cid)
        return None

    def _act_resume(self, phase: str) -> Optional[dict]:
        """被暂停的候选重新有了未解决关联，则恢复。"""
        unres = set(self.st.unresolved(CERTIFIED))
        for k in self._unread():
            fs = self.st.funcs[k]
            if fs.status == ST_PAUSED and (fs.linked & unres):
                fs.status = ST_RESUMED
                return self._rec(ACT_RESUME, phase, cids=sorted(fs.linked & unres),
                                 reason="paused_but_now_relevant",
                                 detail={"path": fs.path, "qname": fs.qname})
        return None

    _IMPL = {
        ACT_CONTINUE: "_act_continue",
        ACT_PAUSE: "_act_pause",
        ACT_SWITCH: "_act_switch",
        ACT_EXPAND: "_act_expand",
        ACT_RESUME: "_act_resume",
    }

    def _priority(self, phase: str) -> tuple:
        if phase in ("pre_judge", "multi_round"):
            return (ACT_EXPAND, ACT_CONTINUE, ACT_SWITCH, ACT_PAUSE)
        return (ACT_PAUSE, ACT_EXPAND)

    def step(self, phase: str = "pre_judge") -> Optional[dict]:
        for a in self._priority(phase):
            if a not in self.enable:
                continue
            rec = getattr(self, self._IMPL[a])(phase)
            if rec is not None:
                self.step_count += 1
                return rec
        return None

    # ---------- 读取 ----------
    def read_now(self, key: tuple) -> str:
        """读一个候选的函数体并同步状态。源码由 reader 记账，此处不重复记。"""
        if key in self.read_keys:
            return ""
        fs = self.cands.get(key)
        if fs is None:
            return ""
        body = self.reader(fs.path, fs.qname) if self.reader else ""
        self.read_keys.add(key)
        self.read_seq.append(key)
        fs.read = bool(body)
        fs.status = ST_INSPECTED if body else ST_UNCHECKED
        if body:
            fs.body_raw = body
        return body

    def run(self, phase: str = "pre_judge", max_reads: int = 0) -> List[tuple]:
        """推进动作直到无动作可执行或读预算用尽。返回本次读到的 key 顺序。"""
        reads: List[tuple] = []
        for _ in range(self.max_steps):
            rec = self.step(phase)
            if rec is None:
                break
            rec["seq"] = len(self.log) + 1
            self.log.append(rec)
            if max_reads > 0 and self.current and self.current not in self.read_keys:
                body = self.read_now(self.current)
                rec["read"] = {"path": self.current[0], "qname": self.current[1],
                               "chars": len(body or "")}
                reads.append(self.current)
                if len(reads) >= max_reads:
                    break
        return reads

    def finish_report(self) -> dict:
        return {"n_cands": len(self.cands), "n_read": len(self.read_keys),
                "read_keys": [list(k) for k in self.read_seq],
                "n_steps": self.step_count,
                "action_counts": _count_actions(self.log),
                "n_expand_added": self.expand_added}


def _count_actions(log: Sequence[dict]) -> Dict[str, int]:
    out: Dict[str, int] = {a: 0 for a in ACTIONS}
    for rec in log:
        a = rec.get("action")
        if a in out:
            out[a] += 1
    return out
