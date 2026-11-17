"""校验官方名单、本地 Issue 身份与确定性分片；不读取修复标签。"""

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from contracts import Task
from exp.common.datasets import iter_task_inputs
from repository.runtime import RepositoryRuntime

COHORT_COUNTS = {"princeton-nlp/SWE-bench_Lite": 300, "princeton-nlp/SWE-bench_Verified": 500}


def load_cohort(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    cohort = json.loads(raw)
    count = COHORT_COUNTS.get(cohort.get("dataset"))
    ids = cohort.get("instance_ids", [])
    tasks = cohort.get("tasks", [])
    if (count is None or cohort.get("split") != "test" or cohort.get("count") != count
            or len(ids) != count or len(set(ids)) != count or len(tasks) != count
            or any(not isinstance(key, str) or not key for key in ids)
            or {row.get("instance_id") for row in tasks} != set(ids)):
        raise ValueError("公开基准名单必须包含完整、无重复的官方 Lite 300 或 Verified 500 实例")
    for row in tasks:
        if any(not isinstance(row.get(name), str) or not row[name]
               for name in ("repo", "base_commit", "problem_sha256")):
            raise ValueError("公开基准名单缺少仓库、提交或 Issue 摘要")
    return {**cohort, "instance_ids": sorted(ids), "sha256": sha256(raw).hexdigest()}


def shard_ids(cohort: dict[str, Any], index: int, count: int) -> list[str]:
    if (type(index) is not int or type(count) is not int or count <= 0
            or count > len(cohort["instance_ids"]) or not 0 <= index < count):
        raise ValueError("分片数量和编号不合法；编号从零开始，不能产生空分片")
    return cohort["instance_ids"][index::count]


def validate_inputs(config: dict[str, Any], cohort: dict[str, Any]) -> dict[str, Any]:
    if config.get("limit") is not None or config.get("split") != "test" or not config.get("evaluation"):
        raise ValueError("公开基准入口要求完整 test 名单与离线评价，不接受任务数量上限")
    expected = {row["instance_id"]: row for row in cohort["tasks"]}
    samples = {}
    for sample in iter_task_inputs(Path(config["tasks"]),
                                   Path(config["requirements"]) if config.get("requirements") else None,
                                   "test", instance_ids=set(expected)):
        key = sample.online["instance_id"]
        if key in samples:
            raise ValueError("本地任务含有重复的公开实例")
        target = expected[key]
        for name in ("repo", "base_commit"):
            if sample.online.get(name) != target[name]:
                raise ValueError(f"本地任务与官方名单身份不同：{key}")
        if sha256(sample.online["problem_statement"].encode("utf-8")).hexdigest() != target["problem_sha256"]:
            raise ValueError(f"本地 Issue 正文与官方名单不同：{key}")
        samples[key] = sample.online
    if set(samples) != set(expected):
        raise ValueError("本地任务没有覆盖完整官方名单")
    requirements = 0
    issues = []
    with RepositoryRuntime(config["database"]) as repository:
        for key, online in samples.items():
            try:
                task = Task.from_mapping(online)
                if not task.requirements:
                    raise ValueError("任务缺少已标注需求")
                requirements += len(task.requirements)
                repository.bind(task.repo, task.base_commit)
            except Exception as error:
                # 预检不剔除失败样本，实际运行仍按原名单尝试并单列失败。
                issues.append({"instance_id": key, "error": str(error)})
    return {"dataset": cohort["dataset"], "count": len(samples), "requirements": requirements,
            "input_issues": issues, "new_model_requests": 0}
