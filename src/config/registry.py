"""L0 方法注册表：合法方法名 -> 实现的可解析标识。

## 为什么需要注册表

研究阶段要反复替换单个阶段的方法（S1 换查询拆法、S2.5 换读序、S3 换表示）。
如果方法是字符串散在代码里用 if/elif 判断，那么：
  · 写错一个字母要等到运行到那一行才报错；
  · 无法枚举「当前支持哪些方法」；
  · 无法做「配置合法性检查」。

注册表只登记名字与解析方式，**不持有模型、任务或运行状态**。

## 与 arms.py 的分工

  registry.py  登记「有哪些方法可用」（能力面）
  arms.py      登记「某个实验组用了哪一组方法」（冻结组合）

两者不能混：registry 是全集，arms 是全集里的具体点。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Mapping, Tuple

# ---------------------------------------------------------------------------
# 方法名常量。禁止在其它模块里手写这些字符串。
# ---------------------------------------------------------------------------
WINDOW_W1 = "w1"
WINDOW_W2 = "w2"
WINDOW_METHODS: Tuple[str, ...] = (WINDOW_W1, WINDOW_W2)

READ_ORDER_BLOCK = "block"
READ_ORDER_GLOBAL = "global"
READ_ORDER_METHODS: Tuple[str, ...] = (READ_ORDER_BLOCK, READ_ORDER_GLOBAL)

FILE_RRF = "rrf"
FILE_METHODS: Tuple[str, ...] = (FILE_RRF,)

QUERY_SINGLE = "single"
QUERY_MULTI = "multiquery"
QUERY_METHODS: Tuple[str, ...] = (QUERY_SINGLE, QUERY_MULTI)

REP_FULL = "full"
REP_SIGNATURE = "signature"
REP_CALLS = "calls"
REPRESENTATION_METHODS: Tuple[str, ...] = (REP_FULL, REP_SIGNATURE, REP_CALLS)

FEEDBACK_NONE = "none"
FEEDBACK_EVIDENCE = "evidence"
FEEDBACK_METHODS: Tuple[str, ...] = (FEEDBACK_NONE, FEEDBACK_EVIDENCE)

RANK_EVIDENCE_STATE = "evidence_state"
RANK_BM25 = "bm25"
RANK_MODEL_PICK = "model_pick"
RANKING_METHODS: Tuple[str, ...] = (RANK_EVIDENCE_STATE, RANK_BM25, RANK_MODEL_PICK)

MATURITY_VERIFIED = "verified"
"""已验证：有端到端或全量零调用读数支撑，可作为默认值。"""

MATURITY_EXPERIMENTAL = "experimental"
"""实验性：有部分读数，或只在子集上测过。不得作为默认值。"""

MATURITY_UNVERIFIED = "unverified"
"""未验证：从未测过。只允许显式开启，且报告里必须标出。"""


@dataclass(frozen=True)
class MethodSpec:
    """一个方法的登记项。

    maturity 不是装饰性字段：它决定该方法能不能进默认配置。
    重写前反复出现「用未验证的方法做默认值」的意图，这里用数据把它挡住。
    """

    name: str
    stage: str
    maturity: str
    note: str = ""
    evidence: str = ""

    @property
    def is_default_safe(self) -> bool:
        return self.maturity == MATURITY_VERIFIED


REGISTRY: Dict[str, Dict[str, MethodSpec]] = {
    "query_method": {
        QUERY_SINGLE: MethodSpec(
            QUERY_SINGLE, "S1", MATURITY_VERIFIED,
            "单条 BM25(issue 全文)",
            "生产默认；L3@10 生产上下文 30.65%"),
        QUERY_MULTI: MethodSpec(
            QUERY_MULTI, "S1", MATURITY_VERIFIED,
            "按 markdown 章节切分 + 多查询 RRF 融合",
            "§4.26 rrf_section：+6.99pp，p=0.0059，44 赢 / 21 输（实验同口径，已剔测试）"),
    },
    "window_method": {
        WINDOW_W1: MethodSpec(
            WINDOW_W1, "S2.5", MATURITY_VERIFIED,
            "四路 RRF 文件序前 15 个文件",
            "覆盖 241/300 = 80.33%；但 P2 vs P1 p=0.1185 未显著，不作默认"),
        WINDOW_W2: MethodSpec(
            WINDOW_W2, "S2.5", MATURITY_VERIFIED,
            "全仓函数序里首次出现的前 15 个不同文件",
            "覆盖 221/300 = 73.67%，窗口内 gold 276/372 = 74.19%；生产实际口径"),
    },
    "read_order": {
        READ_ORDER_BLOCK: MethodSpec(
            READ_ORDER_BLOCK, "S2.5", MATURITY_VERIFIED,
            "文件块拼接序：一个文件的全部函数读完再读下一个",
            "生产历史读序。62.5% 的题把 20 个读名额全花在 1 个文件里"),
        READ_ORDER_GLOBAL: MethodSpec(
            READ_ORDER_GLOBAL, "S2.5", MATURITY_VERIFIED,
            "窗口内全部函数按全局 s0_rank 统一排序",
            "核心创新。与剔测试组合后 K=10 +12.63pp，p<0.0001；K=6 +9.68pp"),
    },
    "file_method": {
        FILE_RRF: MethodSpec(
            FILE_RRF, "S2", MATURITY_VERIFIED,
            "四路 RRF：内容 BM25 / 路径 BM25×3 / 符号命中 / PRF",
            "k=60，权重全 1"),
    },
    "representation": {
        REP_FULL: MethodSpec(
            REP_FULL, "S3", MATURITY_VERIFIED,
            "完整函数体（最多 60 行）",
            "生产默认"),
        REP_SIGNATURE: MethodSpec(
            REP_SIGNATURE, "S3", MATURITY_EXPERIMENTAL,
            "仅签名",
            "可用线索 1.2%，已测为否；保留以实现完整性"),
        REP_CALLS: MethodSpec(
            REP_CALLS, "S3", MATURITY_EXPERIMENTAL,
            "调用关系骨架（S4_calls）",
            "只在子集上测过函数层恢复率 62/129、省 37.4% 词元；**从未端到端验证**"),
    },
    "feedback": {
        FEEDBACK_NONE: MethodSpec(
            FEEDBACK_NONE, "S4", MATURITY_VERIFIED,
            "单轮：1 次拆分 + 1 次判断",
            "生产默认；2 次生成式调用/题"),
        FEEDBACK_EVIDENCE: MethodSpec(
            FEEDBACK_EVIDENCE, "S4", MATURITY_EXPERIMENTAL,
            "多轮证据累积（4 轮 × 4 读 = 5 次调用）",
            "未证明端到端优于单轮；单独计费，不与主臂混算"),
    },
    "ranking": {
        RANK_EVIDENCE_STATE: MethodSpec(
            RANK_EVIDENCE_STATE, "S5", MATURITY_VERIFIED,
            "程序化证据状态排序（不调模型）",
            "生产默认；排序交给模型会把证据状态降级成一次重排"),
        RANK_BM25: MethodSpec(
            RANK_BM25, "S5", MATURITY_EXPERIMENTAL,
            "纯 BM25 序",
            "零调用基线，用于对照"),
        RANK_MODEL_PICK: MethodSpec(
            RANK_MODEL_PICK, "S5", MATURITY_EXPERIMENTAL,
            "模型读函数体后直接挑一个（B1 形态）",
            "子集上 55/129 = 42.6% vs 零调用 25/129 = 19.4%，+23.2pp；未进端到端"),
    },
}


class Registry:
    """注册表查询与合法性校验。无状态，可安全共享。"""

    def __init__(self, table: Mapping[str, Mapping[str, MethodSpec]] = None):
        self._t = dict(table or REGISTRY)

    def stages(self) -> Tuple[str, ...]:
        return tuple(self._t)

    def methods(self, stage: str) -> Tuple[str, ...]:
        return tuple(self._t.get(stage) or ())

    def spec(self, stage: str, name: str) -> MethodSpec:
        try:
            return self._t[stage][name]
        except KeyError:
            raise KeyError(
                "未知方法 %r（阶段 %s）。可选：%s"
                % (name, stage, ", ".join(self.methods(stage)) or "(无)"))

    def validate(self, stage: str, name: str, allow_unverified: bool = False) -> MethodSpec:
        """校验一个方法选择是否可用。

        allow_unverified=False 时，experimental / unverified 的方法仍**允许**
        显式选择（研究需要），但调用方会拿到 spec 并**必须**把它写进报告。
        真正禁止的只有「名字不存在」。
        """
        spec = self.spec(stage, name)
        if not allow_unverified and spec.maturity == MATURITY_UNVERIFIED:
            raise ValueError(
                "方法 %s.%s 从未验证过，不得选用（除非 allow_unverified=True）"
                % (stage, name))
        return spec

    def validate_settings(self, settings) -> list:
        """校验一份 Settings 的全部阶段选择，返回告警清单（不抛异常）。

        返回非空时，调用方必须把告警写进运行 manifest——
        这是「用了非默认方法」的可追溯记录。
        """
        warns = []
        for stage in ("query_method", "window_method", "read_order",
                      "file_method", "representation", "feedback", "ranking"):
            name = getattr(settings, stage, None)
            if name is None:
                continue
            spec = self.spec(stage, name)
            if not spec.is_default_safe:
                warns.append("%s=%s 成熟度为 %s：%s"
                             % (stage, name, spec.maturity, spec.note))
        return warns


def _default_registry() -> Registry:
    return Registry()


_DEFAULT = _default_registry()
REGISTRY_OBJ = _DEFAULT


def stage_table() -> Dict[str, Tuple[str, ...]]:
    """给 CLI 用的「阶段 -> 可选方法」清单。"""
    return {s: _DEFAULT.methods(s) for s in _DEFAULT.stages()}
