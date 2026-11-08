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
    """一个机制的元信息 + 它跨越哪些阶段。

    阶段声明允许跨阶段：有些论文的核心创新不在单一阶段，而在
    **两个阶段之间的连接**。例如 CuraLoc 的「编辑假设驱动」连接
    ①问题理解 → ④源码检查；SemNav 的「证据驱动候选更新」连接
    ④源码检查 → ⑤定位。把它们强行压成单一阶段会阉割创新本身。

    因此分两类声明：
      stage       主阶段（该机制的替换主要落在哪），单值
      spans       跨越的阶段链，如 ("S1","S4")；单阶段时为单元素元组
                  多元素表示「连接这些阶段」本身是它的创新

    `isolatable` 记录该机制能否在框架内**单独开关**：
      True   只替换一个阶段，可直接与公共实现拼接做消融
      False  依赖跨阶段连接，做消融时必须连同连接一起开关，
             不能只换其中一个阶段（否则测到的是被拆散的残缺机制）
    """

    mid: str                    # M1..M7
    name: str                   # 中文名
    paper: str                  # 论文简称
    stage: str                  # 主阶段（S1..S5）
    calls: str                  # "none" / "embedding" / "generative"
    spans: tuple = ()           # 跨越的阶段链；空则等于 (stage,)
    isolatable: bool = True     # 能否只替换一个阶段
    note: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.spans:
            self.spans = (self.stage,)

    @property
    def cross_stage(self) -> bool:
        return len(self.spans) > 1

    def run(self, pool, q_terms, text, budget: int = 10):
        """返回 [(path, qname), ...]，长度 <= budget，按该机制的排序。

        子类必须实现 `run()`。
        """
        raise NotImplementedError

    def info(self):
        sm = STAGE_MAP.get(self.mid, {})
        spans = tuple(sm.get("spans") or self.spans)
        cross = len(spans) > 1
        return {
            "mid": self.mid, "name": self.name, "paper": self.paper,
            "stage": sm.get("stage", self.stage),
            "stage_name": STAGE_NAMES.get(sm.get("stage", self.stage), "?"),
            "spans": list(spans),
            "spans_name": [STAGE_NAMES.get(s, "?") for s in spans],
            "cross_stage": cross,
            "isolatable": sm.get("isolatable", self.isolatable),
            "why_span": sm.get("why", ""),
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


# ---------------------------------------------------------------- 阶段跨度表
# 依据 `docs/design/2026-11-07-文献档案.md` 逐条核对，不凭印象。
# 「跨阶段」的含义是：该论文的创新**就在两个阶段之间的连接**上，
# 强行压成单阶段会让消融测到一个被拆散的残缺机制。
STAGE_MAP = {
    "M0": {"stage": "S3", "spans": ("S3",), "isolatable": True,
           "why": "框架基线，非论文"},
    # RepoNav：后检索接口，把 snippet 重组为以文件为中心的脚手架，不改分数
    # → 纯阶段③（候选组织），可单阶段消融
    "M3": {"stage": "S3", "spans": ("S3",), "isolatable": True,
           "why": "后检索接口，只改候选组织方式，不改检索分数"},
    # Rivet：Signal Grounding → Utility Linking → Budget Shaping
    # 创新在「沿关系扩证据」与「按 tier 分层裁剪」之间，即③→④
    "M5": {"stage": "S3", "spans": ("S3", "S4"), "isolatable": False,
           "why": "效用连接（沿 import/caller 扩证据）本身跨越候选组织与源码检查"},
    # SpIDER：空间感知的稠密检索 → 阶段②
    "M2": {"stage": "S2", "spans": ("S2",), "isolatable": True,
           "why": "只换检索表示与空间扩展，不改后续阶段"},
    # BLAgent：结构/行为双视角查询变换 → 影响①的问题表示并喂给②检索
    "M1": {"stage": "S1", "spans": ("S1", "S2"), "isolatable": False,
           "why": "双视角查询是问题理解产物，其价值只能经由检索阶段兑现，单独开关测不到"},
    # CuraLoc：单次规划联合选择「起始符号 + 代码关系 + 编辑假设」→ 确定性检索执行
    # 创新在①的编辑假设如何决定④的检查路径
    "M4": {"stage": "S4", "spans": ("S1", "S4"), "isolatable": False,
           "why": "编辑假设驱动检查规划，连接问题理解与源码检查，拆开即失去核心"},
    # SemNav：受限动作空间 + Compare 候选比较并重排，④→⑤
    "M6": {"stage": "S4", "spans": ("S4", "S5"), "isolatable": False,
           "why": "证据驱动的候选更新与比较发生在检查与定位之间"},
    # SHERLOC：自判证据充分性 + 终止/收束，④→⑤
    "M7": {"stage": "S4", "spans": ("S4", "S5"), "isolatable": False,
           "why": "诊断充分性判断决定何时停止检查并提交定位，跨④⑤"},
}


def stage_of(mid: str) -> dict:
    return STAGE_MAP.get(mid, {})
