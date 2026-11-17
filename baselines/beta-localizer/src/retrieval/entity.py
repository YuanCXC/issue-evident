"""直接检索已索引的函数实现，补充文件与符号入口。"""

from contracts import Candidate
from retrieval.base import RetrievalContext, RetrievalOperator
from retrieval.cues import query_terms


class EntitySearch(RetrievalOperator):
    name = "EntitySearch"

    def applicable(self, context: RetrievalContext) -> bool:
        return bool(context.action.query.strip()) and context.source is None

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        query = " ".join(query_terms(context.action.query, limit=4096))
        return context.runtime.index.entities(query, context.requirement_id, context.action.limit)
