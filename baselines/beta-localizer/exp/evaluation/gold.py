"""只在离线阶段解析 patch，使用旧侧连续修改块而非整段 hunk。"""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace
import logging
import re
from contracts import FileRole
from repository.runtime import SnapshotRuntime

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
logger = logging.getLogger(__name__)


class GoldError(ValueError):
    pass


@dataclass(frozen=True)
class EditBlock:
    path: str
    start_line: int | None
    end_line: int | None
    anchor_before: int
    added_lines: tuple[str, ...]

    @property
    def kind(self) -> str:
        return "insertion" if self.start_line is None else "edit"


@dataclass(frozen=True)
class PatchHunk:
    old_start: int
    old_count: int
    blocks: tuple[EditBlock, ...]
    old_lines: tuple[str, ...]


@dataclass(frozen=True)
class PatchFile:
    old_path: str | None
    new_path: str | None
    hunks: tuple[PatchHunk, ...]


@dataclass(frozen=True)
class GoldEntity:
    path: str
    symbol: str
    start_line: int
    end_line: int
    kind: str

    @property
    def key(self) -> tuple[str, str, int]:
        return self.path, self.symbol, self.start_line


@dataclass(frozen=True)
class GoldSpan:
    path: str
    start_line: int
    end_line: int
    kind: str
    anchor_before: int | None = None


@dataclass(frozen=True)
class GoldLocations:
    files: tuple[str, ...]
    entities: tuple[GoldEntity, ...]
    spans: tuple[GoldSpan, ...]
    entity_status: str
    status: str = "ok"
    mapping_errors: tuple[str, ...] = ()


def patch_path(raw: str) -> str | None:
    value = raw.split("\t", 1)[0].strip()
    if value == "/dev/null":
        return None
    if value.startswith('"'):
        decoded = ast.literal_eval(value)
        if "\\" in value:
            try:
                decoded = decoded.encode("latin1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        value = decoded
    if value.startswith(("a/", "b/")):
        value = value[2:]
    return value


def parse_patch(patch: str) -> tuple[PatchFile, ...]:
    files = []
    old_path = new_path = None
    hunks: list[PatchHunk] = []
    blocks: list[EditBlock] = []
    old_lines: list[str] = []
    active = False
    old_cursor = old_start = 0
    old_expected = new_expected = old_seen = new_seen = 0
    removed: list[int] = []
    added: list[str] = []
    anchor = 0
    file_open = False

    def flush_block() -> None:
        nonlocal removed, added
        if removed or added:
            blocks.append(EditBlock(old_path or new_path or "", min(removed) if removed else None,
                                    max(removed) if removed else None, anchor, tuple(added)))
        removed, added = [], []

    def flush_hunk() -> None:
        nonlocal active, blocks, old_lines
        flush_block()
        if active and (old_seen != old_expected or new_seen != new_expected):
            raise GoldError("diff hunk 的旧侧或新侧行数与头部不一致")
        if active:
            hunks.append(PatchHunk(old_start, old_expected, tuple(blocks), tuple(old_lines)))
        blocks, old_lines = [], []
        active = False

    def flush_file() -> None:
        nonlocal hunks
        flush_hunk()
        if file_open:
            files.append(PatchFile(old_path, new_path, tuple(hunks)))
        hunks = []

    for line in patch.splitlines():
        if active and old_seen == old_expected and new_seen == new_expected:
            flush_hunk()
        if line.startswith("diff --git "):
            flush_file()
            raw = line[len("diff --git "):]
            quoted = re.findall(r'"(?:\\.|[^"\\])*"|[^\s]+', raw)
            if len(quoted) == 2:
                left, right = quoted
            else:
                left, separator, tail = raw.rpartition(" b/")
                if not separator:
                    raise GoldError("diff 文件头格式不合法")
                right = "b/" + tail
            old_path, new_path = patch_path(left), patch_path(right)
            file_open = True
            continue
        match = HUNK.match(line)
        if match:
            flush_hunk()
            if not file_open:
                raise GoldError("diff hunk 缺少文件头")
            old_start = int(match[1])
            old_expected = int(match[2]) if match[2] is not None else 1
            new_expected = int(match[4]) if match[4] is not None else 1
            # 零旧侧行的 hunk 表示在 old_start 之后插入，而不是之前。
            old_cursor = old_start if old_expected else old_start + 1
            old_seen = new_seen = 0
            active = True
            continue
        if active:
            if line.startswith("\\ No newline"):
                continue
            if not line or line[0] not in (" ", "+", "-"):
                raise GoldError("diff hunk 中包含不合法的行")
            if line[0] == " ":
                flush_block()
                old_lines.append(line[1:])
                old_cursor += 1
                old_seen += 1
                new_seen += 1
            else:
                if not removed and not added:
                    anchor = max(0, old_cursor - 1)
                if line[0] == "-":
                    removed.append(old_cursor)
                    old_lines.append(line[1:])
                    old_cursor += 1
                    old_seen += 1
                else:
                    added.append(line[1:])
                    new_seen += 1
            continue
        if line.startswith("--- "):
            if file_open and hunks:
                flush_file()
                file_open = False
            old_path = patch_path(line[4:])
            if not file_open:
                new_path = None
            file_open = True
        elif line.startswith("+++ "):
            new_path = patch_path(line[4:])
    flush_file()
    if patch.strip() and not files:
        raise GoldError("非空 patch 没有可识别的文件修改")
    return tuple(files)


def aligned_blocks(hunk: PatchHunk, path: str, lines: list[str]) -> tuple[EditBlock, ...]:
    if not hunk.old_count:
        if not 0 <= hunk.old_start <= len(lines):
            raise GoldError(f"插入锚点超出修复前源码：{path}")
        return hunk.blocks
    expected = list(hunk.old_lines)
    start = hunk.old_start - 1
    if start < 0:
        raise GoldError(f"旧侧 hunk 起始行不合法：{path}")
    if lines[start:start + len(expected)] == expected:
        return hunk.blocks
    # PR diff 的头部行号可能相对 base_commit 偏移，只接受完整旧侧的唯一精确匹配。
    matches = [index for index in range(len(lines) - len(expected) + 1)
               if lines[index:index + len(expected)] == expected]
    if len(matches) != 1:
        raise GoldError(f"旧侧文本在修复前源码中无唯一精确匹配：{path}:{hunk.old_start}")
    offset = matches[0] - start
    logger.info("离线旧侧 hunk 已定位到修复前源码：%s，%s → %s",
                path, hunk.old_start, matches[0] + 1)
    return tuple(replace(block, start_line=block.start_line + offset if block.start_line is not None else None,
                         end_line=block.end_line + offset if block.end_line is not None else None,
                         anchor_before=block.anchor_before + offset) for block in hunk.blocks)


def build_gold(patch: str, runtime: SnapshotRuntime,
               target_roles: tuple[FileRole, ...] = (FileRole.SOURCE,)) -> GoldLocations:
    if not patch.strip():
        return GoldLocations((), (), (), "not_applicable", "no_gold_patch")
    files, spans, entities, errors = set(), [], {}, []
    for changed in parse_patch(patch):
        path = changed.old_path
        if path is None or path not in runtime.files:
            continue
        metadata = runtime.metadata(path)
        if metadata.role not in target_roles:
            continue
        files.add(path)
        lines = runtime.lines(path)
        blocks = tuple(block for hunk in changed.hunks for block in aligned_blocks(hunk, path, lines))
        parsed = runtime.syntax.parse(path)
        if parsed.status != "success" and blocks:
            errors.append(f"{path}：实体映射解析状态 {parsed.status}")
        for block in blocks:
            if block.start_line is not None:
                if block.end_line > len(lines) or block.start_line < 1:
                    raise GoldError(f"旧侧修改区间超出修复前源码：{path}")
                spans.append(GoldSpan(path, block.start_line, block.end_line, "edit"))
                touched = [parsed.entity_at(line) for line in range(block.start_line, block.end_line + 1)]
            else:
                before = block.anchor_before
                if before > len(lines):
                    raise GoldError(f"插入锚点超出修复前源码：{path}")
                start = max(1, before) if lines else 0
                end = min(len(lines), before + 1) if lines else 0
                spans.append(GoldSpan(path, start, end, "insertion", before))
                nonempty = [line for line in block.added_lines if line.strip()]
                first = nonempty[0] if nonempty else ""
                indent = len(first) - len(first.lstrip())
                possible = [entity for entity in parsed.entities
                            if entity.cover_start <= before + 1 <= entity.unit.end_line + 1
                            and indent > entity.column]
                possible.sort(key=lambda item: item.unit.end_line - item.unit.start_line)
                touched = [possible[0].unit] if possible else []
            for unit in touched:
                if unit is not None:
                    entity = GoldEntity(path, unit.qualified_name or unit.symbol,
                                        unit.start_line, unit.end_line, unit.kind)
                    entities[entity.key] = entity
    entity_status = "mapping_error" if errors else ("ok" if entities else "not_applicable")
    return GoldLocations(tuple(sorted(files)), tuple(sorted(entities.values(), key=lambda item: item.key)),
                         tuple(spans), entity_status, "ok", tuple(errors))
