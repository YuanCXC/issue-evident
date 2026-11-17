"""程序事实变成需求归属的证据，语义完成度不由 AST 冒充判断。"""

from dataclasses import dataclass, replace
from contracts import Candidate, CandidateKind, CodeView, EntityKind, Evidence, Provenance, Requirement, SearchCue, identity
from inspection.spans import SpanExtractor
from repository.runtime import SnapshotRuntime
from repository.syntax import ProgramFact
from retrieval.cues import code_cue


@dataclass(frozen=True)
class InspectionResult:
    evidence: tuple[Evidence, ...]
    cues: tuple[SearchCue, ...]
    candidates: tuple[Candidate, ...]
    facts: tuple[ProgramFact, ...]


class Inspector:
    def __init__(self, runtime: SnapshotRuntime):
        self.runtime = runtime
        self.spans = SpanExtractor()

    def inspect(self, candidate: Candidate, views: tuple[CodeView, ...],
                requirement: Requirement, round: int) -> InspectionResult:
        parsed = self.runtime.syntax.parse(candidate.path)
        facts = tuple(fact for fact in parsed.facts
                      if any(view.start_line <= fact.start_line <= fact.end_line <= view.end_line
                             for view in views))
        evidence = []
        cues = []
        for fact in facts:
            if fact.kind == "reference":
                continue
            evidence.append(Evidence(identity(candidate.candidate_id, fact.kind, fact.start_line,
                                              fact.end_line, fact.target), requirement.id,
                                     candidate.candidate_id, fact.kind, fact.text, "python_ast",
                                     round, fact.start_line, fact.end_line, fact.target or None,
                                     candidate.branch_id))
            if fact.kind in ("call", "assignment", "parameter", "exception") and fact.target:
                cues.append(code_cue(fact.target, candidate))
        for view in views:
            evidence.append(Evidence(identity(candidate.candidate_id, "context", view.digest),
                                     requirement.id, candidate.candidate_id, "context", view.text,
                                     "source_view", round, view.start_line, view.end_line,
                                     branch_id=candidate.branch_id))
        derived = list(self.spans.extract(candidate, requirement, facts, round))
        if candidate.kind != CandidateKind.ENTITY or candidate.entity_kind == EntityKind.CLASS:
            for entity in parsed.entities:
                unit = entity.unit
                if candidate.entity_kind == EntityKind.CLASS and not (
                    candidate.start_line <= unit.start_line and unit.end_line <= candidate.end_line
                    and unit.qualified_name != candidate.symbol
                ):
                    continue
                if any(view.start_line <= unit.end_line and unit.start_line <= view.end_line
                       for view in views):
                    found = self.runtime.unit_candidate(unit, requirement.id)
                    derived.append(replace(found, branch_id=candidate.branch_id,
                                           provenance=(Provenance("InspectEntity",
                                               source_candidate_id=candidate.candidate_id,
                                               operator_rank=1, round=round,
                                               branch_id=candidate.branch_id),)))
        return InspectionResult(tuple(evidence), tuple(dict.fromkeys(cues)), tuple(derived), facts)
