"""L6 证据状态与检查动作。

## 三个文件的分工

  state.py    证据状态：约束覆盖、函数状态、最终排序键
  linking.py  关联：把约束锚点绑到函数上（三路：名字 / 结构 / 词面）
  actions.py  动作：读谁、暂停谁、扩张谁（五动作 + 传播项）

## 一条必须守住的边界

**最终排序由程序算，不由模型给。**
把排序交给模型等于把「证据状态」降级成一次重排，机制会退化成纯 rerank。
模型只回答「这批函数体与这些约束是什么关系」，不回答「接下来读谁」。
"""

from .state import (EvidenceState, Constraint, FuncState,
                    V_RESPONSIBLE, V_NOT_RESPONSIBLE, V_UNKNOWN,
                    ST_UNCHECKED, ST_INSPECTED, ST_PAUSED, ST_RESUMED, ST_QUEUED)
from .linking import link_by_name, link_by_structure, link_by_lexical, auto_link
from .actions import (ActionEngine, ACT_READ, ACT_CONTINUE, ACT_PAUSE,
                      ACT_SWITCH, ACT_RESUME, ACT_EXPAND, ACTIONS)

__all__ = [
    "EvidenceState", "Constraint", "FuncState",
    "V_RESPONSIBLE", "V_NOT_RESPONSIBLE", "V_UNKNOWN",
    "ST_UNCHECKED", "ST_INSPECTED", "ST_PAUSED", "ST_RESUMED", "ST_QUEUED",
    "link_by_name", "link_by_structure", "link_by_lexical", "auto_link",
    "ActionEngine", "ACT_READ", "ACT_CONTINUE", "ACT_PAUSE",
    "ACT_SWITCH", "ACT_RESUME", "ACT_EXPAND", "ACTIONS",
]
