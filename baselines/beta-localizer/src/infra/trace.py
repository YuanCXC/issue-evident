"""每次运行使用独立事件流，避免覆盖已有或运行中的轨迹。"""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any
from uuid import uuid4
from contracts import identity


@dataclass(frozen=True)
class TraceEvent:
    instance_id: str
    requirement_id: str | None
    branch_id: str | None
    round: int
    event_type: str
    payload: dict[str, Any]


class TraceRecorder:
    def __init__(self, instance_id: str, directory: Path | None = None):
        self.instance_id = instance_id
        self.events: list[TraceEvent] = []
        self.path: Path | None = None
        self._stream = None
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
            self.path = directory / f"{identity(instance_id)}-{uuid4().hex[:12]}.jsonl"
            self._stream = self.path.open("x", encoding="utf-8")

    def record(self, event_type: str, requirement_id: str | None = None,
               round: int = 0, branch_id: str | None = None, **payload: Any) -> None:
        event = TraceEvent(self.instance_id, requirement_id, branch_id, round, event_type, payload)
        self.events.append(event)
        if self._stream is not None:
            self._stream.write(json.dumps(asdict(event), ensure_ascii=False, default=str) + "\n")
            self._stream.flush()

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
