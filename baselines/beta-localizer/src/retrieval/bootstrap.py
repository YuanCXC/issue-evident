"""存在性验证在检索结果中完成，不增加前置 grounding。"""

from contracts import Candidate
from retrieval.base import RetrievalContext, RetrievalOperator


class FTS(RetrievalOperator):
    name = "FTS"

    def applicable(self, context: RetrievalContext) -> bool:
        return bool(context.action.query.strip())

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.index.fts(context.action.query, context.requirement_id, context.action.limit)


class PathSearch(FTS):
    name = "PathSearch"

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.index.paths(context.action.query, context.requirement_id, context.action.limit)


class SymbolSearch(FTS):
    name = "SymbolSearch"

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.index.symbols(context.action.query, context.requirement_id, context.action.limit)
