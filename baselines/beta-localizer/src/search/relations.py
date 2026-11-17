"""需求—代码关系的四类显式状态：未知、证据不足、已核对支持、已有反驳。

状态只由需求线索与已读源码/事实更新，不使用 Gold。`contradicted` 目前只对
异常线索做保守代理：读到异常事实但不是需求所指的异常。它不冒充语义证明。
"""

from contracts import Candidate, CandidateKind, CodeView, CueKind, SearchCue
from repository.syntax import ProgramFact

STATES = ("unknown", "insufficient", "supported", "contradicted")


def _values(cue: SearchCue) -> list[str]:
    if cue.kind == CueKind.TEXT:
        return [item for item in cue.value.split() if len(item) > 2][:8]
    return [cue.value] if len(cue.value) > 1 else []


def initial_relations(cues: list[SearchCue] | tuple[SearchCue, ...]) -> dict[str, str]:
    relations = {}
    for cue in cues:
        for value in _values(cue):
            relations[f"{cue.kind.value}:{value}"] = "unknown"
    return relations


def _haystack(candidate: Candidate, facts: tuple[ProgramFact, ...],
              views: tuple[CodeView, ...]) -> str:
    return "\n".join([candidate.path, candidate.symbol or "",
                      *(fact.text + " " + fact.target for fact in facts),
                      *(view.text for view in views)]).lower()


def update_relations(relations: dict[str, str], sources: dict[str, str],
                     candidate: Candidate, facts: tuple[ProgramFact, ...],
                     views: tuple[CodeView, ...]) -> None:
    haystack = _haystack(candidate, facts, views)
    has_exception = any(fact.kind == "exception" for fact in facts)
    for key, status in list(relations.items()):
        kind, value = key.split(":", 1)
        if value.lower() in haystack:
            relations[key] = "supported"
            sources[key] = candidate.path
        elif kind == CueKind.EXCEPTION.value and has_exception and status != "supported":
            # 代理：当前文件确有异常，但不是需求所指的异常。
            relations[key] = "contradicted"
            sources[key] = candidate.path
        elif status == "unknown":
            relations[key] = "insufficient"
            sources[key] = candidate.path


def adjustment(relations: dict[str, str], sources: dict[str, str], candidate: Candidate,
               facts: tuple[ProgramFact, ...]) -> float:
    """把关系状态转成很小的排序修正；只影响同分附近的比较。"""
    haystack = _haystack(candidate, facts, ()).lower()
    bonus = 0.0
    for key, status in relations.items():
        _, value = key.split(":", 1)
        if status == "supported" and (sources.get(key) == candidate.path
                                      or value.lower() in haystack):
            bonus = max(bonus, 0.02)
        if status == "contradicted" and sources.get(key) == candidate.path:
            bonus = min(bonus, -0.05)
    return bonus


def unresolved_priority(relations: dict[str, str], candidate: Candidate,
                        facts: tuple[ProgramFact, ...]) -> float:
    """缺口引导：候选能核对一条尚未解决的具体关系时优先读取。

    只认 PATH/SYMBOL/EXCEPTION 这类具体线索；泛化 TEXT/IDENTIFIER 不触发，
    避免把大量仅词面重合的候选排到高分候选前面。
    """
    haystack = f"{candidate.path}\n{candidate.symbol or ''}".lower()
    targets = " ".join(fact.target for fact in facts).lower()
    priority = 0.0
    for key, status in relations.items():
        if status not in ("unknown", "insufficient"):
            continue
        kind, value = key.split(":", 1)
        if kind not in (CueKind.PATH.value, CueKind.SYMBOL.value, CueKind.EXCEPTION.value):
            continue
        matched = value.lower() in haystack or (
            kind == CueKind.EXCEPTION.value and value.lower() in targets)
        if matched:
            priority = 1.0 if status == "unknown" else 0.8
    return priority


def open_cues(relations: dict[str, str]) -> list[tuple[str, str]]:
    """未解决的具体线索，按 PATH/SYMBOL/EXCEPTION 优先返回。"""
    order = {CueKind.PATH.value: 0, CueKind.SYMBOL.value: 1, CueKind.EXCEPTION.value: 2}
    values = []
    for key, status in relations.items():
        if status not in ("unknown", "insufficient"):
            continue
        kind, value = key.split(":", 1)
        if kind in order:
            values.append((order[kind], kind, value))
    return [(kind, value) for _, kind, value in sorted(values)]



