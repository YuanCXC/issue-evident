"""统计检验与汇总报告。

## 为什么用精确二项而不引入 scipy

配对 McNemar 的零假设下，不一致对的分布就是 p=0.5 的二项分布。
n 小（几十）时精确检验完全够用，且不引入 scipy 依赖。
n 大时用 lgamma 计算对数阶乘，避免溢出。
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Sequence, Tuple


def exact_binom_two_sided(k: int, n: int, p: float = 0.5) -> Optional[float]:
    """精确二项检验（双侧）。n=0 时返回 None。"""
    if n <= 0:
        return None

    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))

    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def mcnemar(a_flags: Sequence[int], b_flags: Sequence[int]) -> Dict:
    """配对 McNemar。a_flags / b_flags 是逐题的 0/1。

    只统计不一致对：a 独有 vs b 独有。一致的题不提供信息。
    """
    if len(a_flags) != len(b_flags):
        raise ValueError("配对样本长度不一致：%d vs %d"
                         % (len(a_flags), len(b_flags)))
    a_only = b_only = both = neither = 0
    for a, b in zip(a_flags, b_flags):
        if a and b:
            both += 1
        elif a:
            a_only += 1
        elif b:
            b_only += 1
        else:
            neither += 1
    n = a_only + b_only
    return {"a_only": a_only, "b_only": b_only, "both": both, "neither": neither,
            "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(a_only, n), 4) if n else None}


def aggregate(per_task: Dict[str, Dict], ks: Sequence[int] = (6, 10, 20)) -> Dict:
    """把逐题结果汇成总量。

    per_task 形如 {iid: {"m": int, "hits": {k: int}, ...}} 或
    per_task 形如 {iid: {k: hits}}。
    分母一律用 gold 总数，**不剔除 m=0 的题**（它们本来就不贡献分子分母）。
    """
    gold_total = sum(t.get("m", 0) for t in per_task.values())
    out = {"n_tasks": len(per_task), "gold_total": gold_total, "ks": {}}
    for k in ks:
        hits = 0
        for t in per_task.values():
            h = t.get("hits") or {}
            hits += int(h.get(k, h.get(str(k), 0)) or 0)
        out["ks"][k] = {"hits": hits,
                        "rate": round(hits / gold_total, 4) if gold_total else 0.0}
    return out


def format_table(agg: Dict, name: str = "") -> str:
    """把 aggregate 的输出排成一行表格文本。"""
    ks = sorted(agg.get("ks", {}))
    cells = []
    for k in ks:
        v = agg["ks"][k]
        cells.append("K=%d %d/%d(%.2f%%)" % (
            k, v["hits"], agg["gold_total"], 100.0 * v["rate"]))
    return "%-20s %s" % (name, "  ".join(cells))
