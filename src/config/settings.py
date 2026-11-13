"""L0 参数与阶段配置。

## 两条铁律

1. **读取预算与输出预算是两个量，不得合并成一个 K。**
   读取预算 = 允许实际读多少个函数体（进模型上下文的量）
   输出预算 = 最终返回多少个候选（评测分母上的 K）
   重写前这两个量共用 budget 参数，导致「K=6 的生产读数」与
   「K=10 的离线召回」被反复混用，出过不止一次口径错误。

2. **这里的每个数字都是预注册值，不得在评测集上调整。**
   调参必须在独立的子集上做，并单独记录。

## 与旧实现的关系

数值全部来自 experiments/009-mechanism-library/code/m8_constraint_adaptive.py
的模块级常量。重写不是重新发明参数，而是把散落的常量收进一个不可变对象，
并显式记录每个值的来历。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional, Tuple


@dataclass(frozen=True)
class ReadBudget:
    """读取预算：实际送进模型上下文的函数体数量。

    single_round 用 reads；multi_round 用 rounds × per_round，两者都记。
    旧实现里 READ_BUDGET=6 只约束单轮，多轮用 R_ROUNDS × R_PER_ROUND = 4×4 = 16，
    注释写「两者都不受此常量约束」——那是对的，但必须在这里显式表达，
    否则报告里会把 16 个读说成 6 个。
    """

    reads: int = 6
    """单轮流程最多读几个函数体（A2-A4）。"""

    rounds: int = 4
    """多轮流程的判断轮数（R3/R5）。"""

    per_round: int = 4
    """多轮流程每轮读几个。4 轮 × 4 = 16 个，占候选中位 197 的 8%。"""

    body_max_lines: int = 60
    """单个函数体最多读多少行。"""

    @property
    def multi_total(self) -> int:
        return self.rounds * self.per_round


@dataclass(frozen=True)
class OutputBudget:
    """输出预算：最终返回多少个候选。与读取预算是不同的量。"""

    top_k: int = 10
    """最终返回前 k 个 (path, qname)。评测的主指标分母用这个 k。"""


@dataclass(frozen=True)
class CandidateSettings:
    """候选构造参数（S2 / S2.5）。"""

    file_window: int = 15
    """窗口文件数 F。W2 口径：窗口内 gold 276/372 = 74.19%。"""

    per_file: int = 0
    """每文件取几个函数。0 = 不截断（截断是旧配置塌陷的主因）。"""

    pool_floor: int = 20
    """全仓函数序前 N 名无条件并入候选，保证候选宇宙不小于 P0 的 top-10。"""

    desc_max_symbols: int = 50
    """第 1 次调用最多描述多少个符号（起点可见面 = 50 / 候选中位 197 ≈ 25%）。"""


@dataclass(frozen=True)
class RetrievalSettings:
    """检索参数（S2）。"""

    rrf_k: int = 60
    """RRF 平滑常数。Cormack 原文取 60，已证 10/20/100 都不优于 60。"""

    list_top: int = 40
    """多查询每条子查询各取前多少名参与融合。已证 10/20/80 都不优于 40。"""

    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    """已证改变 k1/b 都是负向（-0.54 到 -4.30pp），固定为标准值。"""

    qname_repeat: int = 2
    """函数名在 BM25 语料里重复几次。"""


@dataclass(frozen=True)
class ModelSettings:
    """模型配置。**只描述角色，不写地址与密钥**（那些在 .env）。"""

    plan_role: str = "llm"
    judge_role: str = "llm"
    max_tokens_plan: int = 700
    max_tokens_judge: int = 900
    temperature: float = 0.0
    enable_thinking: bool = False
    """Qwen3 默认开推理，开销可达 3.7 倍。enable_thinking=false 是唯一有效关闭方式。"""

    timeout_s: float = 120.0
    max_retry: int = 5


@dataclass(frozen=True)
class EvidenceSettings:
    """证据状态与动作参数（S4）。全部预注册，不在评测集上调。"""

    anchor_min_len: int = 3
    expand_per_route: int = 3
    max_expand_cids: int = 6
    max_expand_added: int = 12
    link_mode: str = "name_only"
    w_support: float = 1.0
    w_unresolved_linked: float = 0.5
    w_counter: float = -1.0
    w_s0: float = 0.1
    prop_support: float = 0.35
    prop_counter: float = 0.25


@dataclass(frozen=True)
class Settings:
    """冻结的完整运行配置。

    构造后不可变。任何变体都用 replace() 生成新实例，
    这样「一次运行用了什么参数」始终是一个可导出的单一对象。
    """

    read: ReadBudget = field(default_factory=ReadBudget)
    output: OutputBudget = field(default_factory=OutputBudget)
    candidate: CandidateSettings = field(default_factory=CandidateSettings)
    retrieval: RetrievalSettings = field(default_factory=RetrievalSettings)
    model: ModelSettings = field(default_factory=ModelSettings)
    evidence: EvidenceSettings = field(default_factory=EvidenceSettings)

    # ---- 阶段方法选择（取值必须在 registry 里注册过）----
    query_method: str = "single"
    """S1 查询构造：single | multiquery。默认 single，与全部历史读数一致。"""

    file_method: str = "rrf"
    """S2 文件级检索：rrf（四路融合）。"""

    window_method: str = "w2"
    """S2.5 窗口：w1（四路 RRF 前 15）| w2（函数序首现 15，生产实际用）。"""

    read_order: str = "block"
    """S2.5 读序：block（文件块拼接）| global（全局 s0_rank）。"""

    exclude_tests: bool = False
    """S2.5 是否剔除测试实体。与 read_order 是两个独立开关，用于 2×2 消融。"""

    representation: str = "full"
    """S3 源码表示：full（完整函数体）| signature | calls（调用骨架）。"""

    feedback: str = "none"
    """S4 反馈：none（单轮）| evidence（多轮证据驱动）。"""

    ranking: str = "evidence_state"
    """S5 最终排序：evidence_state（程序化状态排序）| bm25 | model_pick。"""

    def to_dict(self) -> dict:
        """导出为可 JSON 序列化的扁平字典，用于写进每次运行的 manifest。"""
        return {
            "read": self.read.__dict__,
            "output": self.output.__dict__,
            "candidate": self.candidate.__dict__,
            "retrieval": self.retrieval.__dict__,
            "model": self.model.__dict__,
            "evidence": self.evidence.__dict__,
            "query_method": self.query_method,
            "file_method": self.file_method,
            "window_method": self.window_method,
            "read_order": self.read_order,
            "exclude_tests": self.exclude_tests,
            "representation": self.representation,
            "feedback": self.feedback,
            "ranking": self.ranking,
        }

    def replace(self, **kw) -> "Settings":
        return replace(self, **kw)


SETTINGS = Settings()
"""全局默认配置。

**默认值的选定依据**：
  - query_method=single / window_method=w2 / read_order=block / exclude_tests=False
    -> 这是重写前生产实际跑的配置（P0），保证重写后能逐位复现历史读数。
  - representation=full：signature 与 calls 都未经端到端验证，
    calls 只在子集上测过函数层恢复率（62/129），不作为默认。
  - feedback=none：多轮证据累积未证明端到端有效。
"""
