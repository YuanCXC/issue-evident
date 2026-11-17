"""保留完整标识符和出处，词面查询只承担补充召回。"""

import re
from contracts import Candidate, CueKind, Requirement, SearchCue, Task

PATH_PATTERN = re.compile(r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_.-]+\.(?:py|pyi|pyx|js|ts|java|cpp|cc|c|h|rs|go|rb|md|rst|yaml|yml|toml|json|ini)\b")
IDENTIFIER_PATTERN = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\b")
EXCEPTION_PATTERN = re.compile(r"\b[A-Z][A-Za-z0-9_]*(?:Error|Exception|Warning)\b")
STOP_WORDS = frozenset("the a an is are was were be been to of for from on in with without and or as at it this that these those if when how why what which where can cannot should could would does do not code function method class issue bug error expected actual current find determine implementation behavior return value some any all self cls true false none please using use need want also into then".split())


def query_terms(text: str, limit: int = 8) -> tuple[str, ...]:
    values = []
    for match in IDENTIFIER_PATTERN.finditer(text):
        word = match.group()
        if word.lower() not in STOP_WORDS and len(word) > 1 and word not in values:
            values.append(word)
    return tuple(values[:limit])


def extract_search_cues(task: Task, requirement: Requirement) -> tuple[SearchCue, ...]:
    cues: list[SearchCue] = []
    seen: set[tuple[CueKind, str]] = set()

    def add(kind: CueKind, value: str, source: str) -> None:
        value = value.strip().removesuffix("()")
        if value and (kind, value) not in seen:
            seen.add((kind, value))
            cues.append(SearchCue(kind, value, source))

    def explicit(text: str, source: str) -> None:
        paths = PATH_PATTERN.findall(text)
        for path in paths:
            add(CueKind.PATH, path.replace("\\", "/"), source)
        for error in EXCEPTION_PATTERN.findall(text):
            add(CueKind.EXCEPTION, error, source)
        quoted = re.findall(r"`([^`\n]{1,180})`", text)
        for fragment in quoted:
            if PATH_PATTERN.fullmatch(fragment):
                continue
            for identifier in IDENTIFIER_PATTERN.findall(fragment):
                if identifier.lower() not in STOP_WORDS:
                    add(CueKind.SYMBOL if "." in identifier or identifier[:1].isupper()
                        else CueKind.IDENTIFIER, identifier, source)
        cleaned = PATH_PATTERN.sub(" ", text)
        for identifier in IDENTIFIER_PATTERN.findall(cleaned):
            if identifier.lower() in STOP_WORDS:
                continue
            if "." in identifier or re.search(r"[a-z][A-Z]", identifier):
                add(CueKind.SYMBOL, identifier, source)
            elif "_" in identifier:
                add(CueKind.IDENTIFIER, identifier, source)

    explicit(requirement.claim, "requirement")
    explicit(requirement.issue_evidence or "", "issue_evidence")
    terms = query_terms((requirement.issue_evidence or "") + " " + requirement.claim)
    if terms:
        add(CueKind.TEXT, " ".join(terms), "requirement_context")
    # 缺少直接入口时才用 Issue 补充，防止所有需求被同一套全局线索覆盖。
    if not any(cue.kind in (CueKind.PATH, CueKind.SYMBOL, CueKind.IDENTIFIER) for cue in cues):
        explicit(task.problem_statement[:12000], "problem_statement")
    if not terms:
        fallback = query_terms(task.problem_statement)
        if fallback:
            add(CueKind.TEXT, " ".join(fallback), "problem_statement")
    return tuple(cues[:32])


def code_cue(value: str, candidate: Candidate) -> SearchCue:
    return SearchCue(CueKind.SYMBOL if "." in value else CueKind.IDENTIFIER,
                     value, "inspected_code", candidate.candidate_id)
