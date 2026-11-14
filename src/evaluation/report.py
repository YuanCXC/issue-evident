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

# ===========================================================================
# 以下为 2026-11-14 追加：新评价体系的三口径聚合。
# **上面的 aggregate() / mcnemar() / format_table() 一字未改**，它们是 V-2
# 回归锚点的口径（分母 gold_total=372、未命中记 0、不剔除 m=0 的题）。
# 新口径与旧口径并行，靠函数名区分，不靠覆盖同名函数。
# ===========================================================================

from typing import Any  # noqa: E402  (追加区自带 import，避免改动文件头部)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    """兼容 RankedEval 对象与 as_dict() 产出的 dict。"""
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _per_k(row: Any) -> Dict:
    d = _row_get(row, "per_k", {}) or {}
    if d and all(isinstance(k, str) for k in d):
        return {int(k): v for k, v in d.items()}
    return d


def _full(row: Any) -> Dict:
    return _row_get(row, "full", {}) or {}


def _mean(values: Sequence[float]) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


# 指标键 -> 展示名。主表 7 项（③C 已删除 Acc）。
MAIN_KEYS: Dict[str, str] = {
    "hit": "Hit@K",
    "recall": "Recall@K",
    "precision": "Precision@K",
    "ap": "MAP@K",
    "mrr": "MRR@K",
    "ndcg": "NDCG@K",
    "all_hit": "All-hit@K",
}
"""主表定位指标。MAP@K 这一行由逐题 ap 跨题平均得出。"""


def aggregate_ranked(rows: Sequence[Any], ks: Sequence[int] = (1, 3, 5, 6, 8, 10, 20),
                     gold_total: int = None) -> Dict:
    """新评价体系的三口径聚合（②修改A）。

    分母严格分列，任何一个都不允许被解释为另一个：

      | 指标                     | 分母                    | 本数据 |
      |--------------------------|-------------------------|--------|
      | Micro Recall@K           | 全部真实函数数           | 372    |
      | Macro Recall@K / MAP /   | 有效题（m>0）数          | 294    |
      |   Precision / Hit / MRR / NDCG / MBMR |          |        |
      | 函数级 All-hit@K         | 有效题（m>0）数          | 294    |
      | 文件级指标               | 全部题数                 | 300    |

    6 道 m=0 的题是**不可评价样本**：不进任何函数级指标的分子，也不进
    分母，既不记成功也不记失败。它们只在 n_non_evaluable 里被点名计数。

    rows 可为 RankedEval 对象或其 as_dict() 字典；混合亦可。
    gold_total 缺省时按 sum(m) 计算，并在结果里回写，便于对账 372。
    """
    n_total = len(rows)
    evaluable = [r for r in rows if _row_get(r, "evaluable", True)]
    n_eval = len(evaluable)
    n_non = n_total - n_eval
    denominator_micro = gold_total if gold_total is not None else sum(
        int(_row_get(r, "m", 0) or 0) for r in evaluable)

    out: Dict = {
        "denominators": {
            "micro_recall": denominator_micro,
            "macro_and_map": n_eval,
            "function_all_hit": n_eval,
            "file_level": n_total,
        },
        "n_tasks_total": n_total,
        "n_evaluable": n_eval,
        "n_non_evaluable": n_non,
        "non_evaluable_note": "m=0 的题只参与文件级指标，函数级指标里不可评价，"
                              "不记成功也不记失败",
        "ks": list(ks),
        "per_k": {},
        "full": {},
    }

    for k in ks:
        rec_vals, prec_vals, ap_vals, mrr_vals, ndcg_vals = [], [], [], [], []
        hit_vals, allhit_vals, hits_sum = [], [], 0
        for r in evaluable:
            d = _per_k(r).get(k, {}) or {}
            rec_vals.append(d.get("recall"))
            prec_vals.append(d.get("precision"))
            ap_vals.append(d.get("ap"))
            mrr_vals.append(d.get("mrr"))
            ndcg_vals.append(d.get("ndcg"))
            hit_vals.append(d.get("hit"))
            allhit_vals.append(d.get("all_hit"))
            hits_sum += int(d.get("hits", 0) or 0)
        out["per_k"][k] = {
            "hits": hits_sum,
            "micro_recall": (round(hits_sum / denominator_micro, 6)
                             if denominator_micro else None),
            "macro_recall": _mean(rec_vals),
            "hit_rate": _mean(hit_vals),
            "precision": _mean(prec_vals),
            "map": _mean(ap_vals),
            "mrr_at_k": _mean(mrr_vals),
            "ndcg": _mean(ndcg_vals),
            "all_hit_rate": _mean(allhit_vals),
            "all_hit_count": int(sum(v for v in allhit_vals if v is not None)),
        }

    # ---- 全排名 / 预算曲线类指标 ----
    mrr_full_vals = [_full(r).get("mrr_full") for r in evaluable]
    mbmr_vals = [_full(r).get("mbmr") for r in evaluable]
    fgr_vals = [_full(r).get("first_gold_rank") for r in evaluable]
    fgr_hit = [v for v in fgr_vals if v is not None]
    out["full"] = {
        "mrr_full": _mean(mrr_full_vals),
        "mbmr": _mean(mbmr_vals),
        "mfr": _mean(fgr_hit),
        "mfr_hit_rate": round(len(fgr_hit) / n_eval, 6) if n_eval else None,
        "mfr_note": "MFR 只在命中题上平均；命中率另列，未命中不混入排名指标",
        "mbmr_note": "多预算平均召回率：各预算点等权算术平均，不是曲线下面积",
    }
    return out


def format_main_table(agg: Dict, ks: Sequence[int] = None) -> str:
    """把 aggregate_ranked 的结果排成主表文本（7 项 x 各 K）。"""
    ks = list(ks or agg.get("ks", []))
    lines = ["%-14s" % "指标" + "".join("%10s" % ("K=%d" % k) for k in ks)]
    rows = [
        ("Hit@K", "hit_rate"),
        ("Recall(micro)", "micro_recall"),
        ("Recall(macro)", "macro_recall"),
        ("Precision@K", "precision"),
        ("MAP@K", "map"),
        ("MRR@K", "mrr_at_k"),
        ("NDCG@K", "ndcg"),
        ("All-hit@K", "all_hit_rate"),
    ]
    for label, key in rows:
        cells = []
        for k in ks:
            v = agg["per_k"][k].get(key)
            cells.append("%10s" % ("-" if v is None else "%.4f" % v))
        lines.append("%-14s" % label + "".join(cells))
    d = agg["denominators"]
    lines.append("")
    lines.append("分母：Micro Recall=%d  Macro/MAP/MRR/NDCG=%d  "
                 "函数级 All-hit=%d  文件级=%d  （不可评价 %d 题）"
                 % (d["micro_recall"], d["macro_and_map"],
                    d["function_all_hit"], d["file_level"],
                    agg["n_non_evaluable"]))
    return chr(10).join(lines)


def stage_report(retained: Sequence[Optional[int]], gold_total: int,
                 labels: Sequence[str] = None) -> Dict:
    """跨阶段保留链报告。薄封装，公式在 ranking.stage_retention。

    当前无真实模型执行结果时，把「实际检查」「最终输出」两个节点传 None，
    它们会被标成「待端到端验证」，绝不造数、绝不用总量相减补链。
    """
    from .ranking import STAGE_LABELS, stage_retention
    return stage_retention(retained, gold_total,
                           labels=list(labels or STAGE_LABELS))


def efficiency_stub() -> Dict:
    """效率指标的**占位**结构，不产生数值。

    ④A：第一版不产生新的性能结论。检索阶段成本单独记录，不冒充完整系统
    成本；Tokens / Cost / Latency / Calls 依赖真实模型端到端（当前 0 次调用），
    一律标「待端到端验证」。Peak RSS 的既有实测值见 run.log（467 MB），
    但那是检索阶段构建池的开销，不是完整系统开销。
    """
    return {
        "scope": "仅检索阶段（建池与候选构造）",
        "tokens": {"status": "待端到端验证"},
        "cost": {"status": "待端到端验证"},
        "latency": {"status": "待端到端验证"},
        "calls": {"status": "待端到端验证"},
        "peak_rss": {"status": "检索阶段单独记录，不冒充完整系统成本"},
        "note": "零调用基线的模型成本恒为 0，不得与真实模型运行的成本混算",
    }
