"""按需解析已知位置附近的关系，不默认构建全仓库调用图。"""

from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING
from contracts import Candidate, CandidateKind, EntityKind

if TYPE_CHECKING:
    from repository.runtime import SnapshotRuntime


class RepositoryRelations:
    def __init__(self, runtime: SnapshotRuntime):
        self.runtime = runtime

    def containing(self, source: Candidate, requirement_id: str, limit: int) -> list[Candidate]:
        units = self.runtime.units(source.path)
        if source.kind == CandidateKind.FILE:
            return [self.runtime.unit_candidate(unit, requirement_id) for unit in units[:limit]]
        if source.entity_kind == EntityKind.CLASS:
            children = [unit for unit in units if source.start_line <= unit.start_line
                        and unit.end_line <= source.end_line and unit.qualified_name != source.symbol]
            return [self.runtime.unit_candidate(unit, requirement_id) for unit in children[:limit]]
        parents = [unit for unit in units if unit.start_line <= source.start_line
                   and unit.end_line >= source.end_line
                   and (unit.start_line, unit.end_line, unit.qualified_name) !=
                   (source.start_line, source.end_line, source.symbol)]
        parents.sort(key=lambda item: (item.end_line - item.start_line, item.start_line))
        return [self.runtime.unit_candidate(unit, requirement_id) for unit in parents[:limit]]

    def module_paths(self, module: str, source_path: str) -> list[str]:
        relative = len(module) - len(module.lstrip("."))
        tail = module.lstrip(".").replace(".", "/")
        if relative:
            parent = PurePosixPath(source_path).parent
            for _ in range(relative - 1):
                parent = parent.parent
            base = (parent / tail).as_posix().removeprefix("./")
        else:
            base = tail
        endings = (base + ".py", base + ".pyi", base + "/__init__.py")
        return sorted(path for path in self.runtime.files
                      if any(path == ending or (not relative and path.endswith("/" + ending))
                             for ending in endings))

    def imports(self, source: Candidate, requirement_id: str, limit: int) -> list[Candidate]:
        declared = self.runtime.payload(source.path).get("imports", ())
        modules = {item["module"] for item in declared if isinstance(item, dict) and item.get("module")}
        parsed = self.runtime.syntax.parse(source.path)
        for fact in parsed.facts:
            if fact.kind == "import":
                modules.add(fact.target)
                if "." in fact.target.lstrip("."):
                    modules.add(fact.target.rsplit(".", 1)[0])
        paths = {path for module in modules for path in self.module_paths(module, source.path)}
        return [self.runtime.file_candidate(path, requirement_id) for path in sorted(paths)[:limit]]

    def definitions(self, query: str, source: Candidate, requirement_id: str,
                    limit: int) -> list[Candidate]:
        found = self._resolve(query, source, requirement_id, set())
        return list({item.location_id: item for item in found}.values())[:limit]

    def _resolve(self, query: str, source: Candidate, requirement_id: str,
                 visited: set[tuple[str, str, int | None]]) -> list[Candidate]:
        key = (query, source.path, source.start_line)
        if key in visited:
            return []
        visited = visited | {key}
        parsed = self.runtime.syntax.parse(source.path)
        scope = parsed.entity_at(source.start_line) if source.start_line is not None else None
        owners = []
        if scope is not None:
            current = scope.qualified_name if scope.kind != "class" else scope.qualified_name.rpartition(".")[0]
            classes = {item.unit.qualified_name for item in parsed.entities if item.unit.kind == "class"}
            while current:
                if scope.kind == "class" or current not in classes:
                    owners.append(current)
                current = current.rpartition(".")[0]
        owners.append(None)
        head, _, tail = query.partition(".")
        if head in ("self", "cls", "super"):
            if scope is None or scope.kind not in ("method", "class") or not tail.isidentifier():
                return []
            parent = scope.qualified_name if scope.kind == "class" else scope.qualified_name.rpartition(".")[0]
            owner = next((item.unit for item in parsed.entities
                          if item.unit.kind == "class" and item.unit.qualified_name == parent), None)
            if owner is None:
                return []
            if head == "super" and not any(fact.kind == "call" and fact.target == query
                and source.start_line <= fact.start_line <= (source.end_line or source.start_line)
                and re.search(r"\bsuper\s*\(\s*\)", fact.text) for fact in parsed.facts):
                return []
            return self._method(self.runtime.unit_candidate(owner, requirement_id), tail,
                                requirement_id, visited, after_owner=head == "super")
        # 回调参数或局部变量没有可证明的接收者类型，不能凭同名制造全局调用边。
        binding_owner = owners[0]
        if any(fact.owner == binding_owner
               and fact.kind in ("parameter", "assignment") and fact.target == head
               for fact in parsed.facts):
            return []
        for owner in owners:
            qualified = owner + "." + query if owner else query
            found = [self.runtime.unit_candidate(item.unit, requirement_id) for item in parsed.entities
                     if item.unit.qualified_name == qualified]
            if found:
                return found
            imports = [fact for fact in parsed.facts if fact.kind == "import"
                       and fact.owner == owner and fact.binding == head]
            if imports:
                binding = imports[-1]
                target = binding.target + ("." + tail if tail else "")
                if (query.startswith(binding.target + ".") or
                    (binding.text.lstrip().startswith("import ")
                     and binding.binding == binding.target.split(".")[0]
                     and not re.search(r"\bas\s+" + re.escape(head) + r"\b", binding.text))):
                    target = query
                return self._qualified(target, source, requirement_id, visited)
        if tail:
            classes = [item for item in self._resolve(head, source, requirement_id, visited)
                       if item.entity_kind == EntityKind.CLASS]
            if classes:
                return [item for cls in classes for item in
                        self._method(cls, tail, requirement_id, visited)]
            return self._qualified(query, source, requirement_id, visited)
        return []

    def _qualified(self, query: str, source: Candidate, requirement_id: str,
                   visited: set[tuple[str, str, int | None]]) -> list[Candidate]:
        for split in reversed([index for index, character in enumerate(query) if character == "."]):
            module, symbol = query[:split], query[split + 1:]
            if not module or not symbol:
                continue
            paths = self.module_paths(module, source.path)
            if paths:
                return [item for path in paths for item in
                        self._resolve(symbol, self.runtime.file_candidate(path, requirement_id),
                                      requirement_id, visited)]
        return []

    def _method(self, owner: Candidate, name: str, requirement_id: str,
                visited: set[tuple[str, str, int | None]], after_owner: bool = False) -> list[Candidate]:
        if not name.isidentifier():
            return []
        direct = [self.runtime.unit_candidate(item.unit, requirement_id)
                  for item in self.runtime.syntax.parse(owner.path).entities
                  if item.unit.qualified_name == owner.symbol + "." + name and item.unit.kind == "method"]
        if direct and not after_owner:
            return direct
        order = self._mro(owner, requirement_id, visited, set())
        if order is None:
            return []
        for cls in order[1:]:
            found = [self.runtime.unit_candidate(item.unit, requirement_id)
                     for item in self.runtime.syntax.parse(cls.path).entities
                     if item.unit.qualified_name == cls.symbol + "." + name and item.unit.kind == "method"]
            if found:
                return found
        return []

    def _mro(self, owner: Candidate, requirement_id: str,
             visited: set[tuple[str, str, int | None]], active: set[str]) -> list[Candidate] | None:
        if owner.location_id in active:
            return None
        parsed = self.runtime.syntax.parse(owner.path)
        bases = []
        for fact in parsed.facts:
            if fact.kind != "inheritance" or fact.owner != owner.symbol:
                continue
            found = [item for item in self._resolve(fact.target, owner, requirement_id, visited)
                     if item.entity_kind == EntityKind.CLASS]
            if not found and fact.target == "object":
                continue
            if len(found) != 1:
                return None
            bases.append(found[0])
        sequences = [self._mro(base, requirement_id, visited, active | {owner.location_id}) for base in bases]
        if any(sequence is None for sequence in sequences):
            return None
        sequences.append(list(bases))
        order = [owner]
        # 采用 C3 合并而非深度优先；菱形继承中后一个分支的覆盖不能被祖先抢先。
        while any(sequences):
            first = next((sequence[0] for sequence in sequences if sequence and all(
                sequence[0].location_id not in {item.location_id for item in other[1:]}
                for other in sequences)), None)
            if first is None:
                return None
            order.append(first)
            sequences = [sequence[1:] if sequence and sequence[0].location_id == first.location_id
                         else sequence for sequence in sequences]
        return order

    def callees(self, source: Candidate, requirement_id: str, limit: int) -> list[Candidate]:
        if not source.callable:
            return []
        parsed = self.runtime.syntax.parse(source.path)
        scope = parsed.entity_at(source.start_line)
        if scope is None:
            return []
        targets = dict.fromkeys(fact.target for fact in parsed.facts
                               if fact.kind == "call" and fact.target
                               and source.start_line <= fact.start_line <= source.end_line
                               and fact.owner == scope.qualified_name)
        result: dict[str, Candidate] = {}
        for target in targets:
            for item in self.definitions(target, source, requirement_id, limit):
                result.setdefault(item.location_id, item)
        return list(result.values())[:limit]

    def references(self, source: Candidate, requirement_id: str, limit: int,
                   callers_only: bool = False) -> list[Candidate]:
        if not source.symbol or (callers_only and not source.callable):
            return []
        short = source.symbol.rsplit(".", 1)[-1]
        files = self.runtime.index.fts(short, requirement_id, limit)
        result: dict[str, Candidate] = {}
        for file in files:
            parsed = self.runtime.syntax.parse(file.path)
            for fact in parsed.facts:
                if fact.kind not in (("call",) if callers_only else ("call", "reference", "assignment")):
                    continue
                if fact.target.rsplit(".", 1)[-1] != short:
                    continue
                unit = parsed.entity_at(fact.start_line)
                if unit is None or (callers_only and unit.kind not in ("function", "method")):
                    continue
                candidate = self.runtime.unit_candidate(unit, requirement_id)
                if candidate.location_id != source.location_id:
                    result.setdefault(candidate.location_id, candidate)
        return list(result.values())[:limit]

    def inheritance(self, source: Candidate, requirement_id: str, limit: int) -> list[Candidate]:
        if source.entity_kind != EntityKind.CLASS:
            return []
        parsed = self.runtime.syntax.parse(source.path)
        result = []
        for fact in parsed.facts:
            if fact.kind == "inheritance" and fact.owner == source.symbol:
                result.extend(self.definitions(fact.target, source, requirement_id, limit))
        return [item for item in result if item.entity_kind == EntityKind.CLASS][:limit]

    def siblings(self, source: Candidate, requirement_id: str, limit: int) -> list[Candidate]:
        parent = (source.symbol or "").rsplit(".", 1)[0] if "." in (source.symbol or "") else ""
        units = [unit for unit in self.runtime.units(source.path)
                 if (unit.qualified_name or unit.symbol) != source.symbol
                 and ((unit.qualified_name or "").rsplit(".", 1)[0]
                      if "." in (unit.qualified_name or "") else "") == parent]
        units.sort(key=lambda unit: (abs(unit.start_line - (source.start_line or 1)), unit.start_line))
        return [self.runtime.unit_candidate(unit, requirement_id) for unit in units[:limit]]
