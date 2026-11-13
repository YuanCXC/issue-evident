"""第 2 次调用：逐 (函数, 约束) 判责任 + 逐字证据。

## 与闸门的分工

本模块只负责**解析**：把模型输出变成 (函数, 约束, 判断, 证据) 四元组。
**不负责判定证据是否可信**——那是 evidence.state.install 的职责。

分开的理由：解析失败是「工具问题」，闸门不过关是「模型问题」。
混在一起会让「模型判错了」与「JSON 没解析出来」都表现为同一个读数，
早期实现就因此把工具失败伪装成模型行为，错了三次。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ..evidence.state import (V_NOT_RESPONSIBLE, V_RESPONSIBLE, V_UNKNOWN,
                              VERDICTS, Constraint)
from .prompts import BODY_CLOSE, BODY_OPEN, judge_prompt

LEGACY_ALIAS = {"support": V_RESPONSIBLE, "counter": V_NOT_RESPONSIBLE}
"""旧拼写兼容。回放旧产物 / 旧桩时必须能通过，否则每条判断都会被判 bad_verdict。"""


@dataclass
class JudgeResult:
    """一次判断调用的解析结果。"""

    judgments: List[dict] = field(default_factory=list)
    rejected: List[dict] = field(default_factory=list)
    map_func: Dict[str, tuple] = field(default_factory=dict)
    raw: Dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """解析出了**至少一条能映射到真实 (path, qname) 的判断**。

        注意：judgments 非空但 map 全失败时，ok 必须为 False——
        那是测量失败，不是模型行为。
        """
        return bool(self.judgments)


def build_blocks(reader, records: Sequence, max_lines: int = 60) -> Tuple[List[str], Dict[str, tuple]]:
    """把函数体渲染成带编号的块。返回 (块文本列表, F编号 -> (path, qname))。

    **复用已读到的原文**，不重读：重读会让账本翻倍，且闸门核验的
    就不再是模型真正看到的那一份。
    """
    blocks: List[str] = []
    fmap: Dict[str, tuple] = {}
    for i, f in enumerate(records, start=1):
        body = getattr(f, "body_raw", "") or ""
        if not body and reader is not None:
            body = reader(f.path, f.qname) or ""
        if not body:
            continue
        fid = "F%d" % i
        fmap[fid] = (f.path, f.qname)
        head = "[%s] path=%s symbol=%s lines=%s-%s" % (
            fid, f.path, f.qname,
            getattr(f, "start", "?"), getattr(f, "end", "?"))
        blocks.append(head)
        blocks.append(BODY_OPEN)
        blocks.append(body)
        blocks.append(BODY_CLOSE)
    return blocks, fmap


def parse_judgments(obj: Optional[Dict], fmap: Dict[str, tuple],
                    cid_set: Sequence[str]) -> Tuple[List[dict], List[dict]]:
    """解析判断。返回 (保留的判断, 被拒记录)。

    被拒原因分类：no_json / not_list / unknown_function_ref /
    unknown_constraint_ref / bad_verdict。
    """
    out: List[dict] = []
    rej: List[dict] = []
    if not obj:
        return out, [{"reason": "no_json"}]
    raw = obj.get("judgments")
    if not isinstance(raw, list):
        return out, [{"reason": "not_list"}]

    cids = set(cid_set)
    for i, j in enumerate(raw):
        if not isinstance(j, dict):
            rej.append({"i": i, "reason": "bad_shape"})
            continue
        fk = str(j.get("func") or "").strip()
        ck = str(j.get("cid") or "").strip()
        if fk not in fmap:
            rej.append({"i": i, "f": fk, "reason": "unknown_function_ref"})
            continue
        if ck not in cids:
            rej.append({"i": i, "f": fk, "c": ck, "reason": "unknown_constraint_ref"})
            continue
        v = str(j.get("verdict") or "").strip()
        raw_v = v
        v = LEGACY_ALIAS.get(v, v)
        if v not in VERDICTS:
            rej.append({"i": i, "f": fk, "c": ck, "reason": "bad_verdict",
                        "verdict": raw_v})
            continue
        out.append({"func": fmap[fk], "cid": ck, "verdict": v,
                    "raw_verdict": raw_v,
                    "evidence": str(j.get("evidence") or "")})
    return out, rej


def judge(client, issue_text: str, constraints: Sequence[Constraint],
          blocks: Sequence[str], fmap: Dict[str, tuple],
          hypothesis: str = "", max_tokens: int = 900) -> Tuple[JudgeResult, dict]:
    """执行第 2 次调用。返回 (结果, usage)。"""
    if not blocks:
        return JudgeResult(), {"prompt_chars": 0, "usage": None, "skipped": "no_blocks"}
    prompt = judge_prompt(issue_text, constraints, blocks, hypothesis=hypothesis)
    obj, usage = client.call_json(prompt, max_tokens=max_tokens, tag="call2")
    cids = [c.cid for c in constraints]
    js, rej = parse_judgments(obj, fmap, cids)
    res = JudgeResult(judgments=js, rejected=rej, map_func=dict(fmap), raw=obj or {})
    return res, {"prompt_chars": len(prompt), "usage": usage}
