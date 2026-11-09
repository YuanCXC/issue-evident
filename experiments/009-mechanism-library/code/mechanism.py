"""机制基类与注册表。

设计约束
--------
每个机制**只实现一个阶段**，其余阶段用框架公共实现。因此基类的接口必须窄：
只接收池（阶段②产物）与可选的问题信息，只输出排好序的候选（阶段⑤的输入）。

机制不得读取 gold。gold 只在 `evaluate.py` 里读，物理隔离。

阶段常量
--------
S1 问题理解 / S2 检索 / S3 候选组织 / S4 源码检查 / S5 最终定位

信息权限档位（P 层）
------------------
同一套评测协议下，**不同机制需要的访问权限不同**。把权限不同的结果直接排成
一张表是不公平的：开放候选获取的机制能拿到池外函数，固定池机制不能。
故每个机制必须声明所需档位（`tier`），runner 按档位校验，档位不同的分数
不得直接比较。

  P0 固定候选池   只能看 U_200；不能新增候选；不能读源码内容；单次决策
  P1 开放候选获取 可访问修复前仓库索引；可产生池外候选；可读源码；单次决策
  P2 多阶段状态   在 P1 之上可跨阶段读源码、改候选/查询、多轮迭代

**为什么用 P 而不是 A**：本项目已有「A0 原始规划 / A1 简单需求拆分 /
A2 问题约束驱动」这一组算法层实验名（见 §17.16–§17.17）。权限档位若也称
A0/A1/A2，两者会永久混淆。故权限档位一律用 **P**（Permission），
机制名称、权限等级、复现忠实度三者分别记录、互不占用命名空间。

复现忠实度（F 层）
----------------
  F1 忠实复现   关键算法、输入信息、决策过程与论文一致；缺一项即降级
  F2 机制适配   只提取论文的一部分思想，在统一框架中验证
  F3 消融对照   人为简化，用于研究某个因素的作用

三者都保留，但**不得混为一谈**。等级必须**预注册**：在跑实验前写进机制的
`params`/声明里，不允许看到分数之后再贴标签——否则任何低于基线的结果都能被
解释成「这只是简化版」，任何高结果都能被说成「这是完整复现」。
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

TIER_NAMES = {
    "P0": "固定候选池",
    "P1": "开放候选获取",
    "P2": "多阶段状态",
}

TIER_ORDER = {"P0": 0, "P1": 1, "P2": 2}

FIDELITY_NAMES = {
    "F1": "忠实复现",
    "F2": "机制适配",
    "F3": "消融对照",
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
    tier: str = "P0"            # 所需信息权限档位 P0/P1/P2
    fidelity: str = "F2"        # 复现忠实度 F1/F2/F3
    kept: tuple = ()            # 保留了论文的哪些核心操作（必须是核心操作）
    dropped: tuple = ()         # 丢掉了哪些核心操作
    note: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.spans:
            self.spans = (self.stage,)
        if self.tier not in TIER_NAMES:
            raise ValueError(f"{self.mid}: 未知档位 {self.tier}")
        if self.fidelity not in FIDELITY_NAMES:
            raise ValueError(f"{self.mid}: 未知忠实度 {self.fidelity}")
        if self.fidelity == "F1" and self.dropped:
            raise ValueError(
                f"{self.mid}: 声明 F1 忠实复现却记录了丢弃的核心操作 {self.dropped}；"
                f"F1 不允许丢核心操作，请降级为 F2")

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
        tier = sm.get("tier", self.tier)
        fid = sm.get("fidelity", self.fidelity)
        # 已跑实现的实际权限。仅对**已实现**的机制有意义：
        # 未实现的机制没有读数，不得声称它「以某档位跑过」。
        implemented = self.mid in REGISTRY
        tier_run = sm.get("tier_run", tier) if implemented else None
        sufficient = (TIER_ORDER.get(tier_run, 0) >= TIER_ORDER.get(tier, 0)
                      if tier_run else None)
        return {
            "mid": self.mid, "name": self.name, "paper": self.paper,
            "stage": sm.get("stage", self.stage),
            "stage_name": STAGE_NAMES.get(sm.get("stage", self.stage), "?"),
            "spans": list(spans),
            "spans_name": [STAGE_NAMES.get(s, "?") for s in spans],
            "cross_stage": cross,
            "isolatable": sm.get("isolatable", self.isolatable),
            "why_span": sm.get("why", ""),
            "tier": tier, "tier_name": TIER_NAMES.get(tier, "?"),
            "implemented": implemented,
            "tier_run": tier_run,
            "tier_run_name": TIER_NAMES.get(tier_run, "未跑") if tier_run else "未跑",
            "tier_sufficient": sufficient,
            "fidelity": fid, "fidelity_name": FIDELITY_NAMES.get(fid, "?"),
            "kept": list(sm.get("kept") or self.kept),
            "dropped": list(sm.get("dropped") or self.dropped),
            "calls": self.calls, "note": self.note, "params": self.params,
        }


def info_of(mid: str) -> dict:
    """取机制的完整声明信息；未注册的机制也能取（用于矩阵汇总）。"""
    if mid in REGISTRY:
        return REGISTRY[mid]().info()
    sm = STAGE_MAP.get(mid, {})
    tier = sm.get("tier", "P0")
    return {
        "mid": mid, "name": "", "paper": "",
        "stage": sm.get("stage", ""), "spans": list(sm.get("spans") or ()),
        "cross_stage": len(sm.get("spans") or ()) > 1,
        "isolatable": sm.get("isolatable"), "why_span": sm.get("why", ""),
        "tier": tier, "tier_name": TIER_NAMES.get(tier, "?"),
        "implemented": False, "tier_run": None, "tier_run_name": "未跑",
        "tier_sufficient": None,
        "fidelity": sm.get("fidelity", "F2"),
        "fidelity_name": FIDELITY_NAMES.get(sm.get("fidelity", "F2"), "?"),
        "kept": list(sm.get("kept") or ()), "dropped": list(sm.get("dropped") or ()),
        "calls": "", "note": "", "params": {},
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


def comparable(a: str, b: str) -> bool:
    """两个机制的分数能否直接比较：档位必须相同。

    档位不同意味着信息权限不同，高分可能只是权限更大，不是机制更好。
    """
    return STAGE_MAP.get(a, {}).get("tier", "P0") == \
        STAGE_MAP.get(b, {}).get("tier", "P0")


# ---------------------------------------------------------------- 阶段跨度表
# 依据 `docs/design/2026-11-07-文献档案.md` 逐条核对，不凭印象。
# 「跨阶段」的含义是：该论文的创新**就在两个阶段之间的连接**上，
# 强行压成单阶段会让消融测到一个被拆散的残缺机制。
#
# tier / fidelity 为**预注册**声明：跑实验前写下，事后不得改。
# M3/M5 的 F2 判定依据：两者都只实现了论文的一部分核心操作（见 kept/dropped）。
#
# **P1 底座的数据限制（2026-11-09 实测，见 p1_access.py）**：
#   有：全仓函数序、类—函数包含关系（parent_evidence_id）、文件级 import 边、
#       真实函数体、签名、紧凑摘要（近似）
#   无：**调用边**（库里没有任何 caller/callee 数据）、符号引用边、
#       跨文件符号级解析（imports 只到 module 粒度）
#   凡依赖「调用边」的核心操作，在 P1 下仍无法忠实复现，必须记入 dropped 并降级 F2。
STAGE_MAP = {
    "M0": {"stage": "S3", "spans": ("S3",), "isolatable": True,
           "tier": "P0", "fidelity": "F3",
           "why": "框架基线，非论文"},
    # RepoNav：后检索接口，把 snippet 重组为以文件为中心的脚手架，不改分数
    # → 纯阶段③（候选组织），可单阶段消融
    "M3": {"stage": "S3", "spans": ("S3",), "isolatable": True,
           "tier": "P0", "fidelity": "F2",
           "kept": ("三块固定信息区域", "配额切分", "不改检索分数"),
           "dropped": ("智能体如何利用这些区域进行导航", "最终判断环节"),
           "why": "后检索接口，只改候选组织方式，不改检索分数"},
    # Rivet：Signal Grounding → Utility Linking → Budget Shaping
    # 创新在「沿关系扩证据」与「按 tier 分层裁剪」之间，即③→④
    # **档位为 P1，但现有 M5 实现跑在 P0**：这是已知的权限不足，不是实现选择。
    # P0 下无函数体、无边，表示阶梯与效用连接都无法进行，故 M5 的 P0 读数
    # **不能作为 Rivet 的否证**，只能作 P0 下界。
    # 即使升到 P1：`caller` 一路**仍缺数据**（库无调用边），故 Utility Linking
    # 只能做到 import + 包含关系两路，Rivet 仍不能定级 F1。
    "M5": {"stage": "S3", "spans": ("S3", "S4"), "isolatable": False,
           "tier": "P1", "tier_run": "P0", "fidelity": "F2",
           "kept": ("固定预算裁剪", "按跨度分 tier"),
           "dropped": ("Signal Grounding 的信号采集",
                       "沿 caller 的效用连接（库无调用边）",
                       "⟨full, signature, compact summary⟩ 的论文原生实现"),
           "why": "效用连接（沿 import/caller 扩证据）本身跨越候选组织与源码检查"},
    # SpIDER：空间感知的稠密检索 → 阶段②
    "M2": {"stage": "S2", "spans": ("S2",), "isolatable": True,
           "tier": "P1", "fidelity": "F2",
           "kept": ("结构关系扩展",),
           "dropped": ("稠密检索表示", "沿 call 边的扩展顺序（库无调用边）"),
           "why": "只换检索表示与空间扩展，不改后续阶段"},
    # BLAgent：结构/行为双视角查询变换 → 影响①的问题表示并喂给②检索
    "M1": {"stage": "S1", "spans": ("S1", "S2"), "isolatable": False,
           "tier": "P1", "fidelity": "F2",
           "kept": ("双视角查询变换",),
           "dropped": ("path-augmented AST chunking", "两阶段有界重排"),
           "why": "双视角查询是问题理解产物，其价值只能经由检索阶段兑现，单独开关测不到"},
    # CuraLoc：单次规划联合选择「起始符号 + 代码关系 + 编辑假设」→ 确定性检索执行
    # 创新在①的编辑假设如何决定④的检查路径
    # 档位 P1 而非 P2：档案 L98「**单次**规划决策……之后**确定性**检索执行」
    "M4": {"stage": "S4", "spans": ("S1", "S4"), "isolatable": False,
           "tier": "P1", "fidelity": "F2",
           "kept": ("单次规划联合决策", "确定性检索执行"),
           "dropped": ("紧凑符号描述表示（论文原生的三视角 S1 排序）",
                       "要走的调用关系（库无调用边，只有包含与 import）"),
           "why": "编辑假设驱动检查规划，连接问题理解与源码检查，拆开即失去核心"},
    # ---- 本框架自研机制（无对应论文），以及 M4 的两条消融臂 ----
    # 2026-11-09 补登记：此前 STAGE_MAP 未收录 M4F/M4Fsig，导致 info()['tier']
    # 回退到默认 'P0'，而两臂实际跑在 P1World（可读池外源码）。任何按
    # info()['tier'] 取「宇宙边界」的工具都会误用池前 200——§17.30.11 已记录该缺陷。
    "M4F": {"stage": "S4", "spans": ("S1", "S4"), "isolatable": False,
            "tier": "P1", "tier_run": "P1", "fidelity": "F2",
            "kept": ("单次规划联合决策", "确定性检索执行", "读取真实函数体"),
            "dropped": ("论文原生三视角 S1 排序", "调用关系（库无调用边）"),
            "why": "在 M4 的 plan 之后接通「读函数体 → 二次模型判断」，"
                   "补上 M4 缺失的源码检查消费者"},
    "M4Fsig": {"stage": "S4", "spans": ("S1", "S4"), "isolatable": False,
               "tier": "P1", "tier_run": "P1", "fidelity": "F3",
               "kept": ("调用次数与提示结构同 M4F",),
               "dropped": ("真实函数体（换成签名）",),
               "why": "M4F 的内容消融臂：只把证据从函数体换成签名，"
                      "用于隔离「源码内容」的独立贡献"},
    # M8 各臂：F3 而非 F2——它不是复现任何论文，是本框架自研机制。
    # spans 标 S4→S5 是实情：状态更新发生在检查之后，消费在最终排序。
    # 但按 Mechanism 的约定，stage 只能单值，跨阶段用 spans 表达。
    "M8A1": {"stage": "S4", "spans": ("S1", "S4"), "isolatable": False,
             "tier": "P1", "tier_run": "P1", "fidelity": "F3",
             "kept": ("约束拆分并用于检索重排",),
             "dropped": ("证据闸门", "状态更新", "五动作"),
             "why": "阶梯 L1：只验证「约束重排」这一项，检查与判断与 A0 同"},
    "M8A2": {"stage": "S4", "spans": ("S1", "S4", "S5"), "isolatable": False,
             "tier": "P1", "tier_run": "P1", "fidelity": "F3",
             "kept": ("约束拆分", "证据闸门", "证据状态更新", "程序化排序"),
             "dropped": ("五动作（全部禁用）",),
             "why": "阶梯 L2：约束驱动检查判断，但读取顺序固定、无动态控制"},
    "M8A3": {"stage": "S4", "spans": ("S1", "S4", "S5"), "isolatable": False,
             "tier": "P1", "tier_run": "P1", "fidelity": "F3",
             "kept": ("约束拆分", "证据闸门", "证据状态更新", "程序化排序",
                      "continue/pause/switch"),
             "dropped": ("resume", "expand"),
             "why": "阶梯 L3：加入搜索收缩，禁用双向控制"},
    "M8A3r": {"stage": "S4", "spans": ("S1", "S4", "S5"), "isolatable": False,
              "tier": "P1", "tier_run": "P1", "fidelity": "F3",
              "kept": ("调用数/读预算/闸门/排序与 A3 全同",),
              "dropped": ("约束作为动作依据（换成 issue 相关性）",),
              "why": "对照臂 X1：CoSIL 式相关性剪枝。A3 − A3r 才是约束的"
                     "额外决策价值"},
    "M8A4": {"stage": "S4", "spans": ("S1", "S4", "S5"), "isolatable": False,
             "tier": "P1", "tier_run": "P1", "fidelity": "F3",
             "kept": ("约束拆分", "证据闸门", "证据状态更新", "程序化排序",
                      "五动作全开"),
             "dropped": (),
             "why": "阶梯 L4：完整闭环（continue/pause/switch/resume/expand）"},

    # SemNav：受限动作空间 + Compare 候选比较并重排，④→⑤
    "M6": {"stage": "S4", "spans": ("S4", "S5"), "isolatable": False,
           "tier": "P2", "fidelity": "F2",
           "kept": ("受限动作空间", "候选比较重排"),
           "dropped": (),
           "why": "证据驱动的候选更新与比较发生在检查与定位之间"},
    # SHERLOC：自判证据充分性 + 终止/收束，④→⑤
    "M7": {"stage": "S4", "spans": ("S4", "S5"), "isolatable": False,
           "tier": "P2", "fidelity": "F2",
           "kept": ("证据充分性自判", "终止决策"),
           "dropped": (),
           "why": "诊断充分性判断决定何时停止检查并提交定位，跨④⑤"},
}


def stage_of(mid: str) -> dict:
    return STAGE_MAP.get(mid, {})
