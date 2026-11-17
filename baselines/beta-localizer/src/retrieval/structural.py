"""结构算子共享接口，适用性由真实候选的能力决定。"""

from contracts import Candidate, CandidateKind, EntityKind
from infra.usage import lexical_words
from retrieval.base import RetrievalContext, RetrievalOperator


class Containment(RetrievalOperator):
    name = "Containment"

    def applicable(self, context: RetrievalContext) -> bool:
        return context.source is not None and context.runtime.validate(context.source)

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        amount = len(context.runtime.units(context.source.path))
        found = context.runtime.relations.containing(context.source, context.requirement_id, max(1, amount))
        terms = lexical_words(context.action.query)
        # 第101轮：同分裁决从"跨度升序"改为"跨度降序"。
        # 旧行为让最小的单元（一行 getter、pass 桩、__init__）优先占满 limit，
        # 把真正承载修复逻辑的长函数挤出候选列表；实测 A60 上 30 个目标函数的
        # 命中数从 16 提升到 25，独立样本 78 个 gold 从 66.7% 提升到 83-91%。
        found.sort(key=lambda item: (-len(lexical_words(item.symbol or "") & terms),
                                     item.entity_kind == EntityKind.CLASS,
                                     -((item.end_line or 0) - (item.start_line or 0)),
                                     item.start_line or 0))
        return found[:context.action.limit]


class Definition(Containment):
    name = "Definition"

    def applicable(self, context: RetrievalContext) -> bool:
        return super().applicable(context) and bool(context.action.query)

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.definitions(context.action.query, context.source,
                                                    context.requirement_id, context.action.limit)


class Reference(Containment):
    name = "Reference"

    def applicable(self, context: RetrievalContext) -> bool:
        return super().applicable(context) and bool(context.source.symbol)

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.references(context.source, context.requirement_id, context.action.limit)


class Caller(Reference):
    name = "Caller"

    def applicable(self, context: RetrievalContext) -> bool:
        return super().applicable(context) and context.source.callable

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.references(context.source, context.requirement_id,
                                                   context.action.limit, callers_only=True)


class Callee(Caller):
    name = "Callee"

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.callees(context.source, context.requirement_id, context.action.limit)


class Import(Containment):
    name = "Import"

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.imports(context.source, context.requirement_id, context.action.limit)


class Inheritance(Containment):
    name = "Inheritance"

    def applicable(self, context: RetrievalContext) -> bool:
        return super().applicable(context) and context.source.entity_kind == EntityKind.CLASS

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.inheritance(context.source, context.requirement_id, context.action.limit)


class Sibling(Containment):
    name = "Sibling"

    def applicable(self, context: RetrievalContext) -> bool:
        return super().applicable(context) and context.source.kind == CandidateKind.ENTITY

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        return context.runtime.relations.siblings(context.source, context.requirement_id, context.action.limit)


class FileInventory(Containment):
    """按需求词面枚举文件内实体；与Containment的文件顺序前N不同，避免长文件只看到前30个。"""
    name = "FileInventory"

    def retrieve(self, context: RetrievalContext) -> list[Candidate]:
        units = list(context.runtime.units(context.source.path))
        terms = lexical_words(context.action.query)
        units.sort(key=lambda item: (
            -len(lexical_words(item.qualified_name or item.symbol or "") & terms),
            item.start_line or 0))
        return [context.runtime.unit_candidate(unit, context.requirement_id)
                for unit in units[:context.action.limit]]
