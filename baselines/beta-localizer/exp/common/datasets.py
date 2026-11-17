"""只读数据适配；在线白名单与可选离线 patch 分开交付。"""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterator

ONLINE_FIELDS = ("instance_id", "repo", "base_commit", "problem_statement", "requirements")


def normalized_text(value: str) -> str:
    return " ".join(value.split())


class RequirementIndex:
    def __init__(self, path: Path):
        self.instances: dict[str, dict[str, Any]] = {}
        self.texts: dict[str, dict[str, Any]] = {}
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                text = normalized_text(row["problem_statement"])
                previous = self.texts.get(text)
                if previous is None or row.get("task_id", "") < previous.get("task_id", ""):
                    self.texts[text] = row
                if row.get("instance_id"):
                    self.instances[row["instance_id"]] = row

    def resolve(self, row: dict[str, Any]) -> list[dict[str, Any]]:
        text = normalized_text(row["problem_statement"])
        match = self.instances.get(row["instance_id"])
        if match is not None and normalized_text(match["problem_statement"]) != text:
            raise ValueError("需求记录的实例 ID 与 Issue 正文不一致")
        match = match if match is not None else self.texts.get(text)
        return list(match["requirements"]) if match is not None else []


@dataclass(frozen=True)
class TaskInput:
    online: dict[str, Any]
    gold_patch: str | None = None


def dataset_rows(path: Path, include_patch: bool = False) -> Iterator[dict[str, Any]]:
    if path.suffix.lower() == ".parquet":
        import pyarrow.parquet as pq
        parquet = pq.ParquetFile(path)
        desired = list(ONLINE_FIELDS) + ["split"] + (["patch"] if include_patch else [])
        columns = [name for name in desired if name in parquet.schema_arrow.names]
        for batch in parquet.iter_batches(batch_size=64, columns=columns):
            yield from batch.to_pylist()
    else:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    row = json.loads(line)
                    desired = (*ONLINE_FIELDS, "split", *(["patch"] if include_patch else []))
                    yield {name: row[name] for name in desired if name in row}


def iter_task_inputs(path: Path, requirements_path: Path | None = None,
                     split: str | None = None, limit: int | None = None,
                     instance_ids: set[str] | None = None,
                     include_patch: bool = False) -> Iterator[TaskInput]:
    if limit is not None and limit <= 0:
        raise ValueError("任务上限必须大于零")
    index = RequirementIndex(requirements_path) if requirements_path is not None else None
    count = 0
    for row in dataset_rows(path, include_patch):
        if split is not None and row.get("split") is not None and row["split"] != split:
            continue
        if instance_ids and row.get("instance_id") not in instance_ids:
            continue
        online = {name: row[name] for name in ONLINE_FIELDS if name in row}
        if not online.get("requirements") and index is not None:
            online["requirements"] = index.resolve(row)
        yield TaskInput(online, row.get("patch") if include_patch else None)
        count += 1
        if limit is not None and count >= limit:
            break
