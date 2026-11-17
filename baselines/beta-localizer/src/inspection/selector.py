"""对已读实体进行可选语义选择；模型只能返回当前候选的编号。"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
import json

from contracts import CandidateKind, CodeView, RankedCandidate, Requirement, Task, identity
from infra.api import ModelAPI
from infra.trace import TraceRecorder
from infra.usage import estimate_tokens
from options import DEFAULT_OUTPUT_TOKENS

SELECTION_CODE_TOKENS = 160
SELECTION_MAX_LOCATIONS = 10
SELECTION_OUTPUT_TOKENS = DEFAULT_OUTPUT_TOKENS

SELECTION_PROMPT = (
    "You localize software defects in the pre-fix repository. Select code locations that need "
    "an edit to address the issue. A wrapper that merely calls relevant code, a broad container "
    "class, or a routine with similar vocabulary is not sufficient. Use only supplied IDs. "
    "Rank up to 10 repair-relevant locations. Code excerpts can be partial: do not assume "
    "unseen lines were inspected. Return exactly a JSON object "
    '{"locations": [IDs in order], "reason": "short explanation"}. No patch.\n\n'
    # 第59B轮回放对照：候选池、代码展示、编号与预算不变，只补排序判据，
    # 24 题三对同向、零退化（File MRR +0.0231、Function NDCG@10 +0.0256）。
    # 判据只约束"已给候选如何排序"，不改变获取，也不引入 Gold 信息。
    "Ordering rules for the returned list:\n"
    "1. Put the location whose own body must change first; locations that only forward, "
    "re-export, register, dispatch or configure the broken behaviour go later.\n"
    "2. A location that computes or stores the wrong value outranks one that only reports, "
    "validates, or formats it.\n"
    "3. When two locations both look plausible, prefer the one whose supplied lines contain "
    "the concrete state change described by the issue over one that only shares its vocabulary.\n"
    "4. Do not spend the list on multiple variants of the same wrapper; one representative is "
    "enough, and later slots should go to independently supported locations."
)


def known_lines(views: Sequence[CodeView]) -> dict[int, str]:
    result = {}
    versions = {(view.snapshot_id, view.file_version_id, view.path) for view in views}
    if len(versions) > 1:
        raise ValueError("语义选择不能混用不同版本的源码")
    for view in views:
        if view.start_line < 1 or view.end_line < view.start_line:
            raise ValueError("语义选择的已读代码区间不合法")
        for number, text in enumerate(view.text.splitlines(), view.start_line):
            if number > view.end_line or (number in result and result[number] != text):
                raise ValueError("语义选择的已读代码区间冲突")
            result[number] = text
    return result


class SemanticSelector:
    def __init__(self, api: ModelAPI, recorder: TraceRecorder, *,
                 max_tokens: int = SELECTION_OUTPUT_TOKENS):
        self.api, self.recorder = api, recorder
        self.max_tokens = max_tokens

    def _excerpt(self, candidate, lines, requirements):
        selected = []
        for number, text in sorted(lines.items()):
            line = f"{number}: {text}"
            if estimate_tokens("\n".join(selected + [line])) > SELECTION_CODE_TOKENS:
                break
            selected.append(line)
        return selected

    @staticmethod
    def needs_review(pool: Sequence[RankedCandidate],
                     all_candidates: Sequence[RankedCandidate],
                     requirements: Sequence[Requirement]) -> tuple[bool, str]:
        locations = {item.candidate.location_id for item in pool}
        if len(locations) <= 1:
            return False, "已读实现中没有可供语义区分的替代实体"
        # 符号检索的唯一事实与重排第一名一致时直接保留；不使用需求类型。
        for requirement in requirements:
            relevant = [item for item in pool if item.candidate.requirement_id == requirement.id]
            if not relevant:
                return True, "部分需求缺少明确的实现入口"
            best = max(relevant, key=lambda item: item.score).candidate
            if not best.callable:
                return True, "当前高分容器仍需与具体实现区分"
            grounded = defaultdict(set)
            for item in all_candidates:
                candidate = item.candidate
                if candidate.requirement_id != requirement.id or not candidate.callable:
                    continue
                for source in candidate.provenance:
                    cue = source.source_cue
                    if source.operator != "SymbolSearch" or cue is None:
                        continue
                    symbol = candidate.symbol or ""
                    if symbol == cue.value or symbol.endswith("." + cue.value):
                        grounded[cue.value].add(candidate.location_id)
            if not any(found == {best.location_id} for found in grounded.values()):
                return True, "实体重排与唯一符号入口尚未形成一致结论"
        return False, "各需求的唯一符号入口与实体重排一致"

    def select(self, task: Task, requirements: Sequence[Requirement],
               candidates: Sequence[RankedCandidate],
               views: Mapping[str, tuple[CodeView, ...]],
               limit: int, round: int,
               frontier: Mapping[str, float] | None = None,
               preferred: set[str] | None = None) -> dict[str, int]:
        groups = defaultdict(list)
        for item in candidates:
            if item.candidate.kind == CandidateKind.ENTITY and views.get(item.candidate.location_id):
                groups[item.candidate.location_id].append(item)
        ordered = sorted(groups.values(), key=lambda group: (
            bool(preferred) and group[0].candidate.location_id not in preferred,
            -(frontier.get(group[0].candidate.location_id, 0.0) if frontier is not None
              else max(item.score for item in group)), group[0].candidate.path,
            group[0].candidate.start_line))[:limit]
        documents, identifiers, scores = [], [], []
        for group in ordered:
            candidate = group[0].candidate
            if any((view.snapshot_id, view.file_version_id, view.path) != (
                candidate.snapshot_id, candidate.file_version_id, candidate.path
            ) for view in views[candidate.location_id]):
                raise ValueError("语义选择视图与候选的版本或路径不一致")
            lines = known_lines(views[candidate.location_id])
            for number in lines:
                if not candidate.start_line <= number <= candidate.end_line:
                    raise ValueError("语义选择不能读候选实体之外的源码")
            owners = {item.candidate.requirement_id for item in group}
            selected = self._excerpt(candidate, lines, [item for item in requirements if item.id in owners])
            if not selected:
                continue
            index = len(documents)
            documents.append({"id": index, "path": candidate.path, "symbol": candidate.symbol,
                              "requirements": sorted({item.candidate.requirement_id for item in group}),
                              "code": "\n".join(selected)})
            identifiers.append(candidate.location_id)
            fused = max(item.score for item in group)
            scores.append({"location_id": candidate.location_id, "score": fused,
                           "sort_score": (frontier.get(candidate.location_id, 0.0)
                                          if frontier is not None else fused)})
        if not documents:
            return {}
        query = {"issue": task.problem_statement,
                 "requirements": [{"id": item.id, "claim": item.claim,
                                   "issue_evidence": item.issue_evidence} for item in requirements],
                 "locations": documents}
        self.recorder.record("semantic_feedback_requested", round=round,
                             prompt_id="repair-selection-v2", input_digest=identity(query),
                             pool="history" if frontier is not None else "current",
                             max_tokens=self.max_tokens,
                             documents=documents,
                             location_ids=identifiers,
                             scores=scores)
        # 一次语义决策；传输重试仍由统一调用层按真实请求记账。
        response = self.api.complete([
            {"role": "system", "content": SELECTION_PROMPT},
            {"role": "user", "content": json.dumps(query, ensure_ascii=False)}],
            max_tokens=self.max_tokens, temperature=0)
        text = (response.value.get("content") or "").strip()
        try:
            value = json.loads(text[text.index("{"):text.rindex("}") + 1])
            selected = value["locations"]
            if not isinstance(selected, list) or any(
                isinstance(index, bool) or not isinstance(index, int)
                or not 0 <= index < len(identifiers) for index in selected
            ):
                raise ValueError("选择结果包含未知候选编号")
            selected = list(dict.fromkeys(selected))[:SELECTION_MAX_LOCATIONS]
        except (ValueError, KeyError, TypeError) as error:
            self.api.runner.usage.counts["feedback_rejections"] += 1
            self.recorder.record("semantic_feedback_rejected", round=round,
                                 reason="响应未通过候选编号校验", response=text,
                                 error_type=type(error).__name__)
            return {}
        self.recorder.record("semantic_feedback_completed", round=round,
                             selected=[identifiers[index] for index in selected], response=text)
        return {identifiers[index]: rank for rank, index in enumerate(selected)}
