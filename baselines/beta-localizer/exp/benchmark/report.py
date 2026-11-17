"""检查完整分片与输入版本后汇总公开基准，历史预测和用量保持原样。"""

import argparse
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from statistics import mean
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

from exp.benchmark.cohort import load_cohort, shard_ids
from exp.common.manifest import file_version, source_digest, write_json
from exp.evaluation.metrics import METRIC_PROTOCOL, NATIVE_METRICS, aggregate_records, native_rankings, ranking_metrics
from exp.evaluation.efficiency import summarize_efficiency
from exp.evaluation.replay import reevaluate_records

logger = logging.getLogger(__name__)
LITE = "princeton-nlp/SWE-bench_Lite"
VERIFIED = "princeton-nlp/SWE-bench_Verified"
# 对应 docs 中已核对的公开最高值；不同名单的 NDCG 不冒充已对齐。
TARGETS = {"native_file_mrr": (.900, (LITE,)),
           "native_file_map": (.705, (LITE, VERIFIED)),
           "native_file_ndcg@5": (.8714, ()),
           "native_function_mrr": (.531, (VERIFIED,)),
           "native_function_map": (.465, (LITE,)),
           "native_function_ndcg@10": (.6593, ())}


def author_scope(cohort: dict, records: list[dict], directory: Path) -> dict:
    manifest_path, labels_path = directory / "manifest.json", directory / "labels.jsonl"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = {row["instance_id"]: row for row in cohort["tasks"]}
    ids, excluded = manifest["instance_ids"], manifest["excluded_instances"]
    if (cohort["dataset"] != LITE or manifest.get("dataset") != "czlll/SWE-bench_Lite"
            or manifest.get("count") != 274 or manifest.get("parent_sha256") != cohort["sha256"]
            or len(ids) != 274 or len(set(ids)) != 274 or len(excluded) != 26 or len(set(excluded)) != 26
            or set(ids) != set(expected) - set(excluded)
            or {row["instance_id"]: row for row in manifest["tasks"]} != {key: expected[key] for key in ids}):
        raise ValueError("作者评价必须使用经核对的 Lite 274 身份名单，不能临时筛选任务")
    labels = {}
    for line in labels_path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        key = item["instance_id"]
        edits = item["edit_functions"]
        if (key in labels or not edits or not item["files"] or not item["entities"]
                or set(item["entities"]) != {value.removesuffix(".__init__") for value in edits}
                or set(item["files"]) != {value.split(":", 1)[0] for value in edits}):
            raise ValueError("作者离线标签重复、为空或与原始 edit_functions 不一致")
        labels[key] = item
    if set(labels) != set(ids):
        raise ValueError("作者离线标签与身份名单不一致")
    predictions = [row for row in records if row["instance_id"] in labels]
    completed = [row for row in predictions if row["status"] == "completed"]
    per_task = []
    for row in completed:
        gold = labels[row["instance_id"]]
        files = [item["path"] for item in row["rankings"]["files"]]
        # 作者所谓 Function 包括类，构造方法与类归并；错排实体仍留在预测中。
        entities = [f"{item['path']}:{item['symbol']}".removesuffix(".__init__")
                    for item in row["rankings"]["entities"]]
        values = {}
        for level, ranked, targets, k in (("file", files, gold["files"], 5),
                                           ("function", entities, gold["entities"], 10)):
            values.update({f"author_{level}_{name}@{k}": value
                           for name, value in ranking_metrics(ranked, targets, k).items()
                           if name in ("ndcg", "recall", "precision")})
        per_task.append({"instance_id": row["instance_id"], "metrics": values})
    metrics = {key: mean(row["metrics"][key] for row in per_task) for key in per_task[0]["metrics"]} if per_task else {}
    targets = {key: {"value": metrics.get(key), "public_highest": highest,
                      "minimum": round(highest - .10, 4),
                      "meets_threshold": metrics[key] >= round(highest - .10, 4) if key in metrics else None}
               for key, highest in (("author_file_ndcg@5", .8714), ("author_function_ndcg@10", .6593))}
    return {"dataset": manifest["dataset"], "count": 274, "completed": len(completed),
            "runtime_failures": len(predictions) - len(completed), "new_model_requests": 0,
            "label_scope": "作者 edit_functions，含类并归并构造方法；与纯 callable Function 分开",
            "normalization": "按 path:symbol 匹配，构造方法归并后去重再截断，不用 Gold 筛选预测",
            "denominator": "完成口径；失败单列；完成空输出计零",
            "evaluator_source_sha256": source_digest(PROJECT_ROOT),
            "inputs": {"manifest": file_version(str(manifest_path)), "labels": file_version(str(labels_path))},
            "evaluator": manifest["evaluator"], "metrics": metrics, "public_targets": targets,
            "per_task": per_task}


def collect(cohort_path: Path, directories: list[Path], reevaluate: bool = False,
            author_labels: Path | None = None) -> tuple[list[dict], dict[str, Any]]:
    cohort = load_cohort(cohort_path)
    expected = {row["instance_id"]: row for row in cohort["tasks"]}
    records, manifests, shards, evaluations = [], [], set(), []
    shard_count = None
    for directory in directories:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        benchmark = manifest.get("benchmark", {})
        if (manifest.get("status") != "completed" or manifest.get("metric_protocol") != METRIC_PROTOCOL
                or benchmark.get("dataset") != cohort["dataset"] or benchmark.get("count") != cohort["count"]
                or benchmark.get("cohort_sha256") != cohort["sha256"]):
            raise ValueError("只接受同一完整公开名单、现行指标版本且已结束的基准运行")
        index, count = benchmark.get("shard_index"), benchmark.get("shard_count")
        ids = shard_ids(cohort, index, count)
        if shard_count is None:
            shard_count = count
        if count != shard_count or index in shards or manifest.get("instance_ids") != ids:
            raise ValueError("分片数量、编号或实际实例清单不一致")
        shards.add(index)
        if manifest["config"].get("limit") is not None or not manifest["config"].get("evaluation"):
            raise ValueError("正式基准不能截断任务或关闭离线评价")
        for name, version in manifest["inputs"].items():
            if file_version(version["path"]) != version:
                raise ValueError(f"公开基准输入在运行后发生变化：{name}")
        if manifests:
            for name in ("source_sha256", "inputs", "runtime", "models", "metric_protocol"):
                if manifests[0].get(name) != manifest.get(name):
                    raise ValueError(f"公开基准分片的 {name} 不同")
        rows = [json.loads(line) for line in (directory / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()]
        if len(rows) != len(ids) or {row["instance_id"] for row in rows} != set(ids):
            raise ValueError("分片产物缺少任务或包含重复实例")
        for row in rows:
            target = expected[row["instance_id"]]
            if any(row.get(name) != target[name] for name in ("repo", "base_commit")):
                raise ValueError("公开基准结果与官方仓库或提交不同")
            if row.get("status") not in ("completed", "runtime_failure"):
                raise ValueError("公开基准结果状态不合法")
            if row["status"] == "completed" and native_rankings(row) is None:
                raise ValueError("公开基准完成结果没有保存完整原生排名")
            if row["status"] == "completed" and row.get("gold_status") != "error":
                if (not row.get("gold_status") or row.get("native_ranking_status") != "saved"
                        or not set(NATIVE_METRICS) <= set(row.get("metrics", {}))):
                    raise ValueError("公开基准完成结果缺少原生指标或离线评价状态")
        if reevaluate:
            reviewed, metadata = reevaluate_records(manifest, {row["instance_id"]: row for row in rows})
            rows = list(reviewed.values())
            evaluations.append(metadata)
        records.extend(rows)
        manifests.append(manifest)
    if shards != set(range(shard_count or 0)) or len(records) != cohort["count"]:
        raise ValueError("公开基准分片不齐全，不能将部分任务汇总为正式成绩")
    records.sort(key=lambda row: row["instance_id"])
    summary = aggregate_records(records)
    # 主报告只展示召回和排名指标，内部历史字段不改变也不展示。
    summary["metrics"] = {key: value for key, value in summary["metrics"].items() if "acc" not in key}
    summary["denominators"] = {key: value for key, value in summary["denominators"].items() if "acc" not in key}
    targets = {}
    gold_ok = not summary["gold_errors"] and not summary["entity_mapping_errors"]
    for key, (highest, datasets) in TARGETS.items():
        value = summary["metrics"].get(key)
        aligned = cohort["dataset"] in datasets
        minimum = round(highest - .10, 4)
        targets[key] = {"value": value, "public_highest": highest, "minimum": minimum,
                        "dataset_aligned": aligned,
                        "meets_threshold": value >= minimum if aligned and gold_ok and value is not None else None}
    report = {"dataset": cohort["dataset"], "cohort_count": cohort["count"],
              "efficiency": summarize_efficiency(records),
              "cohort_sha256": cohort["sha256"], "shard_count": shard_count,
              "source_sha256": manifests[0]["source_sha256"], "metric_protocol": METRIC_PROTOCOL,
              "models": manifests[0]["models"], "runtime": manifests[0]["runtime"],
              "offline_reevaluations": evaluations,
              "author_scope": author_scope(cohort, records, author_labels) if author_labels is not None else None,
              "runs": [str(path.resolve()) for path in directories], "summary": summary,
              "public_targets": targets,
              "target_scope": "原生 MRR/MAP 按对应名单判断；LocAgent NDCG 在独立作者范围报告中判断",
              "all_goal_targets_verified": all(item["meets_threshold"] is True for item in targets.values()),
              "discriminative_requests": sum(row.get("usage", {}).get("discriminative_requests", 0) for row in records),
              "feedback_failures": sum(row.get("usage", {}).get("feedback_failures", 0) for row in records),
              "feedback_skipped": sum(row.get("usage", {}).get("feedback_skipped", 0) for row in records),
              "mean_latency_seconds": sum(row.get("usage", {}).get("latency_seconds", 0) for row in records)
                                      / len(records),
              "reported_at": datetime.now(timezone.utc).isoformat()}
    return records, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="汇总完整公开基准的全部分片")
    parser.add_argument("--cohort", type=Path, required=True, help="官方完整基准名单")
    parser.add_argument("--run", type=Path, action="append", required=True, help="分片运行目录，可重复指定")
    parser.add_argument("--output", type=Path, required=True, help="新的报告目录")
    parser.add_argument("--reevaluate", action="store_true", help="保留原预测与用量，以现行 Gold 构造器离线重评")
    parser.add_argument("--author-labels", type=Path, help="可选 LocAgent 274 名单与独立标签的构建目录，仅供离线评价")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s：%(message)s")
    try:
        records, report = collect(args.cohort, args.run, args.reevaluate, args.author_labels)
        args.output.mkdir(parents=True, exist_ok=False)
        write_json(args.output / "report.json", report)
        with (args.output / "results.jsonl").open("x", encoding="utf-8") as stream:
            for row in records:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        logger.info("完整基准汇总：%s，尝试 %s，完成 %s，失败 %s，报告 %s",
                    report["dataset"], report["summary"]["attempted"], report["summary"]["completed"],
                    report["summary"]["runtime_failures"], args.output)
        return 0
    except Exception:
        logger.exception("公开基准汇总失败")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
