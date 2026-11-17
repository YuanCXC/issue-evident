"""可变状态由 Engine 推进，Requirement 本身保持不可变。"""

from collections import Counter
from dataclasses import dataclass, field
from contracts import (Candidate, CodeView, Evidence, RankedCandidate, Requirement,
                       SearchCue, SearchStatus, Task)
from repository.syntax import ProgramFact


@dataclass
class Branch:
    branch_id: str
    parent_branch_id: str | None
    requirement_id: str
    candidate_ids: tuple[str, ...] = ()
    strategy: str | None = None
    status: SearchStatus = SearchStatus.ACTIVE
    score: float = 0.0


@dataclass
class SearchUnit:
    unit_id: str
    requirement: Requirement
    cues: list[SearchCue]
    candidates: dict[str, Candidate] = field(default_factory=dict)
    rankings: dict[str, RankedCandidate] = field(default_factory=dict)
    decision_frontier: dict[str, float] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    views: dict[str, tuple[CodeView, ...]] = field(default_factory=dict)
    facts: dict[str, tuple[ProgramFact, ...]] = field(default_factory=dict)
    inspected: set[str] = field(default_factory=set)
    attempted: set[str] = field(default_factory=set)
    empty_operators: Counter = field(default_factory=Counter)
    branches: dict[str, Branch] = field(default_factory=dict)
    strategy: str = "bootstrap"
    status: SearchStatus = SearchStatus.ACTIVE
    stop_reason: str | None = None
    rounds: int = 0
    last_round: int = -1
    no_progress: int = 0
    gaps: list = field(default_factory=list)
    relations: dict[str, str] = field(default_factory=dict)
    relation_sources: dict[str, str] = field(default_factory=dict)
    skeleton_frontier: tuple[str, ...] = ()
    # 第94轮：队非空期间已放行的检索轮数，用于执行 retrieval_quota。
    retrieval_admitted: int = 0

    def ordered(self) -> list[RankedCandidate]:
        return sorted(self.rankings.values(), key=lambda item: (-item.score,
                      item.candidate.path, item.candidate.start_line or 0, item.candidate.kind))

    def pending(self, minimum: float) -> list[RankedCandidate]:
        selected = [self.rankings[key] for key in self.skeleton_frontier
                    if key in self.rankings and key not in self.inspected]
        if selected:
            # 模型选择必须成为真实读取机会，不能再被同一相关性门槛提前否决。
            return selected
        ordered = self.ordered()
        best = ordered[0].score if ordered else 0.0
        cutoff = max(minimum, best * 0.65)
        return [item for item in ordered if item.candidate.location_id not in self.inspected
                and item.score >= cutoff]


@dataclass
class SearchState:
    task: Task
    units: dict[str, SearchUnit]
    round: int = 0
    operations: int = 0
    semantic_priorities: dict[str, int] = field(default_factory=dict)
