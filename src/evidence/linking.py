"""证据与函数、约束的关联（三路）。

## 为什么需要关联

约束是文本（trigger / actual / expected / anchors），函数是代码实体。
要让「某条约束还没被覆盖」影响「先读哪个函数」，必须先知道**哪些函数可能满足这条约束**。
关联就是这件事：把约束绑到候选函数上，得到一个「待查且相关」的集合。

## 三路及其可信度

  name       函数名/类名与约束 anchor 精确或后缀匹配    强
  structure  同文件 / 同类（containment 关系）           中
  lexical    约束文本与函数名词面重叠                    弱

默认只用 name（link_mode=name_only）。理由：三路全开会让「待查」集合膨胀到
几乎覆盖全部候选，未解决约束数失去区分度。three_way 保留为可切换模式。
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Set

from ..ir.text import tokenize_text
from .state import Constraint, EvidenceState

LINK_MODE_NAME_ONLY = "name_only"
LINK_MODE_THREE_WAY = "three_way"
LINK_MODES = (LINK_MODE_NAME_ONLY, LINK_MODE_THREE_WAY)

ANCHOR_MIN_LEN = 3
"""锚点最短长度。太短的锚点会把全仓都关联上，等于没有约束。"""


def _norm_anchor(a: str) -> str:
    return (a or "").strip().lower()


def link_by_name(qname: str, anchors: Sequence[str],
                 min_len: int = ANCHOR_MIN_LEN) -> Optional[str]:
    """名字路：返回命中的锚点，未命中返回 None。

    匹配规则（与旧实现一致）：
      q == a            精确
      q.endswith(".a")  点号后缀（a.b.c 命中 c）
      q.endswith("_a")  下划线后缀
    前后缀匹配是必要的：issue 里常只写短名。
    """
    q = (qname or "").lower()
    if not q:
        return None
    for a in anchors:
        al = _norm_anchor(a)
        if len(al) < min_len:
            continue
        if q == al or q.endswith("." + al) or q.endswith("_" + al):
            return a
    return None


def link_by_structure(path: str, siblings: Iterable[dict],
                      anchors: Sequence[str]) -> List[str]:
    """结构路：同类兄弟函数的名字里含锚点时，算弱关联。

    返回命中的 (兄弟函数名) 列表。**不直接改 judged 状态**，
    只用来给「待查」集合补充线索。
    """
    hits = []
    for s in siblings or []:
        qn = (s.get("qname") or "").lower()
        for a in anchors:
            al = _norm_anchor(a)
            if len(al) < ANCHOR_MIN_LEN:
                continue
            if al in qn:
                hits.append(s.get("qname"))
                break
    return hits


def link_by_lexical(qname: str, constraint: Constraint,
                    min_overlap: int = 1) -> Set[str]:
    """词面路：约束文本与函数名的词元重叠。返回重叠词元集合。

    比名路宽，但噪声也大（函数名常只有 2-3 个词，一个通用词就能命中）。
    故这条路只产生 weak_linked，不影响 strong 计数。
    """
    fn_toks = set(tokenize_text(qname or ""))
    if not fn_toks:
        return set()
    ctoks = set(tokenize_text(constraint.text()))
    ctoks |= {_norm_anchor(a) for a in constraint.anchors if a}
    overlap = fn_toks & ctoks
    return overlap if len(overlap) >= min_overlap else set()


def auto_link(state: EvidenceState, path: str, qname: str,
              siblings: Iterable[dict] = None,
              link_mode: str = LINK_MODE_NAME_ONLY) -> dict:
    """把一条函数记录绑到全部约束上。返回本次新建立的关联（供复核）。

    这是**唯一**修改 linked / weak_linked 的地方。
    """
    fs = state.ensure(path, qname)
    before = set(fs.linked)
    for cid in state.corder:
        c = state.cons[cid]
        hit = link_by_name(qname, c.anchors)
        if hit:
            fs.linked.add(cid)
        elif link_mode == LINK_MODE_THREE_WAY:
            if siblings and link_by_structure(path, siblings, c.anchors):
                fs.weak_linked.add(cid)
            elif link_by_lexical(qname, c):
                fs.weak_linked.add(cid)
    return {"path": path, "qname": qname,
            "new_strong": sorted(fs.linked - before),
            "weak": sorted(fs.weak_linked)}
