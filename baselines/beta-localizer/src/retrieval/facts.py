"""两个粒度对照共用相同事实匹配，只改变返回的真实位置。"""

from contracts import Candidate
from retrieval.base import RetrievalContext, RetrievalOperator
from retrieval.cues import query_terms


class FactEntitySearch(RetrievalOperator):
    name = "FactEntitySearch"
    granularity = "entity"

    def applicable(self, context: RetrievalContext) -> bool:
        return bool(context.action.query.strip()) and context.source is None

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        query = " ".join(query_terms(context.action.query, limit=4096))
        return context.runtime.fact_index.retrieve(query, context.requirement_id,
                                                   context.action.limit, self.granularity)


class FactSpanSearch(FactEntitySearch):
    name = "FactSpanSearch"
    granularity = "span"
