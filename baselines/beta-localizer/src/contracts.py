"""在线输入、真实位置和短期操作的数据契约。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from hashlib import sha256
import json
from pathlib import PurePosixPath
from typing import Any, Mapping


def identity(*values: Any) -> str:
    text = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str)
    return sha256(text.encode("utf-8")).hexdigest()[:24]


def repository_path(value: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if not value or path.is_absolute() or ".." in path.parts or ":" in value:
        raise ValueError(f"不是合法的仓库相对路径：{value}")
    return path.as_posix()


class CandidateKind(StrEnum):
    FILE = "FILE"
    ENTITY = "ENTITY"
    SPAN = "SPAN"


class EntityKind(StrEnum):
    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"


class FileRole(StrEnum):
    SOURCE = "SOURCE"
    TEST = "TEST"
    DOC = "DOC"
    CONFIG = "CONFIG"
    SCHEMA = "SCHEMA"
    OTHER = "OTHER"


class CueKind(StrEnum):
    PATH = "PATH"
    SYMBOL = "SYMBOL"
    IDENTIFIER = "IDENTIFIER"
    EXCEPTION = "EXCEPTION"
    LITERAL = "LITERAL"
    TEXT = "TEXT"
    CONFIG = "CONFIG"
    TEST = "TEST"


class SearchStatus(StrEnum):
    ACTIVE = "ACTIVE"
    STOPPED = "STOPPED"
    EXHAUSTED = "EXHAUSTED"


class ControlAction(StrEnum):
    CONTINUE = "CONTINUE"
    SWITCH = "SWITCH"
    FORK = "FORK"
    BACKTRACK = "BACKTRACK"
    STOP = "STOP"


@dataclass(frozen=True, slots=True)
class Requirement:
    id: str
    claim: str
    requirement_type: str | None = None
    issue_evidence: str | None = None
    mandatory: bool | None = None
    type_original: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not isinstance(self.claim, str) or not self.id.strip() or not self.claim.strip():
            raise ValueError("需求 ID 和 claim 不能为空")
        if self.issue_evidence is not None and not isinstance(self.issue_evidence, str):
            raise ValueError("issue_evidence 必须是文本或空值")
        if self.mandatory is not None and not isinstance(self.mandatory, bool):
            raise ValueError("mandatory 必须是布尔值或空值")

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> Requirement:
        return cls(
            id=row["id"], claim=row["claim"],
            requirement_type=row.get("requirement_type") or row.get("type"),
            issue_evidence=row.get("issue_evidence"), mandatory=row.get("mandatory"),
            type_original=row.get("type_original", row.get("type")),
        )


@dataclass(frozen=True, slots=True)
class Task:
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str
    requirements: tuple[Requirement, ...] = ()

    def __post_init__(self) -> None:
        for name in ("instance_id", "repo", "base_commit", "problem_statement"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"任务字段 {name} 不能为空")
        object.__setattr__(self, "requirements", tuple(self.requirements))
        if any(not isinstance(item, Requirement) for item in self.requirements):
            raise ValueError("Task.requirements 必须由 Requirement 构成")

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> Task:
        # 只投影正式输入字段，宽表中的评价标签无法进入在线对象。
        return cls(
            instance_id=row["instance_id"], repo=row["repo"],
            base_commit=row["base_commit"], problem_statement=row["problem_statement"],
            requirements=tuple(
                item if isinstance(item, Requirement) else Requirement.from_mapping(item)
                for item in (row.get("requirements") or ())
            ),
        )


@dataclass(frozen=True, slots=True)
class SearchCue:
    kind: CueKind
    value: str
    source: str
    source_candidate_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", CueKind(self.kind))
        if not isinstance(self.value, str) or not self.value.strip():
            raise ValueError("检索线索必须是非空文本")


@dataclass(frozen=True, slots=True)
class Provenance:
    operator: str
    source_cue: SearchCue | None = None
    source_candidate_id: str | None = None
    operator_rank: int | None = None
    retrieval_score: float | None = None
    strategy: str | None = None
    round: int = 0
    branch_id: str | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    requirement_id: str
    snapshot_id: str
    file_version_id: str
    kind: CandidateKind
    path: str
    role: FileRole
    symbol: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    entity_kind: EntityKind | None = None
    branch_id: str | None = None
    provenance: tuple[Provenance, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", repository_path(self.path))
        object.__setattr__(self, "kind", CandidateKind(self.kind))
        object.__setattr__(self, "role", FileRole(self.role))
        if self.entity_kind is not None:
            object.__setattr__(self, "entity_kind", EntityKind(self.entity_kind))
        object.__setattr__(self, "provenance", tuple(self.provenance))
        if (self.start_line is None) != (self.end_line is None):
            raise ValueError("位置的起止行必须同时存在")
        if self.start_line is not None and not (1 <= self.start_line <= self.end_line):
            raise ValueError("位置行区间不合法")
        if self.kind != CandidateKind.FILE and self.start_line is None:
            raise ValueError("实体和区间候选必须有真实行号")
        if self.kind == CandidateKind.ENTITY and (not self.symbol or self.entity_kind is None):
            raise ValueError("实体候选必须包含符号和实体种类")

    @property
    def location_id(self) -> str:
        return identity(self.snapshot_id, self.file_version_id, self.kind, self.path,
                        self.symbol, self.start_line, self.end_line)

    @property
    def candidate_id(self) -> str:
        return identity(self.requirement_id, self.branch_id, self.location_id)

    @property
    def callable(self) -> bool:
        return self.kind == CandidateKind.ENTITY and self.entity_kind in (
            EntityKind.FUNCTION, EntityKind.METHOD,
        )


@dataclass(frozen=True, slots=True)
class CodeView:
    snapshot_id: str
    file_version_id: str
    path: str
    start_line: int
    end_line: int
    text: str
    completeness: str
    purpose: str

    @property
    def digest(self) -> str:
        return identity(self.snapshot_id, self.file_version_id, self.start_line,
                        self.end_line, self.text, self.completeness)


@dataclass(frozen=True, slots=True)
class Evidence:
    evidence_id: str
    requirement_id: str
    candidate_id: str
    kind: str
    content: str
    source: str
    round: int
    start_line: int
    end_line: int
    target: str | None = None
    branch_id: str | None = None
    support_score: float | None = None
    contradiction_score: float | None = None


@dataclass(frozen=True, slots=True)
class SearchAction:
    operator: str
    query: str = ""
    source_candidate_id: str | None = None
    cue: SearchCue | None = None
    purpose: str = ""
    strategy: str = "bootstrap"
    limit: int = 30

    @property
    def action_id(self) -> str:
        return identity(self.operator, self.query, self.source_candidate_id, self.limit)


@dataclass(frozen=True, slots=True)
class ControlDecision:
    action: ControlAction
    reason: str
    actions: tuple[SearchAction, ...] = ()
    strategy: str | None = None


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    candidate: Candidate
    score: float
    repair_score: float
    requirement_support: float


@dataclass(frozen=True, slots=True)
class OutputLocation:
    kind: CandidateKind
    path: str
    score: float
    symbol: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    entity_kind: EntityKind | None = None
    requirement_support: tuple[tuple[str, float], ...] = ()
    branch_support: tuple[str, ...] = ()
    provenance: tuple[Provenance, ...] = ()
    independent_evidence_count: int = 0


@dataclass(frozen=True, slots=True)
class LocalizationResult:
    instance_id: str
    repo: str
    base_commit: str
    files: tuple[OutputLocation, ...]
    entities: tuple[OutputLocation, ...]
    spans: tuple[OutputLocation, ...]
    requirement_status: Mapping[str, str]
    stop_reasons: Mapping[str, str]
    usage: Mapping[str, Any]
    rounds: int
    trace_reference: str | None = None
    status: str = "completed"
    rankings: Mapping[str, tuple[OutputLocation, ...]] | None = None
    ranking_scope: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
