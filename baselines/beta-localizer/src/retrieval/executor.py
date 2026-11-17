"""共享物理命中，重新登记每条需求的来源和候选身份。"""

from dataclasses import fields
from contracts import Candidate, Provenance, identity
from infra.trace import TraceRecorder
from retrieval.artifacts import ConfigSearch, DocSearch, GuardSearch, TestSearch
from retrieval.base import RetrievalContext, RetrievalOperator
from retrieval.bootstrap import FTS, PathSearch, SymbolSearch
from retrieval.entity import EntitySearch
from retrieval.facts import FactEntitySearch, FactSpanSearch
from retrieval.structural import (Callee, Caller, Containment, Definition, FileInventory, Import,
                                  Inheritance, Reference, Sibling)


def default_operators() -> tuple[RetrievalOperator, ...]:
    return (FTS(), PathSearch(), SymbolSearch(), EntitySearch(), FactEntitySearch(), FactSpanSearch(), Definition(), Reference(), Caller(),
            Callee(), Import(), Inheritance(), Containment(), Sibling(), FileInventory(),
            TestSearch(), DocSearch(), ConfigSearch(), GuardSearch())


class RetrievalExecutor:
    def __init__(self, recorder: TraceRecorder,
                 operators: tuple[RetrievalOperator, ...] | None = None):
        selected = operators if operators is not None else default_operators()
        self.operators = {operator.name: operator for operator in selected}
        if len(self.operators) != len(selected):
            raise ValueError("算子名称不能重复")
        self.recorder = recorder

    def execute(self, context: RetrievalContext) -> list[Candidate]:
        action = context.action
        if action.operator not in self.operators:
            raise ValueError(f"未知检索算子：{action.operator}")
        operator = self.operators[action.operator]
        usage = context.runtime.usage
        if not operator.applicable(context):
            self.recorder.record("operator_rejected", context.requirement_id, context.round,
                                 operator=action.operator, reason="来源或类型不合法")
            return []
        source = context.source
        key = identity(context.runtime.cache_id, action.operator, action.query,
                       source.location_id if source else None, action.limit)
        physical = context.runtime.cache.get("retrieval", key)
        cache_hit = physical is not None
        usage.counts["operator_executions"] += 1
        if physical is None:
            raw = operator.retrieve(context)
            physical = []
            for candidate in raw:
                if not context.runtime.validate(candidate):
                    usage.counts["invalid_candidates"] += 1
                    self.recorder.record("candidate_filtered", context.requirement_id, context.round,
                                         path=candidate.path, reason="快照、角色或坐标无效")
                    continue
                # 缓存只保留坐标字段，不保存上一条需求的判断或归属。
                physical.append({field.name: getattr(candidate, field.name)
                                 for field in fields(Candidate)
                                 if field.name not in ("requirement_id", "branch_id", "provenance")})
            context.runtime.cache.put("retrieval", key, tuple(physical))
            usage.counts["physical_operator_executions"] += 1
        else:
            usage.counts["retrieval_cache_hits"] += 1
        candidates: dict[str, Candidate] = {}
        for rank, position in enumerate(physical, 1):
            provenance = Provenance(action.operator, action.cue, action.source_candidate_id,
                                    rank, 1.0 / rank, action.strategy, context.round,
                                    context.branch_id)
            candidate = Candidate(requirement_id=context.requirement_id, branch_id=context.branch_id,
                                  provenance=(provenance,), **position)
            candidates.setdefault(candidate.location_id, candidate)
            self.recorder.record("candidate_retrieved", context.requirement_id, context.round,
                                 candidate_id=candidate.candidate_id, path=candidate.path,
                                 snapshot_id=candidate.snapshot_id, file_version_id=candidate.file_version_id,
                                 kind=candidate.kind, symbol=candidate.symbol, role=candidate.role,
                                 start_line=candidate.start_line, end_line=candidate.end_line,
                                 entity_kind=candidate.entity_kind, operator=action.operator,
                                 operator_rank=rank, source_candidate_id=action.source_candidate_id,
                                 strategy=action.strategy, cache_hit=cache_hit)
        self.recorder.record("operator_executed", context.requirement_id, context.round,
                             operator=action.operator, query=action.query,
                             source_candidate_id=action.source_candidate_id,
                             count=len(candidates), cache_hit=cache_hit, purpose=action.purpose)
        return list(candidates.values())
