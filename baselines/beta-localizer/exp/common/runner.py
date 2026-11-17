"""逐任务落盘结果，成功定位和离线 Gold 处理分别统计。"""

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4
from exp.common.components import create_localizer
from exp.common.config import runtime_options
from exp.common.datasets import iter_task_inputs
from exp.common.manifest import build_manifest, write_json
from exp.evaluation.gold import build_gold
from exp.evaluation.metrics import aggregate_records, evaluation_fields
from exp.evaluation.efficiency import summarize_efficiency
from localizer import LocalizationFailure
from repository.runtime import RepositoryRuntime

logger = logging.getLogger(__name__)


def run(config: dict[str, Any], instance_ids: set[str] | None = None,
        env_path: Path | None = None, benchmark: dict[str, Any] | None = None) -> Path:
    if instance_ids is not None and not instance_ids:
        raise ValueError("显式实例清单不能为空")
    root = Path(__file__).resolve().parents[2]
    batch_started = monotonic()
    options = runtime_options(config.get("runtime", {}))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = Path(config["output"]) / f"{stamp}-{uuid4().hex[:8]}"
    output.mkdir(parents=True, exist_ok=False)
    manifest = build_manifest(root, config, options)
    manifest["instance_ids"] = sorted(instance_ids) if instance_ids else None
    if benchmark is not None:
        manifest["benchmark"] = benchmark
    write_json(output / "manifest.json", manifest)
    records = []
    try:
        with RepositoryRuntime(config["database"]) as repository, (output / "results.jsonl").open("x", encoding="utf-8") as stream:
            localizer = create_localizer(repository, options, output, env_path)
            manifest["models"] = localizer.model_metadata()
            manifest["scorer"] = manifest["models"]["scorer"]
            write_json(output / "manifest.json", manifest)
            inputs = iter_task_inputs(Path(config["tasks"]),
                                      Path(config["requirements"]) if config.get("requirements") else None,
                                      config.get("split"), config.get("limit"), instance_ids,
                                      bool(config.get("evaluation")))
            for sample in inputs:
                instance_id = sample.online.get("instance_id", "未知实例")
                try:
                    record = localizer.localize(sample.online).to_dict()
                except Exception as error:
                    record = {"instance_id": instance_id, "repo": sample.online.get("repo"),
                              "base_commit": sample.online.get("base_commit"), "status": "runtime_failure",
                              "error_type": type(error).__name__, "error": str(error),
                              "usage": error.usage if isinstance(error, LocalizationFailure) else {},
                              "trace_reference": error.trace_reference if isinstance(error, LocalizationFailure) else None}
                    logger.error("任务运行失败：%s，%s", instance_id, error)
                if record["status"] == "completed" and config.get("evaluation"):
                    try:
                        if sample.gold_patch is None:
                            raise ValueError("评价模式缺少离线 patch 字段")
                        gold = build_gold(sample.gold_patch,
                                          repository.bind(sample.online["repo"], sample.online["base_commit"]),
                                          options.target_roles)
                        record.update(evaluation_fields(record, gold))
                    except Exception as error:
                        record["gold_status"] = "error"
                        record["gold_error"] = str(error)
                        logger.error("离线 Gold 处理失败：%s，%s", instance_id, error)
                records.append(record)
                stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                stream.flush()
                logger.info("已保存任务 %s：%s", len(records), instance_id)
        if instance_ids is not None and (len(records) != len(instance_ids)
                                        or {row["instance_id"] for row in records} != instance_ids):
            raise ValueError("实际运行实例与请求清单不一致，不能把缺失任务当作完成")
        summary = aggregate_records(records)
        efficiency = summarize_efficiency(records, wall_seconds=monotonic() - batch_started)
        write_json(output / "efficiency.json", efficiency)
        write_json(output / "summary.json", summary)
        manifest.update(status="completed", summary=summary, efficiency=efficiency,
                        completed_at=datetime.now(timezone.utc).isoformat())
        write_json(output / "manifest.json", manifest)
        logger.info("运行完成：尝试 %s，完成 %s，失败 %s；产物 %s",
                    summary["attempted"], summary["completed"], summary["runtime_failures"], output)
        return output
    except Exception as error:
        manifest.update(status="failed", error=str(error), attempted=len(records))
        write_json(output / "manifest.json", manifest)
        write_json(output / "summary.json", aggregate_records(records))
        raise
