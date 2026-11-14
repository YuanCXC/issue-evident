"""L9 评价层：定位效果评价体系（2026-11-14 用户最终拍板口径）。

## 口径裁定（不得静默更改）

  ①A     截断 K = {1,3,5,6,8,10,20}；历史基线 {6,8,10,20} 全部保留
  ②修改A Micro 分母 372 / Macro 分母 294 / 函数级 All-hit 分母 294 /
          文件级指标分母 300
  ③C     删除重复的 Acc，主表 7 项；新增函数级 MRR（全排名 + @K 两版）
  ④A     第一版只交付评价代码与纯函数单测，不产生新的性能结论

## 不可评价样本（本模块最核心的一条约定）

Lite 300 里有 6 题 m=0（只改配置 / 类定义，无函数级真实标签）。它们**不是
命中失败，也不是命中成功**，而是不可评价样本。所有函数级逐题指标对 m=0
一律返回 None；聚合层显式过滤，分母用 294。

旧 metrics.py 的 recall_at_k 对 m=0 返回 0.0 —— 那是 V-2 回归锚点的口径
（未命中记 0、不以题为单位剔除）。**本模块不改、不复用它**；两者是并行的
两套口径，通过模块命名空间区分，不靠同名覆盖。

## 与 metrics.py 的关系

  metrics.py  冻结为 V-2 回归锚点，五项指标、分母 gold_total=372，一字不改
  ranking.py  新评价协议，逐题返回 Optional，聚合分母分三种

调用时用「from src.evaluation import ranking; ranking.recall_at_k(...)」，
不要在 __init__.py 里把两个模块的同名函数摊到同一命名空间。

## 纯函数约束

本模块零 IO、零模型、零数据依赖。需要判断测试路径的机制指标通过
is_test 谓词注入，不 import 在线层，保证 evaluation/ 可被独立单测。
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Collection, Dict, List, Optional, Sequence, Tuple

KEY = Tuple[str, str]

# ---------------------------------------------------------------- 冻结常量

KS: Tuple[int, ...] = (1, 3, 5, 6, 8, 10, 20)
"""评价截断 K。①A：并集，历史基线 {6,8,10,20} 逐字保留；K=6 对应生产读取预算。"""

HISTORICAL_KS: Tuple[int, ...] = (6, 8, 10, 20)
"""权威 2x2 基线的 K 集合。**不得改动**，KS 必须是它的超集。"""

BUDGETS: Tuple[int, ...] = (1, 3, 5, 6, 8, 10, 20)
"""多预算平均召回率的预算点。默认与 KS 一致，但语义不同：这里表示
「检查了 B 个函数」，B 由 settings.read.reads 一侧决定，不是评价截断 K。"""

STAGE_LABELS: Tuple[str, ...] = (
    "全部真实函数", "文件窗口", "候选池", "实际检查", "最终输出",
)
"""跨阶段保留链的五个节点。后两个节点当前无真实模型执行结果。"""


def _keys(pred: Sequence[KEY]) -> List[KEY]:
    return [tuple(p) for p in pred]  # type: ignore[misc]


def _targets(targets: Sequence[KEY]) -> List[KEY]:
    """去重保序。gold 里出现重复符号不应放大分母。"""
    return list(dict.fromkeys(tuple(t) for t in targets))  # type: ignore[misc]


# ---------------------------------------------------------------- 主表 7 项

def hit_at_k(pred: Sequence[KEY], targets: Sequence[KEY], k: int) -> Optional[int]:
    """Hit@K：前 K 名是否至少命中一个真实目标。返回 0/1；不可评价返回 None。

    ③C：Acc 已删除。本函数就是「至少命中一个」的唯一定义，不再另立
    一个名义上叫 Acc 的重复列。
    """
    t = _targets(targets)
    if not t:
        return None
    return int(bool(set(_keys(pred)[:k]) & set(t)))


def precision_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
                   k: int) -> Optional[float]:
    """Precision@K：前 K 个预测里命中多少 / K。

    分母恒为 k（标准截断口径，预测不足 K 个时未填满的位置按不命中计）。
    本项目的候选池有 432-847 个函数，K <= 20 时 pred[:k] 恒满，故分母
    在本数据上恒等于 K。
    """
    t = _targets(targets)
    if not t or k <= 0:
        return None
    return sum(1 for p in set(_keys(pred)[:k]) if p in set(t)) / k


def recall_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
                k: int) -> Optional[float]:
    """Recall@K：前 K 名命中的真实目标数 / 该题真实目标总数 m。

    与 metrics.recall_at_k 的差别**只在 m=0**：那里返回 0.0，这里返回 None。
    m>0 时两者数值完全一致（可用单测锁定）。
    """
    t = _targets(targets)
    if not t:
        return None
    return sum(1 for x in t if x in set(_keys(pred)[:k])) / len(t)


def all_hit_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
                 k: int) -> Optional[int]:
    """All-hit@K：前 K 名是否覆盖**全部**真实目标。返回 0/1。

    ②修改A：m=0 的 6 题是不可评价样本，返回 None，既不记成功也不记失败；
    聚合分母为 294，不是 300。
    """
    t = _targets(targets)
    if not t:
        return None
    return int(set(t) <= set(_keys(pred)[:k]))


def average_precision_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
                           k: int) -> Optional[float]:
    """AP@K（二值相关），归一化分母 = min(m, K)（用户 2026-11-14 拍板）。

        AP@K = (1 / min(m,K)) * Σ_{1<=i<=k, hit_i} Precision@i

    用 min(m,K) 而不是 m：当 m > K 时，理论上界本来就是前 K 全中，
    若仍除以 m 会把上界压到 K/m < 1，多目标题之间不可比。
    聚合后的跨题平均才是 MAP@K；本函数返回的是单题的 AP。
    """
    t = _targets(targets)
    if not t or k <= 0:
        return None
    tset = set(t)
    denom = min(len(tset), k)
    hits = 0
    acc = 0.0
    for i, p in enumerate(_keys(pred)[:k], start=1):
        if p in tset:
            hits += 1
            acc += hits / i
    return acc / denom


def ndcg_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
              k: int) -> Optional[float]:
    """NDCG@K（二值增益）。IDCG 用 min(m, K)，与 metrics.ndcg_at_k 一致。"""
    t = _targets(targets)
    if not t or k <= 0:
        return None
    tset = set(t)
    dcg = sum(1.0 / math.log2(i + 1)
              for i, p in enumerate(_keys(pred)[:k], start=1) if p in tset)
    ideal = min(len(tset), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal + 1))
    return dcg / idcg if idcg > 0 else 0.0


def mrr_at_k(pred: Sequence[KEY], targets: Sequence[KEY],
             k: int) -> Optional[float]:
    """函数级 MRR@K：在**前 K 名**内第一个真实目标的倒数名次，未命中记 0。

    ③C：与旧的 file_mrr 不同 —— 那里是文件级、按路径命中；这里是函数级、
    按 (path, qname) 命中，且只在截断窗口内取倒数名次。
    """
    t = _targets(targets)
    if not t:
        return None
    tset = set(t)
    for i, p in enumerate(_keys(pred)[:k], start=1):
        if p in tset:
            return 1.0 / i
    return 0.0


def mrr_full(pred: Sequence[KEY], targets: Sequence[KEY]) -> Optional[float]:
    """函数级 MRR（全排名版）：在完整输出序列上取第一个真实目标的倒数名次。

    与 mrr_at_k 并存，表头必须区分 MRR（全排名）与 MRR@K，不得混写。
    """
    t = _targets(targets)
    if not t:
        return None
    return mrr_at_k(pred, t, len(_keys(pred)))


def first_gold_rank(pred: Sequence[KEY],
                    targets: Sequence[KEY]) -> Optional[int]:
    """First Gold Rank：第一次检查到真实函数发生在第几次（1-based）。

    未命中返回 None（null），**不是 0、也不是 len(pred)+1**。这样聚合时
    MFR 只在命中题上平均，并另外报告命中率，不会把未命中惩罚混进排名指标。
    """
    t = _targets(targets)
    if not t:
        return None
    tset = set(t)
    for i, p in enumerate(_keys(pred), start=1):
        if p in tset:
            return i
    return None


def multi_budget_mean_recall(pred: Sequence[KEY], targets: Sequence[KEY],
                             budgets: Sequence[int] = BUDGETS) -> Optional[float]:
    """多预算平均召回率（MBMR）：各预算点 Recall@b 的**等权算术平均**。

        MBMR = (1/|B|) * Σ_{b in B} Recall@b,  B = {1,3,5,6,8,10,20}

    **不叫 AUC，不叫曲线下面积。** 用户 2026-11-14 纠正：预算点不等距
    并不意味着不能用梯形积分 —— 那是另一个合法定义。本项目选择冻结为
    「每个检查预算档位等权」的平均召回率，命名必须与之相符。若日后启用
    梯形积分，须另立指标名并重新冻结，不得借 MBMR 之名混用。

    返回 None 表示不可评价样本（m=0）。
    """
    t = _targets(targets)
    if not t:
        return None
    vals = [recall_at_k(pred, t, b) for b in budgets]
    return sum(v for v in vals if v is not None) / len(vals)


# ---------------------------------------------------------------- 逐题组合

@dataclass
class RankedEval:
    """一题在新评价体系下的完整逐题结果。

    evaluable=False 时 per_k / full 全空 —— 这就是「不可评价样本」的
    机器可读表达，聚合层据此把分母从 300 收到 294。
    """

    iid: str = ""
    m: int = 0
    evaluable: bool = True
    per_k: Dict[int, Dict] = field(default_factory=dict)
    full: Dict = field(default_factory=dict)

    def as_dict(self) -> Dict:
        return {"iid": self.iid, "m": self.m, "evaluable": self.evaluable,
                "per_k": {str(k): v for k, v in self.per_k.items()},
                "full": dict(self.full)}


def evaluate_ranked(pred: Sequence[KEY], targets: Sequence[KEY],
                    ks: Sequence[int] = KS,
                    budgets: Sequence[int] = BUDGETS,
                    iid: str = "") -> RankedEval:
    """评一题，一次产出主表 7 项 + 全排名 MRR + First Gold Rank + MBMR。

    ap 是逐题平均精度；跨题平均后才叫 map。hits 是 gold 命中**个数**，
    供 Micro Recall 的分子使用（分母 372 由聚合层给出）。
    """
    p = _keys(pred)
    t = _targets(targets)
    out = RankedEval(iid=iid, m=len(t), evaluable=bool(t))
    if not t:
        return out

    for k in ks:
        out.per_k[k] = {
            "hit": hit_at_k(p, t, k),
            "recall": recall_at_k(p, t, k),
            "precision": precision_at_k(p, t, k),
            "ap": average_precision_at_k(p, t, k),
            "mrr": mrr_at_k(p, t, k),
            "ndcg": ndcg_at_k(p, t, k),
            "all_hit": all_hit_at_k(p, t, k),
            "hits": sum(1 for x in t if x in set(p[:k])),
        }
    out.full = {
        "mrr_full": mrr_full(p, t),
        "first_gold_rank": first_gold_rank(p, t),
        "mbmr": multi_budget_mean_recall(p, t, budgets),
    }
    return out


# ---------------------------------------------------------------- 机制指标

def inspection_recall_at_b(pred: Sequence[KEY], targets: Sequence[KEY],
                           b: int) -> Optional[float]:
    """Inspection Recall@B：前 B 次**实际检查**命中的真实函数比例。

    数值上与 recall_at_k 相同，但 B 来自 settings.read.reads（检查预算），
    K 来自评价配置。**报告时必须写进 manifest 的两个不同键**，这就是
    「读取预算与评价截断 K 独立」在代码里的落点。
    """
    return recall_at_k(pred, targets, b)


def distinct_files_at_b(pred: Sequence[KEY], b: int) -> int:
    """前 B 次检查涉及多少个不同文件。"""
    return len({path for path, _q in _keys(pred)[:b]})


def top_file_share_at_b(pred: Sequence[KEY], b: int) -> float:
    """最高占比文件的名额比例：前 B 个检查名额里同一文件最多占多少。"""
    head = _keys(pred)[:b]
    if not head:
        return 0.0
    counts = Counter(path for path, _q in head)
    return max(counts.values()) / len(head)


def test_slot_share_at_b(pred: Sequence[KEY], b: int,
                         is_test: Optional[Callable[[str], bool]] = None
                         ) -> Optional[float]:
    """Test Slot Share@B：前 B 个名额中测试实体的比例。

    is_test 由调用方注入（在线层用 index.file_index.is_test_path）。
    未注入时返回 None —— **不猜、不用同名近似实现**，与 §5「唯一实现」
    的纪律一致。
    """
    if is_test is None:
        return None
    head = _keys(pred)[:b]
    if not head:
        return None
    return sum(1 for path, _q in head if is_test(path)) / len(head)


# ---------------------------------------------------------------- 跨阶段

def stage_retention(retained: Sequence[Optional[int]], gold_total: int,
                    labels: Sequence[str] = STAGE_LABELS) -> Dict:
    """跨阶段保留链：每个节点同时报全局覆盖率与阶段条件保留率。

        retained[i]  该阶段保留的真实函数数；None = 待端到端验证
        全局覆盖率   retained[i] / gold_total
        条件保留率   retained[i] / retained[i-1]

    第一个节点没有上一阶段，条件保留率为 None。某节点为 None 时，其后
    的条件保留率也一律 None —— 不允许用总量相减补出一段不存在的链。
    """
    if len(labels) != len(retained):
        raise ValueError("阶段标签 %d 个，保留数 %d 个，长度不一致"
                         % (len(labels), len(retained)))
    stages = []
    prev: Optional[int] = None
    for label, cur in zip(labels, retained):
        if cur is None:
            stages.append({"stage": label, "retained": None,
                           "global_coverage": None,
                           "conditional_retention": None,
                           "status": "待端到端验证"})
            prev = None
            continue
        stages.append({
            "stage": label,
            "retained": cur,
            "global_coverage": round(cur / gold_total, 6) if gold_total else None,
            "conditional_retention": (round(cur / prev, 6)
                                      if prev is not None and prev > 0 else None),
            "status": "已测",
        })
        prev = cur
    return {"gold_total": gold_total, "stages": stages}


def checked_to_final_retention(checked: Collection[KEY], final: Collection[KEY],
                               targets: Collection[KEY]) -> Dict:
    """已检查真实函数的最终保留率。**用集合运算，不做总量相减。**

    最终输出未必是已读集合的子集：candidates() = ordered + pool_floor，而
    check_plan 只是 ordered[:read_budget]。故分母取 checked ∩ targets，
    分子取 checked ∩ final ∩ targets，并单独报告 final 是否越出 checked。
    """
    tset = set(_keys(list(targets)))
    cset = set(_keys(list(checked)))
    fset = set(_keys(list(final)))
    denom = cset & tset
    numer = cset & fset & tset
    return {
        "n_checked_gold": len(denom),
        "n_checked_gold_retained": len(numer),
        "rate": round(len(numer) / len(denom), 6) if denom else None,
        "final_not_subset_of_checked": bool(fset - cset),
    }
