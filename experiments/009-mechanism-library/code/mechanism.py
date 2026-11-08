"""机制基类与注册表。

设计约束
--------
每个机制**只实现一个阶段**，其余阶段用框架公共实现。因此基类的接口必须窄：
只接收池（阶段②产物）与可选的问题信息，只输出排好序的候选（阶段⑤的输入）。

机制不得读取 gold。gold 只在 `evaluate.py` 里读，物理隔离。

阶段常量
--------
S1 问题理解 / S2 检索 / S3 候选组织 / S4 源码检查 / S5 最终定位
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STAGE_NAMES = {
    "S1": "问题理解",
    "S2": "检索",
    "S3": "候选组织",
    "S4": "源码检查",
    "S5": "最终定位",
}


@dataclass
class Mechanism:
    """一个机制的元信息 + 唯一实现阶段。"""

    mid: str                    # M1..M7
    name: str                   # 中文名
    paper: str                  # 论文简称
    stage: str                  # 该机制**替换**的阶段（S1..S5）
    calls: str                  # "none" / "embedding" / "generative"
    note: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def run(self, pool, q_terms, text, budget: int = 10):
        """返回 [(path, qname), ...]，长度 <= budget，按该机制的排序。

        子类必须实现 `rank()`。
        """
        raise NotImplementedError

    def info(self):
        return {
            "mid": self.mid, "name": self.name, "paper": self.paper,
            "stage": self.stage, "stage_name": STAGE_NAMES.get(self.stage, "?"),
            "calls": self.calls, "note": self.note, "params": self.params,
        }


REGISTRY: dict[str, type] = {}


def register(cls):
    """把机制类登记到注册表。"""
    inst = cls()
    REGISTRY[inst.mid] = cls
    return cls


def get(mid: str) -> Mechanism:
    return REGISTRY[mid]()


def all_mechanisms():
    return [REGISTRY[k]() for k in sorted(REGISTRY)]
