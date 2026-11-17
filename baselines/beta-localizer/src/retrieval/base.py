"""算子上下文明确包含动作和真实来源；不导入 SearchState。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Mapping
from contracts import Candidate, SearchAction
from repository.runtime import SnapshotRuntime


@dataclass(frozen=True)
class RetrievalContext:
    runtime: SnapshotRuntime
    requirement_id: str
    action: SearchAction
    candidates: Mapping[str, Candidate]
    round: int
    branch_id: str | None = None

    @property
    def source(self) -> Candidate | None:
        return self.candidates.get(self.action.source_candidate_id or "")


class RetrievalOperator(ABC):
    name: str

    @abstractmethod
    def applicable(self, context: RetrievalContext) -> bool:
        raise NotImplementedError

    @abstractmethod
    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        raise NotImplementedError
