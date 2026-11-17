"""初版参考运行参数；正式实验数值由开发集冻结。"""

from dataclasses import dataclass
import math
from contracts import FileRole

DEFAULT_OUTPUT_TOKENS = 8192


@dataclass(frozen=True, slots=True)
class RuntimeOptions:
    recall_limit: int = 30
    inspect_batch: int = 2
    preview_lines: int = 12
    inspect_lines: int = 80
    preview_candidates: int = 4
    max_operations: int = 80
    max_inspected_tokens: int = 16000
    max_seconds: float = 120.0
    file_output_k: int = 5
    entity_output_k: int = 10
    span_output_k: int = 20
    span_output_lines: int = 100
    output_min_score: float = 0.12
    min_action_value: float = 0.15
    target_roles: tuple[FileRole, ...] = (FileRole.SOURCE,)
    scorer_mode: str = "rule"
    control_mode: str = "single_path"
    feedback_mode: str = "off"
    feedback_pool: str = "history"
    entity_search: bool = True
    skeleton_selection: bool = False
    fact_search: str = "off"
    score_cache_mode: str = "shared"
    preview_scope: str = "problem"
    # 第82轮起：需求间状态共享的受控开关。none=各自独立；materials=只共享已读源码，
    # 各需求仍各自抽取证据与排序；full=连检查结论、派生候选一起共享。
    state_sharing: str = "none"
    # 第83轮起：缺口驱动补搜的受控开关。off=一般迭代；guided=缺口引导预览/检查（不新增动作）；
    # targeted=旧版四类缺口优先（负结果，保留用于对照）。
    gap_mode: str = "off"
    # 实验一的两条对照：parsed=每需求持续状态；whole=整段问题单状态。
    requirement_mode: str = "parsed"
    # single=现行单一查询；multi=每轮一条查询、轮换需求表述/原文证据/Issue 词面。
    query_mode: str = "single"
    # 实验六：需求—代码关系的四状态字段；off=不启用，structured=记录并用于小幅排序修正。
    relation_mode: str = "off"
    # 创新1：需求独立生成并绑定文件锚点；off=沿用全局文件准入，owned=按需求归属文件锚点。
    file_anchor_mode: str = "off"
    # 创新3：需求级文件缺口扩搜；off=关闭，inventory=对未覆盖的路由文件按需求相关度枚举实体。
    gap_expand_mode: str = "off"
    # 每条需求最多独立认领的文件数；需求文件锚点并集的全局上限；单次文件清单元数；每条需求的扩搜预算。
    file_owned_limit: int = 2
    file_route_limit: int = 6
    file_inventory_limit: int = 60
    gap_expand_budget: int = 3
    # 第94轮：待读队列非空时，仍允许检索动作执行的累计轮数配额。
    # 0=完全不放行（默认）；正整数=每条需求在队非空期间最多放行该轮数的检索动作。
    # 该配额只限制"补充检索"的机会，不改动深读优先级，也不改变每轮深读名额。
    # 默认取 0 的理由：A60 规则模式三臂回归（quota=0/1/3）显示机制确实生效但收益为零，
    # 逐题配对净收益 q1 −0.250、q3 −0.167，且 q3 让平均深读候选从 45.0 掉到 40.2；
    # 病根是 gold 文件从未成为 FILE 候选，不是调度层能解决的。1/3 保留作消融实验入口。
    retrieval_quota: int = 0
    # 思考与正文共用生成预算；由实验调用方按已核实的模型能力设置。
    max_output_tokens: int = DEFAULT_OUTPUT_TOKENS

    def __post_init__(self) -> None:
        integer_fields = (
            "recall_limit", "inspect_batch", "preview_lines", "inspect_lines",
            "preview_candidates", "max_operations", "max_inspected_tokens",
            "max_output_tokens",
            "file_output_k", "entity_output_k", "span_output_k", "span_output_lines",
            "file_owned_limit", "file_route_limit", "file_inventory_limit", "gap_expand_budget",
        )
        for name in integer_fields:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"参数 {name} 必须是正整数")
        # retrieval_quota 允许 0（等价于旧行为：队非空时不放行检索动作）。
        if (isinstance(self.retrieval_quota, bool) or not isinstance(self.retrieval_quota, int)
                or self.retrieval_quota < 0):
            raise ValueError("参数 retrieval_quota 必须是非负整数")
        if not isinstance(self.max_seconds, (int, float)) or not math.isfinite(self.max_seconds) or self.max_seconds <= 0:
            raise ValueError("max_seconds 必须大于零")
        for name in ("output_min_score", "min_action_value"):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f"参数 {name} 必须位于 [0,1]")
        if self.control_mode not in ("single_path", "frontier_single", "lookahead"):
            raise ValueError("control_mode 必须是 single_path、frontier_single 或 lookahead")
        if self.feedback_mode not in ("off", "selective", "always"):
            raise ValueError("feedback_mode 必须是 off、selective 或 always")
        if self.feedback_pool not in ("current", "history"):
            raise ValueError("feedback_pool 必须是 current 或 history")
        if self.scorer_mode not in ("rule", "discriminative"):
            raise ValueError("scorer_mode 必须是 rule 或 discriminative")
        if not isinstance(self.entity_search, bool):
            raise ValueError("entity_search 必须是布尔值")
        if not isinstance(self.skeleton_selection, bool):
            raise ValueError("skeleton_selection 必须是布尔值")
        if self.fact_search not in ("off", "entity", "span"):
            raise ValueError("fact_search 必须是 off、entity 或 span")
        if self.fact_search != "off" and not self.entity_search:
            raise ValueError("事实检索对照必须保留实体正文检索")
        if self.score_cache_mode not in ("shared", "isolated"):
            raise ValueError("score_cache_mode 必须是 shared 或 isolated")
        if self.preview_scope not in ("problem", "requirement"):
            raise ValueError("preview_scope 必须是 problem 或 requirement")
        if self.state_sharing not in ("none", "materials", "full"):
            raise ValueError("state_sharing 必须是 none、materials 或 full")
        if self.gap_mode not in ("off", "guided", "guided_query", "guided_full", "targeted"):
            raise ValueError("gap_mode 必须是 off、guided、guided_query、guided_full 或 targeted")
        if self.requirement_mode not in ("parsed", "whole"):
            raise ValueError("requirement_mode 必须是 parsed 或 whole")
        if self.query_mode not in ("single", "multi"):
            raise ValueError("query_mode 必须是 single 或 multi")
        if self.relation_mode not in ("off", "structured"):
            raise ValueError("relation_mode 必须是 off 或 structured")
        if self.file_anchor_mode not in ("off", "owned"):
            raise ValueError("file_anchor_mode 必须是 off 或 owned")
        if self.gap_expand_mode not in ("off", "inventory"):
            raise ValueError("gap_expand_mode 必须是 off 或 inventory")
        object.__setattr__(self, "target_roles", tuple(FileRole(role) for role in self.target_roles))
        if not self.target_roles:
            raise ValueError("target_roles 不能为空")
