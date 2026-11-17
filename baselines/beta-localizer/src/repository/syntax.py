"""一次解析生成与需求无关的实体和程序事实。"""

from __future__ import annotations

import ast
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING
from contracts import identity
from repository.runtime import RepositoryUnit

if TYPE_CHECKING:
    from repository.runtime import SnapshotRuntime

logger = logging.getLogger(__name__)
PARSER_VERSION = "python-ast-v1"


def dotted(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = dotted(node.value)
        return f"{head}.{node.attr}" if head else node.attr
    if isinstance(node, ast.Call):
        return dotted(node.func)
    if isinstance(node, ast.Subscript):
        return dotted(node.value)
    return ""


@dataclass(frozen=True)
class ProgramFact:
    kind: str
    start_line: int
    end_line: int
    text: str
    target: str = ""
    owner: str | None = None
    binding: str | None = None


@dataclass(frozen=True)
class ParsedEntity:
    unit: RepositoryUnit
    column: int
    cover_start: int


@dataclass(frozen=True)
class ParsedFile:
    entities: tuple[ParsedEntity, ...]
    facts: tuple[ProgramFact, ...]
    status: str

    def entity_at(self, line: int) -> RepositoryUnit | None:
        matches = [item.unit for item in self.entities
                   if item.cover_start <= line <= item.unit.end_line]
        if not matches:
            return None
        return min(matches, key=lambda item: (item.end_line - item.start_line,
                                             item.kind == "class", -item.start_line))


class FactVisitor(ast.NodeVisitor):
    def __init__(self, path: str, version: str, content: str):
        self.path, self.version, self.content = path, version, content
        self.lines = content.splitlines()
        self.stack: list[tuple[str, str]] = []
        self.entities: list[ParsedEntity] = []
        self.facts: list[ProgramFact] = []

    @property
    def owner(self) -> str | None:
        return ".".join(item[0] for item in self.stack) or None

    def fact(self, kind: str, node: ast.AST, target: str = "",
             binding: str | None = None, end: int | None = None) -> None:
        start = getattr(node, "lineno", 1)
        last = end or getattr(node, "end_lineno", start) or start
        text = "\n".join(self.lines[start - 1:last])
        self.facts.append(ProgramFact(kind, start, last, text, target, self.owner, binding))

    def _entity(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        kind = "class" if isinstance(node, ast.ClassDef) else (
            "method" if self.stack and self.stack[-1][1] == "class" else "function")
        name = ".".join([item[0] for item in self.stack] + [node.name])
        end = node.end_lineno or node.lineno
        unit = RepositoryUnit(identity(self.version, name, node.lineno), self.path, self.version,
                              kind, node.name, name, node.lineno, end, None)
        cover = min([node.lineno] + [item.lineno for item in node.decorator_list])
        self.entities.append(ParsedEntity(unit, node.col_offset, cover))
        self.stack.append((node.name, kind))
        header_end = max(node.lineno, node.body[0].lineno - 1) if node.body else node.lineno
        self.fact("definition", node, name, end=header_end)
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                self.fact("inheritance", base, dotted(base))
        else:
            for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                self.fact("parameter", argument, argument.arg)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = _entity
    visit_AsyncFunctionDef = _entity
    visit_ClassDef = _entity

    def visit_Call(self, node: ast.Call) -> None:
        self.fact("call", node, dotted(node.func))
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self.fact("assignment", node, dotted(target))
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.fact("assignment", node, dotted(node.target))
        self.generic_visit(node)

    visit_AugAssign = visit_AnnAssign

    def visit_If(self, node: ast.If) -> None:
        self.fact("guard", node.test, dotted(node.test))
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.fact("guard", node.test, dotted(node.test))
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.fact("guard", node, dotted(node.test))
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self.fact("exception", node, dotted(node.exc))
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.fact("import", node, alias.name, alias.asname or alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        for alias in node.names:
            self.fact("import", node, module + "." + alias.name if node.module else module + alias.name,
                      alias.asname or alias.name)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.fact("reference", node, node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Load):
            self.fact("reference", node, dotted(node))
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        self.fact("return", node, dotted(node.value))
        self.generic_visit(node)


class SyntaxReader:
    def __init__(self, runtime: SnapshotRuntime):
        self.runtime = runtime

    def parse(self, path: str) -> ParsedFile:
        metadata = self.runtime.metadata(path)
        key = identity(self.runtime._owner.database_id, metadata.file_version_id, path, PARSER_VERSION)
        cached = self.runtime.cache.get("syntax", key)
        if cached is not None:
            self.runtime.usage.counts["syntax_cache_hits"] += 1
            return cached
        with self.runtime.usage.measure("parsing"):
            parsed = self._parse(path, metadata)
        self.runtime.cache.put("syntax", key, parsed)
        return parsed

    def _parse(self, path: str, metadata) -> ParsedFile:
        if metadata.language != "python" and not path.endswith((".py", ".pyi")):
            parsed = ParsedFile((), (), "unsupported")
        else:
            content = self.runtime.content(path)
            self.runtime.usage.index_code(metadata.file_version_id, PARSER_VERSION, content)
            try:
                tree = ast.parse(content, filename=path)
                visitor = FactVisitor(path, metadata.file_version_id, content)
                visitor.visit(tree)
                facts = tuple(dict.fromkeys(visitor.facts))
                parsed = ParsedFile(tuple(visitor.entities), facts, "success")
            except (SyntaxError, ValueError, RecursionError) as error:
                logger.debug("源码无法使用 Python AST 解析：%s，%s", path, error)
                parsed = ParsedFile((), (), "syntax_error")
        return parsed
