"""记录运行配置、源码摘要与输入版本，不读取或散列整个大型快照库。"""

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Any
from options import RuntimeOptions
from ranking.scorer import RuleScorer
from exp.evaluation.metrics import METRIC_PROTOCOL
from exp.common.protocol import output_protocol

SOURCE_DIGEST_PROTOCOL = "src-and-active-exp-v2"


def source_files(root: Path) -> list[Path]:
    files = []
    for directory in (root / "src", root / "exp"):
        for folder, directories, names in os.walk(directory):
            # 运行产物和负结果归档不参与现行源码身份，也不能递归扫描自身冻结副本。
            directories[:] = sorted(name for name in directories
                                    if name not in ("results", "research", "_tmp", "__pycache__"))
            files.extend(Path(folder) / name for name in names if name.endswith(".py"))
    return sorted(files)


def file_version(path: str) -> dict[str, Any]:
    value = Path(path)
    stat = value.stat()
    return {"path": str(value.resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def source_digest(root: Path) -> str:
    digest = sha256()
    for path in source_files(root):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def build_manifest(root: Path, config: dict[str, Any], options: RuntimeOptions) -> dict[str, Any]:
    return {"status": "running", "source_sha256": source_digest(root), "config": config,
            "source_digest_protocol": SOURCE_DIGEST_PROTOCOL,
            "metric_protocol": METRIC_PROTOCOL,
            "output_protocol": output_protocol(),
            "runtime": asdict(options),
            "scorer": RuleScorer.model_id if options.scorer_mode == "rule" else "api-discriminative",
            "inputs": {key: file_version(config[key]) for key in
                       ("database", "tasks", "requirements", "benchmark_manifest")
                       if config.get(key)}}
