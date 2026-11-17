"""按快照绑定全部查询；调用方无法直接操作数据库连接。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path, PurePosixPath
import sqlite3
from typing import Any
from contracts import Candidate, CandidateKind, EntityKind, FileRole, identity, repository_path
from infra.cache import MemoryCache
from infra.usage import UsageLedger

logger = logging.getLogger(__name__)
SOURCE_SUFFIXES = frozenset((".py", ".pyi", ".pyx", ".pxd", ".c", ".cc", ".cpp", ".h",
                            ".hpp", ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs",
                            ".rb", ".cs", ".scala", ".kt", ".sh", ".php", ".swift"))


class ResourceLimitReached(RuntimeError):
    pass


def file_role(path: str, attributes: dict[str, Any]) -> FileRole:
    pure = PurePosixPath(path)
    parts = {part.lower() for part in pure.parts}
    name, suffix = pure.name.lower(), pure.suffix.lower()
    if attributes.get("is_test") or parts & {"test", "tests", "testing"} or name.startswith("test_") or name == "conftest.py":
        return FileRole.TEST
    if parts & {"docs", "doc"} or suffix in (".md", ".rst", ".txt"):
        return FileRole.DOC
    if "schema" in parts or suffix == ".sql":
        return FileRole.SCHEMA
    if suffix in (".json", ".yaml", ".yml", ".toml", ".ini", ".cfg") or name.startswith(".editorconfig"):
        return FileRole.CONFIG
    return FileRole.SOURCE if suffix in SOURCE_SUFFIXES else FileRole.OTHER


@dataclass(frozen=True)
class FileMetadata:
    path: str
    file_version_id: str
    language: str
    line_count: int
    status: str
    role: FileRole
    is_generated: bool = False
    is_vendor: bool = False
    is_binary: bool = False

    @property
    def searchable(self) -> bool:
        return not (self.is_generated or self.is_vendor or self.is_binary)


@dataclass(frozen=True)
class RepositoryUnit:
    evidence_id: str
    path: str
    file_version_id: str
    kind: str
    symbol: str | None
    qualified_name: str | None
    start_line: int
    end_line: int
    parent_id: str | None

    @property
    def entity_kind(self) -> EntityKind | None:
        return EntityKind(self.kind) if self.kind in ("function", "method", "class") else None


class RepositoryRuntime:
    def __init__(self, database: str | Path, cache: MemoryCache | None = None):
        self.database = Path(database).resolve()
        if not self.database.is_file():
            raise FileNotFoundError(f"快照库不存在：{self.database}")
        self.cache = cache if cache is not None else MemoryCache()
        stat = self.database.stat()
        self.database_id = identity(str(self.database), stat.st_size, stat.st_mtime_ns)
        self._connection = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        self._connection.execute("PRAGMA query_only=ON")
        self._connection.execute("PRAGMA temp_store=MEMORY")

    def bind(self, repo: str, base_commit: str, usage: UsageLedger | None = None) -> SnapshotRuntime:
        self._connection.set_progress_handler(None, 0)
        rows = self._connection.execute(
            "SELECT snapshot_id,status FROM snapshots WHERE repo=? AND base_commit=?",
            (repo, base_commit),
        ).fetchall()
        if len(rows) != 1:
            raise LookupError(f"快照必须唯一存在：{repo}@{base_commit}")
        if rows[0][1] != "inventory_complete":
            raise RuntimeError("当前快照的文件清单尚未完成")
        return SnapshotRuntime(self, rows[0][0], repo, base_commit, usage or UsageLedger())

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> RepositoryRuntime:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


class SnapshotRuntime:
    def __init__(self, owner: RepositoryRuntime, snapshot_id: str, repo: str,
                 base_commit: str, usage: UsageLedger):
        self._owner = owner
        self.snapshot_id, self.repo, self.base_commit = snapshot_id, repo, base_commit
        self.usage, self.cache = usage, owner.cache
        self.cache_id = identity(owner.database_id, snapshot_id)
        self.deadline: float | None = None
        self._file_map: dict[str, FileMetadata] | None = None
        from repository.index import RepositoryIndex
        from repository.syntax import SyntaxReader
        from repository.relations import RepositoryRelations
        from repository.facts import FactIndex
        self.index = RepositoryIndex(self)
        self.fact_index = FactIndex(self)
        self.syntax = SyntaxReader(self)
        self.relations = RepositoryRelations(self)

    def configure_deadline(self, seconds: float) -> None:
        self.deadline = seconds
        self._owner._connection.set_progress_handler(
            lambda: int(self.usage.elapsed >= seconds), 10000)

    def clear_deadline(self) -> None:
        self._owner._connection.set_progress_handler(None, 0)
        self.deadline = None

    def query(self, sql: str, parameters: tuple | list):
        cursor = None
        try:
            cursor = self._owner._connection.execute(sql, parameters)
            yield from cursor
        except sqlite3.OperationalError as error:
            if self.deadline is not None and self.usage.elapsed >= self.deadline:
                raise ResourceLimitReached("仓库查询达到任务时间上限") from error
            raise
        finally:
            if cursor is not None:
                cursor.close()

    @property
    def files(self) -> dict[str, FileMetadata]:
        if self._file_map is None:
            cached = self.cache.get("files", self.cache_id)
            if cached is None:
                rows = self.query("""
                    SELECT m.path,m.file_version_id,v.status,
                           json_extract(v.payload_json,'$.language'),
                           json_extract(v.payload_json,'$.line_count'),
                           json_extract(v.payload_json,'$.attributes')
                    FROM snapshot_file_memberships m
                    JOIN file_versions v ON v.file_version_id=m.file_version_id
                    WHERE m.snapshot_id=? ORDER BY m.path
                """, (self.snapshot_id,))
                cached = {}
                for path, version, status, language, lines, raw_attributes in rows:
                    attributes = json.loads(raw_attributes or "{}")
                    cached[path] = FileMetadata(path, version, language or "text", lines or 0,
                                               status, file_role(path, attributes),
                                               bool(attributes.get("is_generated")),
                                               bool(attributes.get("is_vendor")),
                                               bool(attributes.get("is_binary")))
                self.cache.put("files", self.cache_id, cached)
                self.usage.counts["indexed_file_records"] += len(cached)
            self._file_map = cached
        return self._file_map

    def metadata(self, path: str) -> FileMetadata:
        normalized = repository_path(path)
        if normalized not in self.files:
            raise FileNotFoundError(f"文件不在当前快照中：{normalized}")
        return self.files[normalized]

    def payload(self, path: str) -> dict[str, Any]:
        metadata = self.metadata(path)
        key = identity(self._owner.database_id, metadata.file_version_id)
        payload = self.cache.get("file_payload", key)
        if payload is None:
            row = next(self.query(
                "SELECT payload_json FROM file_versions WHERE file_version_id=?",
                (metadata.file_version_id,),
            ), None)
            if row is None:
                raise RuntimeError(f"快照中的文件版本缺失：{path}")
            payload = json.loads(row[0])
            self.cache.put("file_payload", key, payload)
            self.usage.counts["physical_file_reads"] += 1
        else:
            self.usage.counts["file_cache_hits"] += 1
        return payload

    def content(self, path: str) -> str:
        value = self.payload(path).get("content")
        if not isinstance(value, str):
            raise ValueError(f"文件没有可读源码：{path}")
        return value

    def lines(self, path: str) -> list[str]:
        return self.content(path).splitlines()

    def units(self, path: str | None = None) -> tuple[RepositoryUnit, ...]:
        key = identity(self.cache_id, path)
        result = self.cache.get("units", key)
        if result is not None:
            return result
        sql = """SELECT e.evidence_id,m.path,m.file_version_id,e.unit_type,e.payload_json
                 FROM snapshot_file_memberships m JOIN evidence_units e
                 ON e.file_version_id=m.file_version_id WHERE m.snapshot_id=?"""
        params: list[Any] = [self.snapshot_id]
        if path is not None:
            sql += " AND m.path=?"
            params.append(repository_path(path))
        sql += " AND e.unit_type IN ('function','method','class')"
        units = []
        for eid, filename, version, kind, raw in self.query(sql, params):
            data = json.loads(raw)
            start, end = data.get("start_line"), data.get("end_line")
            if isinstance(start, int) and isinstance(end, int) and 1 <= start <= end <= self.files[filename].line_count:
                units.append(RepositoryUnit(eid, filename, version, kind, data.get("symbol"),
                                            data.get("qualified_name"), start, end,
                                            data.get("parent_evidence_id")))
        result = tuple(sorted(units, key=lambda unit: (unit.path, unit.start_line, unit.end_line)))
        self.cache.put("units", key, result)
        self.usage.counts["indexed_symbol_records"] += len(result)
        return result

    def file_candidate(self, path: str, requirement_id: str) -> Candidate:
        metadata = self.metadata(path)
        return Candidate(requirement_id, self.snapshot_id, metadata.file_version_id,
                         CandidateKind.FILE, metadata.path, metadata.role)

    def unit_candidate(self, unit: RepositoryUnit, requirement_id: str) -> Candidate:
        metadata = self.metadata(unit.path)
        return Candidate(requirement_id, self.snapshot_id, metadata.file_version_id,
                         CandidateKind.ENTITY, unit.path, metadata.role,
                         unit.qualified_name or unit.symbol, unit.start_line, unit.end_line,
                         unit.entity_kind)

    def validate(self, candidate: Candidate) -> bool:
        if candidate.snapshot_id != self.snapshot_id or candidate.path not in self.files:
            return False
        metadata = self.files[candidate.path]
        if not metadata.searchable or candidate.file_version_id != metadata.file_version_id:
            return False
        if candidate.kind == CandidateKind.FILE:
            return True
        return candidate.start_line is not None and 1 <= candidate.start_line <= candidate.end_line <= len(self.lines(candidate.path))
