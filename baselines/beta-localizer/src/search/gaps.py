"""把“还缺哪项源码关系”显式化为四类证据缺口，并映射到现有算子。

缺口只来自当前需求、已读事实和线索，不使用 Gold。检测器只提议动作，
预算、去重与是否继续由 SearchPolicy 决定。
"""

from dataclasses import dataclass

from contracts import CandidateKind, CueKind, EntityKind, SearchAction
from infra.usage import lexical_words
from options import RuntimeOptions
from search.state import SearchUnit

GAP_KINDS = ("missing_implementation", "unresolved_call", "untracked_data_flow", "unknown_branch")


@dataclass(frozen=True, slots=True)
class EvidenceGap:
    kind: str
    source_candidate_id: str | None
    target: str | None
    action: SearchAction


class GapDetector:
    def __init__(self, options: RuntimeOptions):
        self.options = options

    def detect(self, unit: SearchUnit) -> list[EvidenceGap]:
        query = unit.requirement.claim + " " + (unit.requirement.issue_evidence or "")
        terms = lexical_words(query)
        ordered = unit.ordered()
        inspected = [item for item in ordered if item.candidate.location_id in unit.inspected]
        callables = [item for item in inspected if item.candidate.callable]
        inspected_symbols = {item.candidate.symbol for item in callables if item.candidate.symbol}
        gaps: list[EvidenceGap] = []
        seen: set[str] = set()

        def add(kind: str, source, target, action: SearchAction) -> None:
            if action.action_id in unit.attempted or action.action_id in seen:
                return
            seen.add(action.action_id)
            gaps.append(EvidenceGap(kind, source.candidate_id if source else None, target, action))

        # 1) 只有文件/类容器，还没有具体实现
        containers = [item for item in inspected
                      if item.candidate.kind == CandidateKind.FILE
                      or (item.candidate.kind == CandidateKind.ENTITY
                          and item.candidate.entity_kind == EntityKind.CLASS)]
        for item in containers[:3]:
            source = item.candidate
            inside = [other for other in callables
                      if other.candidate.path == source.path
                      and (source.start_line is None
                           or (source.start_line <= other.candidate.start_line
                               and other.candidate.end_line <= source.end_line))]
            if inside:
                continue
            add("missing_implementation", source, None,
                SearchAction("Containment", query, source.candidate_id,
                             purpose="缺口：只有容器，缺少具体实现",
                             strategy="implementation", limit=self.options.recall_limit))

        # 2) 已见调用，但被调实现没有读过
        for item in callables[:8]:
            facts = unit.facts.get(item.candidate.location_id, ())
            for fact in facts:
                if fact.kind != "call" or not fact.target:
                    continue
                symbol = fact.target.split(".")[-1]
                if len(symbol) < 2:
                    continue
                if any(existing == fact.target or (existing or "").endswith("." + symbol)
                       for existing in inspected_symbols):
                    continue
                if not lexical_words(fact.text) & terms:
                    continue
                add("unresolved_call", item.candidate, fact.target,
                    SearchAction("Definition", fact.target, item.candidate.candidate_id,
                                 purpose="缺口：已见调用但被调实现未解析",
                                 strategy="structure", limit=self.options.recall_limit))
                break

        # 3) 参数/变量出现在需求里，但后续使用没有追踪
        for item in inspected[:10]:
            facts = unit.facts.get(item.candidate.location_id, ())
            for fact in facts:
                if fact.kind not in ("assignment", "parameter") or not fact.target:
                    continue
                if len(fact.target) < 3:
                    continue
                if not lexical_words(fact.target) & terms:
                    continue
                add("untracked_data_flow", item.candidate, fact.target,
                    SearchAction("Reference", source_candidate_id=item.candidate.candidate_id,
                                 purpose="缺口：参数或变量的后续使用未追踪",
                                 strategy="structure", limit=self.options.recall_limit))
                break

        # 4) 已经出现异常/守卫事实，但分支覆盖还没有核对
        exception_cue = any(cue.kind == CueKind.EXCEPTION for cue in unit.cues)
        branch_terms = terms & {"error", "exception", "raise", "fail", "invalid", "warning", "none"}
        if exception_cue or branch_terms:
            for item in inspected[:10]:
                facts = unit.facts.get(item.candidate.location_id, ())
                if not any(fact.kind == "exception" for fact in facts):
                    continue
                add("unknown_branch", item.candidate, None,
                    SearchAction("GuardSearch", query, item.candidate.candidate_id,
                                 purpose="缺口：异常或条件分支的真实覆盖未核对",
                                 strategy="constraint", limit=self.options.recall_limit))
                break

        gaps.sort(key=lambda gap: GAP_KINDS.index(gap.kind))
        return gaps[:8]
