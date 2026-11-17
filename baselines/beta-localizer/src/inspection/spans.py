"""只从实际访问过的语句中产生 Span，不把整个实体当区间答案。"""

from contracts import Candidate, CandidateKind, Provenance, Requirement
from infra.usage import lexical_words
from repository.syntax import ProgramFact


class SpanExtractor:
    def extract(self, candidate: Candidate, requirement: Requirement,
                facts: tuple[ProgramFact, ...], round: int) -> tuple[Candidate, ...]:
        terms = lexical_words(requirement.claim + " " + (requirement.issue_evidence or ""))
        selected = []
        for fact in facts:
            if fact.kind not in ("assignment", "call", "guard", "exception", "return"):
                continue
            overlap = len(terms & lexical_words(fact.text + " " + fact.target))
            if not overlap:
                continue
            priority = 1 if fact.kind in ("guard", "exception", "assignment") else 0
            selected.append((-overlap, -priority, fact.end_line - fact.start_line, fact.start_line, fact))
        found: dict[tuple[int, int], Candidate] = {}
        for *_, fact in sorted(selected, key=lambda item: item[:-1]):
            position = (fact.start_line, fact.end_line)
            found.setdefault(position, Candidate(
                candidate.requirement_id, candidate.snapshot_id, candidate.file_version_id,
                CandidateKind.SPAN, candidate.path, candidate.role,
                fact.owner or candidate.symbol, fact.start_line, fact.end_line, candidate.entity_kind,
                candidate.branch_id, (Provenance("InspectSpan", source_candidate_id=candidate.candidate_id,
                                                operator_rank=len(found) + 1, round=round,
                                                branch_id=candidate.branch_id),),
            ))
            if len(found) >= 3:
                break
        return tuple(found.values())
