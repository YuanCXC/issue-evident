"""组织已有位置和归属；收尾不检索、不读码、不调用模型。"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any
from contracts import (CandidateKind, EntityKind, Evidence, LocalizationResult, OutputLocation,
                       RankedCandidate, Task)
from options import RuntimeOptions


class ResultBuilder:
    def __init__(self, options: RuntimeOptions):
        self.options = options

    def build(self, task: Task, candidates: Sequence[RankedCandidate],
              evidence: Sequence[Evidence], statuses: Mapping[str, str],
              stop_reasons: Mapping[str, str], usage: Mapping[str, Any],
              rounds: int, trace_reference: str | None = None,
              priorities: Mapping[str, int] | None = None) -> LocalizationResult:
        priorities = priorities or {}
        groups: dict[str, list[RankedCandidate]] = defaultdict(list)
        candidate_paths = {item.candidate.candidate_id: item.candidate.path for item in candidates}
        for item in candidates:
            if item.candidate.role in self.options.target_roles and (
                item.score >= self.options.output_min_score or item.candidate.location_id in priorities
            ):
                groups[item.candidate.location_id].append(item)
        positions = []
        entity_priorities, file_priorities = {}, {}
        for group in groups.values():
            candidate = group[0].candidate
            if candidate.kind == CandidateKind.ENTITY and candidate.location_id in priorities:
                priority = priorities[candidate.location_id]
                entity_priorities[(candidate.path, candidate.symbol, candidate.start_line, candidate.end_line)] = priority
                file_priorities[candidate.path] = min(file_priorities.get(candidate.path, priority), priority)
            supports: dict[str, float] = {}
            provenance = []
            branches = set()
            for item in group:
                supports[item.candidate.requirement_id] = max(
                    supports.get(item.candidate.requirement_id, 0.0), item.requirement_support)
                provenance.extend(item.candidate.provenance)
                if item.candidate.branch_id:
                    branches.add(item.candidate.branch_id)
            independent = {
                (entry.kind, entry.start_line, entry.end_line, entry.content)
                for entry in evidence if entry.requirement_id in supports and entry.kind != "context"
                and candidate_paths.get(entry.candidate_id) == candidate.path
                and (candidate.start_line is None or
                     candidate.start_line <= entry.start_line <= entry.end_line <= candidate.end_line)
            }
            positions.append(OutputLocation(
                candidate.kind, candidate.path, max(item.score for item in group), candidate.symbol,
                candidate.start_line, candidate.end_line, candidate.entity_kind,
                tuple(sorted(supports.items())), tuple(sorted(branches)),
                tuple(dict.fromkeys(provenance)), len(independent)))
        order = lambda item: (-item.score, item.path, item.start_line or 0, item.symbol or "")
        entity_order = lambda item: (entity_priorities.get(
            (item.path, item.symbol, item.start_line, item.end_line), float("inf")), *order(item))
        file_order = lambda item: (file_priorities.get(item.path, float("inf")), *order(item))
        # 完整排名保留同一批已经检查的有效位置，短列表只在展示时截断。
        entity_ranking = tuple(sorted((item for item in positions if item.kind == CandidateKind.ENTITY),
                                     key=entity_order))
        entities = entity_ranking[:self.options.entity_output_k]
        function_ranking = tuple(item for item in entity_ranking
                                 if item.entity_kind in (EntityKind.FUNCTION, EntityKind.METHOD))
        spans = []
        lines = 0
        for item in sorted((item for item in positions if item.kind == CandidateKind.SPAN), key=order):
            amount = item.end_line - item.start_line + 1
            if lines + amount <= self.options.span_output_lines:
                spans.append(item)
                lines += amount
            if len(spans) >= self.options.span_output_k:
                break
        by_file: dict[str, list[OutputLocation]] = defaultdict(list)
        for item in positions:
            by_file[item.path].append(item)
        files = []
        for path, group in by_file.items():
            supports: dict[str, float] = {}
            provenance = []
            branches = set()
            for item in group:
                for requirement, score in item.requirement_support:
                    supports[requirement] = max(supports.get(requirement, 0.0), score)
                provenance.extend(item.provenance)
                branches.update(item.branch_support)
            files.append(OutputLocation(CandidateKind.FILE, path, max(item.score for item in group),
                                        requirement_support=tuple(sorted(supports.items())),
                                        branch_support=tuple(sorted(branches)),
                                        provenance=tuple(dict.fromkeys(provenance))))
        file_ranking = tuple(sorted(files, key=file_order))
        return LocalizationResult(task.instance_id, task.repo, task.base_commit,
                                  file_ranking[:self.options.file_output_k],
                                  entities, tuple(spans), dict(statuses), dict(stop_reasons),
                                  dict(usage), rounds, trace_reference,
                                  rankings={"files": file_ranking, "entities": entity_ranking,
                                            "functions": function_ranking},
                                  ranking_scope="inspected")
