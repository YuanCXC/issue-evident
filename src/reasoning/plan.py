"""第 1 次调用：拆约束 + 选起始符号。

## 解析纪律

模型输出必须经过**三道校验**，任何一道不过就整条丢弃，不得将就：

  1. JSON 可解析（client.extract_json 已处理围栏与前后缀）
  2. constraints 是非空列表，每条有 cid 与至少 1 个 anchor
  3. anchor 必须真的在 issue 原文里出现过（逐字，大小写不敏感）

第 3 道是关键。模型经常臆造 anchor（把 expected 里自己编的函数名当 anchor），
不校验的话约束会关联到不存在的符号上，整个「待查集合」就是假的。

## 失败时的行为

解析不出任何约束 -> 返回 None，上层**显式退回 BM25 序**并记 plan_ok=False。
不得静默用空约束继续跑：那会让所有「机制无效」的结论都不可信。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ..evidence.state import Constraint
from .prompts import compact_symbol, plan_prompt

REL_CONTAIN = "contain"
REL_IMPORT = "import"
REL_NONE = "none"
RELS = (REL_CONTAIN, REL_IMPORT, REL_NONE)

ANCHOR_MIN_LEN = 3


@dataclass
class PlanResult:
    """一次规划的结果与失败原因。"""

    constraints: List[Constraint] = field(default_factory=list)
    start_index: Optional[int] = None
    start_symbol: str = ""
    relation: str = REL_NONE
    hypothesis: str = ""
    rejected: List[dict] = field(default_factory=list)
    raw: Dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.constraints)


def parse_constraints(obj: Optional[Dict], issue_text: str,
                      min_anchor_len: int = ANCHOR_MIN_LEN) -> Tuple[List[Constraint], List[dict]]:
    """把模型输出解析成约束列表。返回 (保留的约束, 被拒记录)。

    被拒原因必须分类记录：unknown_cid / no_anchor / anchor_not_verbatim /
    bad_shape。混在一起会看不出模型主要错在哪一类。
    """
    out: List[Constraint] = []
    rej: List[dict] = []
    if not obj:
        return out, [{"reason": "no_json"}]
    raw = obj.get("constraints")
    if not isinstance(raw, list):
        return out, [{"reason": "constraints_not_list"}]

    low = (issue_text or "").lower()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            rej.append({"i": i, "reason": "bad_shape"})
            continue
        cid = str(item.get("cid") or "").strip()
        if not cid:
            rej.append({"i": i, "reason": "unknown_cid"})
            continue
        anchors_raw = item.get("anchors")
        if isinstance(anchors_raw, str):
            anchors_raw = [anchors_raw]
        if not isinstance(anchors_raw, list):
            anchors_raw = []
        anchors, dropped = [], []
        for a in anchors_raw:
            s = str(a or "").strip()
            if len(s) < min_anchor_len:
                dropped.append({"anchor": s, "reason": "too_short"})
                continue
            if s.lower() not in low:
                dropped.append({"anchor": s, "reason": "not_verbatim"})
                continue
            anchors.append(s)
        if not anchors:
            rej.append({"i": i, "cid": cid, "reason": "no_valid_anchor",
                        "dropped": dropped[:6]})
            continue
        out.append(Constraint(
            cid=cid,
            trigger=str(item.get("trigger") or "").strip(),
            actual=str(item.get("actual") or "").strip(),
            expected=str(item.get("expected") or "").strip(),
            anchors=anchors,
            source_span=str(item.get("source_span") or "").strip()))
        if dropped:
            rej.append({"i": i, "cid": cid, "reason": "partial_anchor_dropped",
                        "dropped": dropped[:6]})
    return out, rej


def build_symbol_list(records: Sequence, max_symbols: int = 50,
                      sig_of=None, cls_of=None) -> Tuple[List[str], Dict[str, int]]:
    """把候选函数渲染成紧凑描述列表，并返回 编号 -> 下标 的映射。

    只取前 max_symbols 个。这个截断必须如实记录：
    可见面 = max_symbols / 候选池规模。
    """
    descs: List[str] = []
    idx: Dict[str, int] = {}
    for i, f in enumerate(records[:max_symbols], start=1):
        key = "S%d" % i
        idx[key] = i - 1
        sig = ""
        cls_qname = None
        if sig_of is not None:
            try:
                sig = sig_of(f.path, f.qname) or ""
            except Exception:
                sig = ""
        if cls_of is not None:
            try:
                c = cls_of(f.path, f.qname) or {}
                cls_qname = ((c.get("class") or {}).get("qname"))
            except Exception:
                cls_qname = None
        descs.append(compact_symbol(f.path, f.qname,
                                    start=getattr(f, "start", None),
                                    end=getattr(f, "end", None),
                                    in_file_rank=getattr(f, "in_file_rank", None),
                                    cls_qname=cls_qname, sig=sig))
    return descs, idx


def plan(client, issue_text: str, records: Sequence, max_symbols: int = 50,
         sig_of=None, cls_of=None, max_tokens: int = 700) -> Tuple[PlanResult, dict]:
    """执行第 1 次调用。返回 (结果, usage)。

    client 必须有 call_json(prompt, max_tokens, tag) -> (obj, usage)。
    """
    descs, idx = build_symbol_list(records, max_symbols=max_symbols,
                                   sig_of=sig_of, cls_of=cls_of)
    prompt = plan_prompt(issue_text, descs)
    obj, usage = client.call_json(prompt, max_tokens=max_tokens, tag="call1")
    cons, rej = parse_constraints(obj, issue_text)

    res = PlanResult(constraints=cons, rejected=rej, raw=obj or {})
    if obj:
        s = str(obj.get("start_symbol") or "").strip()
        res.start_symbol = s
        if s in idx:
            res.start_index = idx[s]
        rel = str(obj.get("relation") or "").strip().lower()
        res.relation = rel if rel in RELS else REL_NONE
        res.hypothesis = str(obj.get("edit_hypothesis") or "").strip()
    return res, {"prompt_chars": len(prompt), "usage": usage,
                 "n_symbols_described": len(descs)}
