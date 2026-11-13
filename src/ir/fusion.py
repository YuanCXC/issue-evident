"""倒数排名融合（RRF）。

来源：Cormack et al. 2009。这里用的是**无权版本**，权重全 1。

为什么无权：本项目已实测加权更差（§4.25：2x / 3x 权重都变差）。
因此「给某一路更高权重」不是可调参数，而是已被否证的方向。
"""
from __future__ import annotations

from typing import Dict, Hashable, Iterable, List, Sequence


def reciprocal_rank(rank: int, k: int = 60) -> float:
    """单个名次（1-based）的 RRF 贡献。"""
    return 1.0 / (k + rank)


def rrf(rankings: Sequence[Sequence[Hashable]], k: int = 60) -> List[Hashable]:
    """RRF 融合：多路有序列表 -> 一条融合序。

    与 coverage004.rrf 逐位一致（同一累加式、同一 most_common 语义）。
    平局时按首次出现顺序，保证确定性。
    """
    agg: Dict[Hashable, float] = {}
    first_seen: Dict[Hashable, int] = {}
    seq = 0
    for r in rankings:
        for pos, d in enumerate(r, start=1):
            if d not in agg:
                agg[d] = 0.0
                first_seen[d] = seq
                seq += 1
            agg[d] += reciprocal_rank(pos, k)
    return sorted(agg, key=lambda d: (-agg[d], first_seen[d]))


def rrf_weighted(rankings: Sequence[Sequence[Hashable]],
                 weights: Sequence[float],
                 k: int = 60) -> List[Hashable]:
    """带权 RRF。**仅用于敏感性分析**，不得作为默认路径。

    已实测加权不如无权，保留此函数是为了能复核那条结论。
    """
    if len(rankings) != len(weights):
        raise ValueError("rankings 与 weights 长度不一致")
    agg: Dict[Hashable, float] = {}
    first_seen: Dict[Hashable, int] = {}
    seq = 0
    for r, w in zip(rankings, weights):
        for pos, d in enumerate(r, start=1):
            if d not in agg:
                agg[d] = 0.0
                first_seen[d] = seq
                seq += 1
            agg[d] += w * reciprocal_rank(pos, k)
    return sorted(agg, key=lambda d: (-agg[d], first_seen[d]))


def merge_with_tail(head: Iterable[Hashable],
                    tail: Iterable[Hashable]) -> List[Hashable]:
    """融合头部 + 保序补齐尾部。

    多查询集成时用它：RRF 表态过的在前，未表态的按单查询序补在后面。
    tail 里已出现在 head 的元素被跳过。
    """
    seen = set(head)
    out = list(head)
    for x in tail:
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out
