"""主表使用完成口径，运行失败和 Gold 解析异常分别报告。"""

from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from math import log2
from statistics import mean
from typing import Any
from exp.evaluation.gold import GoldLocations

METRIC_PROTOCOL = "localization-ranking-v3"
FUNCTION_KINDS = frozenset(("function", "method"))
RANKING_CUTOFFS = (("file", 5), ("entity", 10), ("function", 10))
RANKING_METRICS = ("recall", "ndcg", "mrr", "precision", "map", "strict_acc")
NATIVE_METRICS = tuple(f"native_{level}_{name}@{k}" for level, k in RANKING_CUTOFFS
                       for name in RANKING_METRICS if name != "strict_acc") + tuple(
    f"native_{level}_{name}" for level, _ in RANKING_CUTOFFS for name in ("mrr", "map"))
QUALITY_METRICS = tuple(f"{level}_{name}@{k}" for level, k in RANKING_CUTOFFS
                        for name in RANKING_METRICS) + NATIVE_METRICS + ("span_reachability",)


def native_rankings(result: Mapping[str, Any]) -> dict[str, list[Hashable]] | None:
    """旧产物缺少完整排名时不推测；独立函数排名必须来自全部预测实体。"""
    ranks = result.get("rankings")
    if ranks is None:
        return None
    if (result.get("ranking_scope") != "inspected" or not isinstance(ranks, Mapping)
            or set(ranks) != {"files", "entities", "functions"}):
        raise ValueError("完整排名必须声明已检查位置范围并包含文件、实体和函数")
    keys = {}
    for level, plural in (("file", "files"), ("entity", "entities"), ("function", "functions")):
        entries = ranks[plural]
        if not isinstance(entries, (list, tuple)):
            raise ValueError("完整排名必须是位置列表")
        identities = []
        for item in entries:
            if not isinstance(item, Mapping) or not isinstance(item.get("path"), str) or not item["path"]:
                raise ValueError("完整排名缺少有效路径")
            if level == "file":
                key = item["path"]
            else:
                if (not isinstance(item.get("symbol"), str) or not item["symbol"]
                        or type(item.get("start_line")) is not int or item["start_line"] <= 0
                        or item.get("entity_kind") not in (*FUNCTION_KINDS, "class")):
                    raise ValueError("完整实体排名缺少有效坐标或实体类型")
                key = (item["path"], item["symbol"], item["start_line"])
            identities.append(key)
        if len(identities) != len(set(identities)):
            raise ValueError("完整排名存在重复位置")
        keys[level] = identities
    if list(ranks["functions"]) != [item for item in ranks["entities"]
                                    if item["entity_kind"] in FUNCTION_KINDS]:
        raise ValueError("完整函数排名必须投影全部实体，不能遗漏候选或按 Gold 筛选")
    for plural in ("files", "entities"):
        short = result.get(plural, [])
        if list(short) != list(ranks[plural][:len(short)]):
            raise ValueError("短列表必须是同粒度完整排名的前缀")
    return keys


def ranking_metrics(predictions: Iterable[Hashable], expected: Iterable[Hashable],
                    k: int) -> dict[str, float | None]:
    """先按位置去重再截断；每任务 AP 的宏平均就是 MAP。"""
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        raise ValueError("排名指标的 K 必须是正整数")
    relevant = set(expected)
    if not relevant:
        return dict.fromkeys(RANKING_METRICS)
    ranked = list(dict.fromkeys(predictions))[:k]
    hits = 0
    dcg = average_precision = reciprocal_rank = 0.0
    for rank, prediction in enumerate(ranked, 1):
        if prediction in relevant:
            hits += 1
            dcg += 1.0 / log2(rank + 1)
            average_precision += hits / rank
            if not reciprocal_rank:
                reciprocal_rank = 1.0 / rank
    ideal_dcg = sum(1.0 / log2(rank + 1) for rank in range(1, min(k, len(relevant)) + 1))
    return {"recall": hits / len(relevant), "ndcg": dcg / ideal_dcg,
            "mrr": reciprocal_rank, "precision": hits / k,
            "map": average_precision / len(relevant), "strict_acc": float(hits == len(relevant))}


def task_metrics(result: Mapping[str, Any], gold: GoldLocations) -> dict[str, float | None]:
    files = [item["path"] for item in result.get("files", [])]
    entities = [(item["path"], item["symbol"], item["start_line"])
                for item in result.get("entities", [])]
    # Function 排名只投影预测中的函数和方法，不能用 Gold 来筛选预测。
    functions = [(item["path"], item["symbol"], item["start_line"])
                 for item in result.get("entities", []) if item.get("entity_kind") in FUNCTION_KINDS]
    expected = [entity.key for entity in gold.entities] if gold.entity_status == "ok" else []
    expected_functions = [entity.key for entity in gold.entities if entity.kind in FUNCTION_KINDS]
    if gold.entity_status != "ok":
        expected_functions = []
    output = {}
    for (level, k), predictions, targets in zip(RANKING_CUTOFFS,
                                               (files, entities, functions),
                                               (gold.files, expected, expected_functions)):
        output.update({f"{level}_{name}@{k}": value
                       for name, value in ranking_metrics(predictions, targets, k).items()})
    native = native_rankings(result)
    output.update(dict.fromkeys(NATIVE_METRICS))
    if native is not None:
        for (level, k), targets in zip(RANKING_CUTOFFS, (gold.files, expected, expected_functions)):
            predictions = native[level]
            output.update({f"native_{level}_{name}@{k}": value
                           for name, value in ranking_metrics(predictions, targets, k).items()
                           if name != "strict_acc"})
            full = ranking_metrics(predictions, targets, max(1, len(predictions)))
            output.update({f"native_{level}_{name}": full[name] for name in ("mrr", "map")})
    spans = result.get("spans", [])
    reached = []
    for target in gold.spans:
        reached.append(any(item["path"] == target.path and item["start_line"] <= target.end_line
                           and target.start_line <= item["end_line"] for item in spans))
    output.update({
        "span_reachability": mean(reached) if reached else None,
        "span_output_lines": float(sum(item["end_line"] - item["start_line"] + 1 for item in spans)),
    })
    return output


def evaluation_fields(result: Mapping[str, Any], gold: GoldLocations) -> dict[str, Any]:
    functions = sum(entity.kind in FUNCTION_KINDS for entity in gold.entities)
    return {"metrics": task_metrics(result, gold), "gold_status": gold.status,
            "entity_gold_status": gold.entity_status,
            "function_gold_status": (gold.entity_status if gold.entity_status != "ok"
                                     else "ok" if functions else "not_applicable"),
            "gold_counts": {"files": len(gold.files), "entities": len(gold.entities),
                            "functions": functions, "spans": len(gold.spans)},
            "native_ranking_status": "saved" if result.get("rankings") is not None else "not_saved",
            "gold_mapping_errors": gold.mapping_errors}


def aggregate_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    completed = [row for row in records if row.get("status") == "completed"]
    failed = [row for row in records if row.get("status") == "runtime_failure"]
    values = defaultdict(list)
    for row in completed:
        for name, value in (row.get("metrics") or {}).items():
            if value is not None:
                values[name].append(value)
    metric_values = {name: mean(items) for name, items in sorted(values.items())}
    denominators = {name: len(items) for name, items in sorted(values.items())}
    return {"attempted": len(records), "completed": len(completed), "runtime_failures": len(failed),
            "native_rankings_saved": sum(row.get("rankings") is not None for row in completed),
            "failure_rate": len(failed) / len(records) if records else 0.0,
            "gold_errors": sum(row.get("gold_status") == "error" for row in completed),
            "entity_mapping_errors": sum(row.get("entity_gold_status") == "mapping_error" for row in completed),
            "metrics": metric_values, "denominators": denominators,
            "mean_inspected_tokens": mean([row.get("usage", {}).get("inspected_tokens", 0)
                                           for row in completed]) if completed else 0.0,
            "generative_requests": sum(row.get("usage", {}).get("generative_requests", 0) for row in records),
            "zero_generation_completed_ratio": mean([
                row.get("usage", {}).get("generative_requests", 0) == 0 for row in completed
            ]) if completed else 0.0}
