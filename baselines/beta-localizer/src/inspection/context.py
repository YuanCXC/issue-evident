"""源码访问与暴露记账集中在这里，排序器不自行读码。"""

import ast
from contracts import Candidate, CandidateKind, CodeView
from infra.usage import lexical_words
from options import RuntimeOptions
from repository.runtime import RepositoryUnit, SnapshotRuntime

SKELETON_FIELD_LIMIT = 6
SKELETON_FIELD_LINES = 3


def clip_views(candidate: Candidate, views: tuple[CodeView, ...]) -> tuple[CodeView, ...]:
    result = []
    for view in views:
        start = max(view.start_line, candidate.start_line or view.start_line)
        end = min(view.end_line, candidate.end_line or view.end_line)
        if start <= end:
            lines = view.text.splitlines()
            text = "\n".join(lines[start - view.start_line:end - view.start_line + 1])
            complete = candidate.start_line == start and candidate.end_line == end
            result.append(CodeView(view.snapshot_id, view.file_version_id, view.path,
                                   start, end, text, "complete" if complete else "partial", view.purpose))
    return tuple(result)


class ContextReader:
    def __init__(self, runtime: SnapshotRuntime, options: RuntimeOptions):
        self.runtime, self.options = runtime, options

    def skeleton(self, path: str, token_limit: int, *, preferred: tuple[int, ...] = ()) -> tuple[tuple[RepositoryUnit, tuple[CodeView, ...]], ...]:
        """只暴露完整声明行；骨架用途不授权程序事实或正文检查。"""
        remaining = min(token_limit, self.options.max_inspected_tokens - self.runtime.usage.inspected_tokens)
        if remaining <= 0:
            return ()
        parsed = self.runtime.syntax.parse(path)
        if parsed.status != "success":
            return ()
        content = self.runtime.content(path)
        self.runtime.usage.index_code(self.runtime.metadata(path).file_version_id,
                                      "skeleton-headers-v1", content)
        nodes = {node.lineno: node for node in ast.walk(ast.parse(content, filename=path))
                 if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
        lines, result = content.splitlines(), []
        priorities = {key: index for index, key in enumerate(preferred)}
        entities = sorted(parsed.entities, key=lambda item: priorities.get(item.unit.start_line, len(priorities))) if preferred else parsed.entities
        for entity in entities:
            if self.runtime.usage.elapsed >= self.options.max_seconds:
                break
            unit = entity.unit
            node = nodes.get(unit.start_line)
            if node is None:
                continue
            start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
            end = max(node.lineno, node.body[0].lineno - 1)
            ranges = [(start, end)]
            if isinstance(node, ast.ClassDef):
                # 有限保留类字段，让模型能识别类级行为；长初始化表达式仍留给正文读取。
                fields = [item for item in node.body if isinstance(item, (ast.Assign, ast.AnnAssign))
                          and item.end_lineno - item.lineno < SKELETON_FIELD_LINES][:SKELETON_FIELD_LIMIT]
                ranges.extend((item.lineno, item.end_lineno) for item in fields)
            views = []
            for first, last in ranges:
                amount = sum(self.runtime.usage.novel_tokens(
                    self.runtime.snapshot_id, unit.file_version_id, path, number, lines[number - 1])
                    for number in range(first, last + 1))
                if amount > remaining:
                    if not views:
                        break
                    continue
                view = CodeView(self.runtime.snapshot_id, unit.file_version_id, path, first, last,
                                "\n".join(lines[first - 1:last]), "partial", "skeleton")
                self.runtime.usage.expose(view, "skeleton")
                remaining -= amount
                views.append(view)
            if views:
                result.append((unit, tuple(views)))
        return tuple(result)

    def _fact_ranges(self, candidate: Candidate, width: int) -> list[tuple[int, int]] | None:
        if (candidate.kind != CandidateKind.SPAN or not candidate.symbol or
                not any(item.operator == "FactSpanSearch" for item in candidate.provenance)):
            return None
        first, last = candidate.start_line, candidate.end_line
        owners = [unit for unit in self.runtime.units(candidate.path)
                  if (unit.qualified_name or unit.symbol) == candidate.symbol
                  and unit.start_line <= first <= last <= unit.end_line]
        if not owners:
            return None
        owner = min(owners, key=lambda unit: unit.end_line - unit.start_line)
        header_end = min(owner.start_line + 2, owner.end_line)
        signature_width = header_end - owner.start_line + 1 if header_end < first and width >= 4 else 0
        body_width = width - signature_width
        fact_end = min(last, first + body_width - 1)
        remaining = body_width - (fact_end - first + 1)
        start = max(owner.start_line, min(first - remaining // 3, owner.end_line - body_width + 1))
        end = min(owner.end_line, start + body_width - 1)
        # 先暴露实际命中事实，再补周边和签名，预算不足不能仅靠签名准入该位置。
        ranges = [(first, fact_end)]
        if start < first:
            ranges.append((start, first - 1))
        if fact_end < end:
            ranges.append((fact_end + 1, end))
        if signature_width and header_end < start:
            ranges.append((owner.start_line, header_end))
        return ranges

    def _read(self, candidate: Candidate, query: str, width: int,
              purpose: str) -> tuple[CodeView, ...]:
        lines = self.runtime.lines(candidate.path)
        if not lines:
            return ()
        first, last = candidate.start_line or 1, candidate.end_line or len(lines)
        if last > len(lines):
            raise ValueError("候选行号超出真实源码边界")
        terms = lexical_words(query)
        fact_ranges = self._fact_ranges(candidate, width)
        self.runtime.usage.index_code(candidate.file_version_id, "context-select-v1",
                                      "\n".join(lines))
        if fact_ranges is not None:
            ranges = fact_ranges
        elif last - first + 1 <= width:
            ranges = [(first, last)]
        else:
            scored = [(len(lexical_words(lines[number - 1]) & terms), -number, number)
                      for number in range(first, last + 1)]
            center = max(scored)[2] if scored else first
            start = max(first, min(center - width // 3, last - width + 1))
            ranges = [(start, min(last, start + width - 1))]
            if candidate.kind == CandidateKind.ENTITY and start > first and width >= 4:
                signature_width = min(3, width - 1)
                signature_end = min(first + signature_width - 1, last)
                ranges = [(first, signature_end), (start, min(last, start + width - signature_width - 1))]
        result = []
        for index, (start, end) in enumerate(ranges):
            # 事实本体没有成功暴露时，不用单独签名冒充该事实的检查。
            if fact_ranges is not None and index > 0 and not result:
                continue
            accepted = []
            available = self.options.max_inspected_tokens - self.runtime.usage.inspected_tokens
            for number in range(start, end + 1):
                text = lines[number - 1]
                cost = self.runtime.usage.novel_tokens(candidate.snapshot_id,
                                                     candidate.file_version_id, candidate.path, number, text)
                if cost > available:
                    break
                available -= cost
                accepted.append(text)
            if not accepted:
                continue
            actual_end = start + len(accepted) - 1
            view = CodeView(candidate.snapshot_id, candidate.file_version_id, candidate.path,
                            start, actual_end, "\n".join(accepted),
                            "complete" if start == first and actual_end == last else "partial", purpose)
            self.runtime.usage.expose(view, purpose)
            result.append(view)
        return tuple(result)

    def preview(self, candidate: Candidate, query: str) -> tuple[CodeView, ...]:
        return self._read(candidate, query, self.options.preview_lines, "ranking_preview")

    def read(self, candidate: Candidate, query: str) -> tuple[CodeView, ...]:
        return self._read(candidate, query, self.options.inspect_lines, "inspection")

    @staticmethod
    def validate_quote(views: tuple[CodeView, ...], start: int, end: int, quote: str,
                       path: str | None = None) -> bool:
        if start < 1 or end < start or not quote.strip():
            return False
        views = tuple(view for view in views if path is None or view.path == path)
        versions = {(view.snapshot_id, view.file_version_id, view.path) for view in views}
        if len(versions) != 1:
            return False
        available = {}
        for view in views:
            available.update(dict(enumerate(view.text.splitlines(), view.start_line)))
        if any(number not in available for number in range(start, end + 1)):
            return False
        text = "\n".join(available[number] for number in range(start, end + 1))
        return " ".join(quote.split()) in " ".join(text.split())
