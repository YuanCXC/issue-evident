"""只读历史预测与离线 Gold 重评，不组装定位器或模型客户端。"""

from copy import deepcopy
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any
from contracts import FileRole
from exp.common.datasets import iter_task_inputs
from exp.common.manifest import file_version, source_digest
from exp.evaluation.gold import build_gold
from exp.evaluation.metrics import METRIC_PROTOCOL, evaluation_fields
from repository.runtime import RepositoryRuntime

logger = logging.getLogger(__name__)
GOLD_FIELDS = ("metrics", "gold_status", "entity_gold_status", "function_gold_status",
               "gold_counts", "gold_mapping_errors", "gold_error", "native_ranking_status")


def reevaluate_records(manifest: dict[str, Any], records: dict[str, dict[str, Any]]) -> tuple[dict, dict]:
    if manifest.get("status") != "completed":
        raise ValueError("离线重评只接受已经结束的运行")
    ids = manifest.get("instance_ids")
    if not ids or len(ids) != len(set(ids)) or set(ids) != set(records):
        raise ValueError("离线重评的实例清单有重复或与结果不一致")
    config = manifest["config"]
    versions = {}
    for name in ("database", "tasks"):
        versions[name] = file_version(config[name])
        if versions[name] != manifest["inputs"][name]:
            raise ValueError(f"离线重评的数据版本与原运行不同：{name}")
    samples = {}
    for sample in iter_task_inputs(Path(config["tasks"]), split=config.get("split"),
                                   instance_ids=set(ids), include_patch=True):
        key = sample.online["instance_id"]
        if key in samples:
            raise ValueError("离线重评的任务数据包含重复实例")
        samples[key] = sample
    if set(samples) != set(records):
        raise ValueError("离线重评的任务数据缺少原运行实例")
    roles = tuple(FileRole(role) for role in manifest["runtime"]["target_roles"])
    output = deepcopy(records)
    with RepositoryRuntime(config["database"]) as repository:
        for key, row in output.items():
            if row["status"] != "completed":
                continue
            sample = samples[key]
            for name in ("repo", "base_commit"):
                if name in row and row[name] != sample.online[name]:
                    raise ValueError(f"历史预测与原任务的仓库或提交不一致：{key}")
            # 重新构造失败时不能让旧指标和旧 Gold 状态混入新汇总。
            for name in GOLD_FIELDS:
                row.pop(name, None)
            try:
                if sample.gold_patch is None:
                    raise ValueError("离线重评的任务缺少 patch 字段")
                gold = build_gold(sample.gold_patch,
                                  repository.bind(sample.online["repo"], sample.online["base_commit"]), roles)
                row.update(evaluation_fields(row, gold))
            except Exception as error:
                row.update(gold_status="error", gold_error=str(error))
                logger.error("离线重评 Gold 失败：%s，%s", key, error)
            logger.info("离线重评：%s", key)
    metadata = {"metric_protocol": METRIC_PROTOCOL,
                "evaluated_at": datetime.now(timezone.utc).isoformat(),
                "evaluator_source_sha256": source_digest(Path(__file__).resolve().parents[2]),
                "inputs": versions, "new_model_requests": 0,
                "completed_evaluated": sum(row["status"] == "completed" for row in output.values()),
                "gold_errors": sum(row.get("gold_status") == "error" for row in output.values()),
                "function_ranking": "短列表投影与完整函数排名分别统计；旧产物不推测未保存候选",
                "native_rankings_saved": sum(row.get("rankings") is not None
                                             for row in output.values() if row["status"] == "completed")}
    return output, metadata
