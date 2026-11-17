"""JSON 与实验入口相邻，src 只接收已校验的 RuntimeOptions。"""

from dataclasses import fields
import json
from pathlib import Path
from typing import Any
from options import RuntimeOptions


def load_config(path: Path) -> dict[str, Any]:
    path = path.resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("实验配置必须是 JSON 对象")
    known = {"database", "tasks", "output", "requirements", "split", "limit", "evaluation", "runtime",
             "benchmark_manifest"}
    if set(data) - known:
        raise ValueError("实验 JSON 包含未知字段；API 地址、密钥和模型配置统一放在 env")
    required = ("database", "tasks", "output")
    for field in required:
        if not data.get(field):
            raise ValueError(f"实验配置缺少 {field}")
    for field in (*required, "requirements", "benchmark_manifest"):
        if data.get(field):
            value = Path(data[field])
            data[field] = str((path.parent / value).resolve()) if not value.is_absolute() else str(value.resolve())
    runtime_options(data.get("runtime", {}))
    data["config_path"] = str(path)
    return data


def runtime_options(data: dict[str, Any]) -> RuntimeOptions:
    known = {field.name for field in fields(RuntimeOptions)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"未知运行参数：{', '.join(sorted(unknown))}")
    return RuntimeOptions(**data)
