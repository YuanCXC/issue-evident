"""评分只使用调用方明确交付的代码视图。"""

from dataclasses import dataclass
from functools import lru_cache
import re
from contracts import Candidate, CodeView, Requirement, Task, identity
from infra.usage import lexical_words

COMMON_WORDS = frozenset("a an the is are be to of for from with without in on at and or as by this that these those it its if else when than then can cannot should could would not do does did has have had will issue bug error function method class code expected actual current behavior implementation return self cls true false none some all any using use need want please get set new old".split())


def meaningful_words(text: str) -> frozenset[str]:
    return lexical_words(text) - COMMON_WORDS


def weighted_words(text: str) -> dict[str, float]:
    result = {word: 1.0 for word in meaningful_words(text)}
    for identifier in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        if "_" in identifier or re.search(r"[a-z][A-Z]", identifier):
            result[identifier.lower()] = 4.0
    return result


@dataclass(frozen=True)
class CandidateFeatures:
    issue: str
    requirement: str
    path: str
    symbol: str
    kind: str
    code: str
    view_identity: tuple[str, ...]
    fact_kinds: tuple[str, ...] = ()
    view_ranges: tuple[tuple[int, int], ...] = ()

    def repair_input(self) -> dict[str, object]:
        return {"issue": self.issue, "path": self.path, "symbol": self.symbol,
                "kind": self.kind, "code": self.code, "fact_kinds": self.fact_kinds,
                "view_ranges": self.view_ranges}


@lru_cache(maxsize=2048)
def scoring_views(views: tuple[CodeView, ...]) -> tuple[str, tuple[str, ...], tuple[tuple[int, int], ...]]:
    if not views:
        return "", (), ()
    first = views[0]
    version = (first.snapshot_id, first.file_version_id, first.path)
    lines: dict[int, str] = {}
    for view in views:
        if (view.snapshot_id, view.file_version_id, view.path) != version:
            raise ValueError("评分视图不能混合不同源码版本或路径")
        if view.start_line < 1 or view.end_line < view.start_line:
            raise ValueError("评分视图的源码区间不合法")
        for number, text in enumerate(view.text.splitlines(), view.start_line):
            if number > view.end_line:
                raise ValueError("评分视图的文本超出声明区间")
            if number in lines and lines[number] != text:
                raise ValueError("同一版本源码的重叠评分视图内容冲突")
            lines[number] = text
    # 未读区间不补全；只合并明确交付的连续源码行。
    blocks: list[tuple[int, int, str]] = []
    start, previous = None, None
    texts: list[str] = []
    for number in sorted(lines):
        if previous is not None and number != previous + 1:
            blocks.append((start, previous, "\n".join(texts)))
            start, texts = None, []
        if start is None:
            start = number
        texts.append(lines[number])
        previous = number
    if previous is not None:
        blocks.append((start, previous, "\n".join(texts)))
    return ("\n\n".join(text for _, _, text in blocks),
            tuple(identity("score-view-union-v1", *version, start, end, text)
                  for start, end, text in blocks),
            tuple((start, end) for start, end, _ in blocks))


def features_for(task: Task, requirement: Requirement, candidate: Candidate,
                 views: tuple[CodeView, ...]) -> CandidateFeatures:
    if views and (views[0].snapshot_id, views[0].file_version_id, views[0].path) != (
        candidate.snapshot_id, candidate.file_version_id, candidate.path
    ):
        raise ValueError("评分视图与候选来源不一致")
    code, view_identity, ranges = scoring_views(views)
    return CandidateFeatures(task.problem_statement,
                             requirement.claim + " " + (requirement.issue_evidence or ""),
                             candidate.path, candidate.symbol or "", str(candidate.kind),
                             code, view_identity, view_ranges=ranges)
