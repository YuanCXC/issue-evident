"""证据状态：约束覆盖、函数状态、最终排序键。

## 排序键（**预注册，不得在评测集上调**）

    (-support, +counter, -unresolved_linked, +s0_rank, +path, +qname)

  support           被判 responsible 且过闸的约束数（降序）
  counter           被判 not_responsible 的数（升序，即少者优先）
  unresolved_linked 仍待查且已关联的约束数（降序）
  s0_rank           检索名次（升序）——只在前面全同时才起作用
  path, qname       确定性兜底，保证逐位可复现

三级兜底是必须的：只用 support 排序时，同分函数的相对次序取决于
dict 迭代序，同一输入两次运行会产生不同输出，历史读数无法复现。

## 值的权重（value）与排序键（rank_key）是两回事

  value    用于「选下一个读谁」（探索）
  rank_key 用于「最终输出哪些」（利用）

两者口径不同是有意的：探索要看「还有多少没查清」，利用要看「已有多少证据」。
合并成一个会导致已经查清的函数被反复读，或者待查的约束永远被忽略。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

V_RESPONSIBLE = "responsible"
V_NOT_RESPONSIBLE = "not_responsible"
V_UNKNOWN = "unknown"
VERDICTS = (V_RESPONSIBLE, V_NOT_RESPONSIBLE, V_UNKNOWN)

ST_UNCHECKED = "unchecked"
ST_QUEUED = "queued"
ST_INSPECTED = "inspected"
ST_PAUSED = "paused"
ST_RESUMED = "resumed"

CERTIFIED = "certified"
PROVISIONAL = "provisional"

VALUE_EPS = 1e-9


@dataclass
class Constraint:
    """一条从 issue 拆出的可复核约束。"""

    cid: str
    trigger: str = ""
    actual: str = ""
    expected: str = ""
    anchors: List[str] = field(default_factory=list)
    source_span: str = ""

    def text(self) -> str:
        return "%s | %s | %s" % (self.trigger, self.actual, self.expected)


@dataclass
class FuncState:
    """一个候选函数的证据状态。"""

    path: str
    qname: str
    s0_rank: int = 10 ** 9
    status: str = ST_UNCHECKED
    read: bool = False
    judged: bool = False
    body_raw: str = ""
    linked: Set[str] = field(default_factory=set)
    weak_linked: Set[str] = field(default_factory=set)
    claims: List[dict] = field(default_factory=list)

    def key(self) -> tuple:
        return (self.path, self.qname)


def s0norm(rank: int) -> float:
    """s0_rank 映射到 (0, 1]。名次越好值越大，但上界 1 且乘 0.1 后不超过 0.1。"""
    r = max(1, int(rank or 10 ** 9))
    return 1.0 / (1.0 + math.log(1.0 + r))


class EvidenceState:
    """单题的证据状态机。**纯程序，不调模型。**"""

    def __init__(self, constraints: Sequence[Constraint],
                 link_mode: str = "name_only",
                 w_support: float = 1.0,
                 w_unresolved_linked: float = 0.5,
                 w_counter: float = -1.0,
                 w_s0: float = 0.1):
        self.cons: Dict[str, Constraint] = {c.cid: c for c in constraints}
        self.corder: List[str] = [c.cid for c in constraints]
        self.funcs: Dict[tuple, FuncState] = {}
        self.link_mode = link_mode
        self.w_support = w_support
        self.w_unresolved_linked = w_unresolved_linked
        self.w_counter = w_counter
        self.w_s0 = w_s0
        self.downgraded: List[dict] = []
        self.retracted: List[dict] = []

    # ---------- 注册与关联 ----------
    def ensure(self, path: str, qname: str, s0_rank: int = 10 ** 9) -> FuncState:
        k = (path, qname)
        if k not in self.funcs:
            self.funcs[k] = FuncState(path=path, qname=qname, s0_rank=s0_rank)
        return self.funcs[k]

    # ---------- 证据安装（**唯一入口，含闸门**） ----------
    def install(self, path: str, qname: str, cid: str, verdict: str,
                evidence: str, body_raw: str) -> bool:
        """装一条判断。**过闸才装**，不过闸当场撤销。

        闸门规则：evidence 必须逐字出现在函数体原文里（大小写敏感）。
        这是防「模型编造证据」的唯一硬手段。

        返回是否装成功。失败时记进 retracted，不静默。
        """
        if verdict not in VERDICTS:
            self.retracted.append({"path": path, "qname": qname, "cid": cid,
                                   "reason": "bad_verdict", "verdict": verdict})
            return False
        if verdict == V_UNKNOWN:
            return False
        ev = (evidence or "").strip()
        if not ev or ev not in (body_raw or ""):
            self.retracted.append({"path": path, "qname": qname, "cid": cid,
                                   "reason": "evidence_not_verbatim",
                                   "evidence": ev[:80]})
            return False
        fs = self.ensure(path, qname)
        fs.claims.append({"cid": cid, "verdict": verdict,
                          "evidence": ev, "body": body_raw})
        fs.judged = True
        return True

    # ---------- 覆盖与未解决 ----------
    def cov(self, cid: str, layer: str = CERTIFIED) -> bool:
        """该约束是否已被某函数判为 responsible 且过闸覆盖。"""
        for fs in self.funcs.values():
            for cl in fs.claims:
                if cl["cid"] == cid and cl["verdict"] == V_RESPONSIBLE:
                    return True
        return False

    def unresolved(self, layer: str = CERTIFIED) -> Set[str]:
        """仍未被任何 responsible 覆盖的约束集合。"""
        return {c for c in self.corder if not self.cov(c, layer)}

    # ---------- 两个分（探索 / 利用） ----------
    def value_terms(self, key: tuple, layer: str = CERTIFIED) -> dict:
        fs = self.funcs.get(key)
        if fs is None:
            return {"support": 0, "counter": 0, "unresolved_linked": 0,
                    "unresolved_linked_strong": 0, "unresolved_linked_weak": 0,
                    "s0norm": 0.0}
        unres = self.unresolved(layer)
        support = sum(1 for cl in fs.claims if cl["verdict"] == V_RESPONSIBLE)
        counter = sum(1 for cl in fs.claims if cl["verdict"] == V_NOT_RESPONSIBLE)
        strong = len(fs.linked & unres)
        weak = len(fs.weak_linked & unres)
        return {"support": support, "counter": counter,
                "unresolved_linked": strong + weak,
                "unresolved_linked_strong": strong,
                "unresolved_linked_weak": weak,
                "s0norm": round(s0norm(fs.s0_rank), 6)}

    def value(self, key: tuple, layer: str = CERTIFIED) -> float:
        """选读用的分数（探索）。详见模块 docstring 的「两个分是两回事」。"""
        t = self.value_terms(key, layer)
        return (self.w_support * t["support"]
                + self.w_unresolved_linked * t["unresolved_linked_strong"]
                + self.w_s0 * t["s0norm"]
                + self.w_counter * t["counter"])

    def rank_key(self, key: tuple) -> tuple:
        """最终排序键（利用）。**预注册，不得调参。**"""
        fs = self.funcs[key]
        t = self.value_terms(key, CERTIFIED)
        return (-t["support"], t["counter"], -t["unresolved_linked"],
                fs.s0_rank, fs.path, fs.qname)

    def rank(self, keys: Sequence[tuple]) -> List[tuple]:
        return sorted(keys, key=self.rank_key)

    # ---------- 认证（撤销 / 降级） ----------
    def certify(self) -> None:
        """把未过闸的判断降级。install 已经拦过一道，这里是二次确认。"""
        for fs in self.funcs.values():
            kept = []
            for cl in fs.claims:
                if cl["evidence"] and cl["evidence"] in (cl.get("body") or ""):
                    kept.append(cl)
                else:
                    self.downgraded.append({"path": fs.path, "qname": fs.qname,
                                            "cid": cl["cid"],
                                            "reason": "certify_recheck_failed"})
            fs.claims = kept
            fs.judged = bool(kept)

    def stats(self) -> dict:
        return {
            "n_constraints": len(self.corder),
            "n_funcs": len(self.funcs),
            "n_read": sum(1 for f in self.funcs.values() if f.read),
            "n_judged": sum(1 for f in self.funcs.values() if f.judged),
            "n_supported_cids": sum(1 for c in self.corder if self.cov(c)),
            "n_unresolved": len(self.unresolved()),
            "n_downgraded": len(self.downgraded),
            "n_retracted": len(self.retracted),
            "n_paused": sum(1 for f in self.funcs.values() if f.status == ST_PAUSED),
        }
