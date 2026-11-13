"""评价指标：五项主指标 + 配对检验。

## 五项主指标（用户指定顺序）

  1 函数召回率@K     分母 = 该题 gold 函数数 m
  2 函数 NDCG@K
  3 文件 MRR
  4 多目标完整覆盖@K  分母 = 题数
  5 调用数 / 词元 / 时间（由 runner 传入）

## 一条口径纪律

**未命中记 0，不剔除。** 题级 recall 的分母恒为 m（该题的 gold 数），
不允许把「gold 为空的题」从分母里悄悄去掉——那 6 题只参与文件级指标，
函数级指标里它们本来就不该出现（m=0），而不是被剔除。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .gold import GoldTarget

KEY = Tuple[str, str]


@dataclass
class EvalResult:
    """单题评测结果。"""

    iid: str
    m: int = 0
    pred: List[KEY] = field(default_factory=list)
    perf: Dict[int, Dict] = field(default_factory=dict)

    def at(self, k: int) -> Dict:
        return self.perf.get(k, {})

    def as_dict(self) -> Dict:
        return {"iid": self.iid, "m": self.m,
                "pred": [list(p) for p in self.pred],
                "perf": {str(k): v for k, v in self.perf.items()}}


def recall_at_k(pred: Sequence[KEY], targets: Sequence[KEY], k: int) -> float:
    """前 k 个预测里命中的 gold 数 / 该题 gold 总数。未命中记 0。"""
    if not targets:
        return 0.0
    head = set(pred[:k])
    return sum(1 for t in targets if t in head) / len(targets)


def ndcg_at_k(pred: Sequence[KEY], targets: Sequence[KEY], k: int) -> float:
    """二值相关下的 NDCG@k。

    IDCG 用 min(len(targets), k)：多于 k 个目标时，理论上界就是前 k 全中。
    """
    if not targets or k <= 0:
        return 0.0
    tset = set(targets)
    dcg = 0.0
    for i, p in enumerate(pred[:k], start=1):
        if p in tset:
            dcg += 1.0 / math.log2(i + 1)
    ideal_hits = min(len(tset), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def file_mrr(pred: Sequence[KEY], gold_files: Sequence[str]) -> float:
    """文件 MRR：第一个命中 gold 文件的倒数名次。未命中记 0。"""
    gs = set(gold_files)
    if not gs:
        return 0.0
    for i, (path, _q) in enumerate(pred, start=1):
        if path in gs:
            return 1.0 / i
    return 0.0


def multi_full_at_k(pred: Sequence[KEY], targets: Sequence[KEY], k: int) -> int:
    """多目标完整覆盖：前 k 个是否包含**全部** gold。返回 0/1。"""
    if not targets:
        return 0
    head = set(pred[:k])
    return int(all(t in head for t in targets))


def evaluate_one(gt: GoldTarget, pred: Sequence[KEY],
                 ks: Sequence[int] = (6, 8, 10, 20)) -> EvalResult:
    """评一题。逐 K 给五项指标中的前四项（第五项由 runner 补）。"""
    pred = [tuple(p) for p in pred]
    targets = list(gt.targets)
    res = EvalResult(iid=gt.iid, m=len(targets), pred=pred)
    for k in ks:
        res.perf[k] = {
            "recall": recall_at_k(pred, targets, k),
            "ndcg": ndcg_at_k(pred, targets, k),
            "file_mrr": file_mrr(pred, gt.gold_files),
            "multi_full": multi_full_at_k(pred, targets, k),
            "hits": sum(1 for t in targets if t in set(pred[:k])),
        }
    return res
