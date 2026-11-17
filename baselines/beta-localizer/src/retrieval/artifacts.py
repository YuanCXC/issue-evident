"""非源码制品用于导航，条件搜索输出真实语句区间。"""

from contracts import Candidate, CandidateKind, FileRole
from infra.usage import lexical_words
from retrieval.base import RetrievalContext, RetrievalOperator


class ArtifactSearch(RetrievalOperator):
    roles: tuple[FileRole, ...]

    def applicable(self, context: RetrievalContext) -> bool:
        return bool(context.action.query or (context.source and context.source.symbol))

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        query = context.action.query or context.source.symbol or ""
        return context.runtime.index.fts(query, context.requirement_id, context.action.limit, self.roles)


class TestSearch(ArtifactSearch):
    name, roles = "TestSearch", (FileRole.TEST,)


class DocSearch(ArtifactSearch):
    name, roles = "DocSearch", (FileRole.DOC,)


class ConfigSearch(ArtifactSearch):
    name, roles = "ConfigSearch", (FileRole.CONFIG, FileRole.SCHEMA)


class GuardSearch(RetrievalOperator):
    name = "GuardSearch"

    def applicable(self, context: RetrievalContext) -> bool:
        return context.source is not None or bool(context.action.query)

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        files = [context.source] if context.source else context.runtime.index.fts(
            context.action.query, context.requirement_id, context.action.limit)
        terms = lexical_words(context.action.query)
        found = []
        for source in files:
            parsed = context.runtime.syntax.parse(source.path)
            for fact in parsed.facts:
                if fact.kind not in ("guard", "exception"):
                    continue
                if source.kind != CandidateKind.FILE and not (
                    source.start_line <= fact.start_line <= fact.end_line <= source.end_line
                ):
                    continue
                overlap = len(lexical_words(fact.text) & terms)
                if terms and not overlap:
                    continue
                unit = parsed.entity_at(fact.start_line)
                candidate = Candidate(context.requirement_id, source.snapshot_id, source.file_version_id,
                                      CandidateKind.SPAN, source.path, source.role,
                                      unit.qualified_name if unit else None, fact.start_line, fact.end_line,
                                      unit.entity_kind if unit else None)
                found.append((-overlap, source.path, fact.start_line, candidate))
        found.sort(key=lambda item: item[:-1])
        return [item[-1] for item in found[:context.action.limit]]
