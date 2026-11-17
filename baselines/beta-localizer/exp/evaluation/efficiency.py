"""按全部尝试任务汇总真实资源，缺失用量不补零，不从串行耗时推算并行吞吐。"""

from collections import Counter
from collections.abc import Mapping, Sequence
import math
from statistics import mean, median
from typing import Any

KINDS = ("generative", "discriminative", "embedding")
EFFICIENCY_PROTOCOL = "localization-efficiency-v1"


def distribution(values: Sequence[float], attempted: int) -> dict[str, Any]:
    ordered = sorted(values)
    if not ordered:
        return {"observed": 0, "missing": attempted, "mean": None, "median": None, "p95": None}
    position = (len(ordered) - 1) * .95
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return {"observed": len(ordered), "missing": attempted - len(ordered),
            "mean": mean(ordered), "median": median(ordered),
            "p95": ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)}


def _number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0


def _integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def _tokens(rows: list[dict], name: str, requests: int, ledger_complete: bool) -> dict[str, Any]:
    values = [row[name] for row in rows if _integer(row.get(name))]
    missing = requests - len(values)
    return {"reported": sum(values), "unreported_requests": missing,
            "total": sum(values) if ledger_complete and not missing else None}


def _cost(rows: list[dict], pricing: Mapping[str, Any] | None, complete: bool) -> dict[str, Any]:
    if not rows and complete:
        return {"total": 0.0, "reported_subtotal": 0.0, "unpriced_requests": 0,
                "currency": pricing.get("currency") if pricing else None}
    subtotal, unpriced = 0.0, 0
    for row in rows:
        price = (pricing or {}).get("models", {}).get(row.get("model"), {})
        inputs, outputs = row.get("input_tokens"), row.get("output_tokens")
        if (not price.get("verified_source") or not (pricing or {}).get("currency")
                or not _integer(inputs) or not _integer(outputs)
                or not _number(price.get("input_per_million")) or not _number(price.get("output_per_million"))):
            unpriced += 1
            continue
        subtotal += (inputs * price["input_per_million"] + outputs * price["output_per_million"]) / 1_000_000
    return {"total": subtotal if complete and not unpriced else None,
            "reported_subtotal": subtotal if len(rows) > unpriced else None,
            "unpriced_requests": unpriced, "currency": pricing.get("currency") if pricing else None}


def summarize_efficiency(records: Sequence[Mapping[str, Any]], *, wall_seconds: float | None = None,
                         pricing: Mapping[str, Any] | None = None) -> dict[str, Any]:
    attempted = len(records)
    usages = [record.get("usage") or {} for record in records]
    known = [isinstance(usage.get("requests"), list) for usage in usages]
    models = {}
    for kind in KINDS:
        rows, requests, samples, missing_rows, invocations, cache_hits = [], 0, 0, 0, 0, 0
        missing_invocation_tasks = 0
        for usage, present in zip(usages, known):
            items = [row for row in (usage["requests"] if present else []) if row.get("kind") == kind]
            count = usage.get(kind + "_requests", len(items))
            sample_count = usage.get(kind + "_samples", sum(row.get("samples", 0) for row in items))
            if not _integer(count) or count < len(items) or not _integer(sample_count):
                raise ValueError("请求账本的计数与明细不一致")
            requests += count
            samples += sample_count
            missing_rows += count - len(items)
            rows.extend(items)
            hits = usage.get(kind + "_cache_hits", 0)
            if not _integer(hits):
                raise ValueError("模型缓存命中计数必须是非负整数")
            cache_hits += hits
            calls = usage.get(kind + "_invocations")
            if calls is None:
                if present and count == len(items) and all(_integer(row.get("attempt")) for row in items):
                    calls = sum(row["attempt"] == 0 for row in items) + hits
                else:
                    missing_invocation_tasks += 1
                    calls = hits
            if not _integer(calls) or calls < hits:
                raise ValueError("模型逻辑调用计数与缓存命中不一致")
            invocations += calls
        complete = all(known) and not missing_rows
        inputs = _tokens(rows, "input_tokens", requests, complete)
        outputs = _tokens(rows, "output_tokens", requests, complete)
        total = inputs["total"] + outputs["total"] if inputs["total"] is not None and outputs["total"] is not None else None
        batches = [row["samples"] for row in rows if _integer(row.get("samples"))]
        elapsed = [row["elapsed_seconds"] for row in rows if _number(row.get("elapsed_seconds"))]
        models[kind] = {"requests": requests, "requests_per_attempt": requests / attempted if attempted else None,
            "samples": samples, "samples_per_attempt": samples / attempted if attempted else None,
            "completed_requests": sum(row.get("status") == "completed" for row in rows),
            "failed_requests": sum(row.get("status") == "failed" for row in rows),
            "unfinished_requests": sum(row.get("status") not in ("completed", "failed") for row in rows),
            "retry_requests": sum(_integer(row.get("attempt")) and row["attempt"] > 0 for row in rows),
            "logical_invocations": invocations if not missing_invocation_tasks else None,
            "logical_invocations_per_attempt": invocations / attempted if attempted and not missing_invocation_tasks else None,
            "missing_invocation_tasks": missing_invocation_tasks,
            "cache_hits": cache_hits, "missing_ledger_tasks": known.count(False), "missing_request_rows": missing_rows,
            "input_tokens": inputs, "output_tokens": outputs, "total_tokens": total,
            "input_tokens_per_attempt": inputs["total"] / attempted if attempted and inputs["total"] is not None else None,
            "output_tokens_per_attempt": outputs["total"] / attempted if attempted and outputs["total"] is not None else None,
            "total_tokens_per_attempt": total / attempted if attempted and total is not None else None,
            "batch_samples": distribution(batches, requests),
            "small_batch_requests": sum(value <= 2 for value in batches),
            "request_latency_seconds": distribution(elapsed, requests),
            "cost": _cost(rows, pricing, complete)}
        models[kind]["cost"]["per_attempt"] = (models[kind]["cost"]["total"] / attempted
            if attempted and models[kind]["cost"]["total"] is not None else None)
    latencies = [usage["latency_seconds"] for usage in usages if _number(usage.get("latency_seconds"))]
    stages, stage_elapsed, stage_calls, local = Counter(), Counter(), Counter(), Counter()
    timed = [usage for usage in usages if usage.get("timing_protocol") == "exclusive-stages-v1"
             and usage.get("timing_open_stages") == 0]
    for usage in timed:
        stages.update(usage.get("stage_seconds", {}))
        stage_elapsed.update(usage.get("stage_elapsed_seconds", {}))
        stage_calls.update(usage.get("stage_calls", {}))
    local_keys = ("inspected_tokens", "analysis_tokens", "parsed_files", "code_views",
                  "repair_score_cache_hits", "repair_score_cache_misses", "support_score_cache_hits",
                  "support_score_cache_misses", "syntax_cache_hits", "entity_index_cache_hits", "fact_index_cache_hits")
    for usage in usages:
        local.update({key: usage[key] for key in local_keys if _number(usage.get(key))})
    rounds = [usage["agent_interaction_rounds"] for usage in usages if _integer(usage.get("agent_interaction_rounds"))]
    completed = sum(record.get("status") == "completed" for record in records)
    costs = [models[kind]["cost"]["total"] for kind in KINDS]
    cost_total = sum(costs) if all(value is not None for value in costs) else None
    generation = models["generative"]
    interaction_rounds = (generation["logical_invocations"] - generation["cache_hits"]
                          if generation["logical_invocations"] is not None else None)
    return {"protocol": EFFICIENCY_PROTOCOL, "denominator": "all_attempts", "attempted": attempted,
        "completed": completed, "runtime_failures": sum(record.get("status") == "runtime_failure" for record in records),
        "models": models, "task_latency_seconds": distribution(latencies, attempted),
        "paper_online_latency_seconds": None,
        "paper_online_latency_status": "当前计时包含按需解析与建索引，不能冒充预计算完成后的在线延迟",
        "generative_interaction_rounds": {"total": interaction_rounds,
            "per_attempt": interaction_rounds / attempted if attempted and interaction_rounds is not None else None,
            "missing_tasks": generation["missing_invocation_tasks"],
            "scope": "新生成交互计一轮；缓存命中与同轮传输重试不增加轮数，agent循环另列"},
        "agent_interaction_rounds": {"total": sum(rounds) if len(rounds) == attempted else None,
            "per_attempt": sum(rounds) / attempted if attempted and len(rounds) == attempted else None,
            "missing_tasks": attempted - len(rounds)},
        "stage_timing": {"observed_tasks": len(timed), "missing_tasks": attempted - len(timed),
            "exclusive_seconds": dict(stages), "inclusive_seconds": dict(stage_elapsed), "calls": dict(stage_calls),
            "scope": "阶段包含/扣除子阶段分别报告，包含耗时不得相加"},
        "local_resources": {key: {"reported_total": local[key],
                                  "observed_tasks": sum(_number(usage.get(key)) for usage in usages)}
                            for key in local_keys},
        "cost": {"total": cost_total, "per_attempt": cost_total / attempted if attempted and cost_total is not None else None,
                 "currency": pricing.get("currency") if pricing else None},
        "throughput": {"wall_seconds": wall_seconds,
            "completed_per_hour": completed * 3600 / wall_seconds if _number(wall_seconds) and wall_seconds > 0 else None,
            "scope": "实际批次墙钟时间；包含数据准备和离线评价，不以任务耗时之和推算并行墙钟"},
        "limitations": ["生成步骤、HTTP请求与agent交互轮数分别计量", "重排样本数包含重复评分，不代表唯一候选数",
                         "缺失token及费用不补零，reported仅代表服务已报告的部分", "费用未包含未知的历史需求生成成本"]}
