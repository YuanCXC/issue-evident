"""用一次联合骨架选择分配深读机会，保留原需求身份与真实源码边界。"""

from dataclasses import replace
import json
from contracts import Candidate, Provenance, RankedCandidate, Requirement, Task
from infra.api import ModelAPI
from infra.trace import TraceRecorder
from inspection.context import ContextReader

SKELETON_FILE_LIMIT = 3
SKELETON_TOKEN_LIMIT = 3000
SKELETON_PROMPT = """你负责仓库问题定位的读码选择。根据整个Issue、原始Requirements和真实文件骨架，
联合选择最值得进一步读取实现的类或函数。需求必须保持原义，骨架只提供入口，不能证明实现正确或错误。
优先选择能核对未解决线索、补充现有读取的信息或直接承担待修改行为的位置。类字段问题可以选择类。
只返回JSON：{"targets":[{"id":整数,"requirements":["原始需求ID"]}]}。
按全局读取优先级排列targets，长度不得超过max_targets；每项至少对应一条给出的需求。
只允许使用entities中已有编号及requirements中已有需求ID，允许空列表，不生成路径、代码或新需求。
"""


class SkeletonSelector:
    def __init__(self, api: ModelAPI, recorder: TraceRecorder):
        self.api, self.recorder = api, recorder

    def _paths(self, candidates: list[RankedCandidate], context: ContextReader) -> list[str]:
        paths = {}
        for item in candidates:
            candidate = item.candidate
            if candidate.role in context.options.target_roles and context.runtime.validate(candidate):
                paths[candidate.path] = max(paths.get(candidate.path, 0.0), item.score)
        return sorted(paths, key=lambda path: (-paths[path], path))[:min(
            SKELETON_FILE_LIMIT, context.options.file_output_k)]

    def _entries(self, path: str, allowance: int, candidates: list[RankedCandidate],
                 context: ContextReader):
        return context.skeleton(path, allowance)

    def select(self, task: Task, requirements: tuple[Requirement, ...],
               candidates: list[RankedCandidate], context: ContextReader,
               unresolved: dict[str, list], round: int) -> dict[str, tuple[Candidate, ...]]:
        runtime, options = context.runtime, context.options
        usage = runtime.usage
        paths = self._paths(candidates, context)
        allowance = min(SKELETON_TOKEN_LIMIT, (options.max_inspected_tokens - usage.inspected_tokens) // 4)
        documents, units = [], []
        for index, path in enumerate(paths):
            if allowance <= 0 or usage.elapsed >= options.max_seconds:
                break
            before = usage.inspected_tokens
            with usage.measure("skeleton_context"):
                entries = self._entries(path, allowance // (len(paths) - index), candidates, context)
            allowance -= usage.inspected_tokens - before
            for unit, views in entries:
                documents.append({"id": len(documents), "path": path,
                                  "symbol": unit.qualified_name or unit.symbol, "kind": unit.kind,
                                  "headers": [f"{view.start_line}: {view.text}" for view in views]})
                units.append(unit)
        needed = len(documents) > 1 and usage.elapsed < options.max_seconds
        self.recorder.record("skeleton_selection_gate", round=round, needed=needed,
                             files=paths, entities=len(documents))
        if not needed:
            usage.counts["skeleton_skipped"] += 1
            return {}
        query = {"issue": task.problem_statement,
                 "requirements": [{"id": item.id, "claim": item.claim,
                                   "issue_evidence": item.issue_evidence,
                                   "unresolved": unresolved.get(item.id, [])} for item in requirements],
                 "entities": documents, "max_targets": options.entity_output_k}
        self.recorder.record("skeleton_selection_requested", round=round,
                             prompt_id="requirement-skeleton-v1", documents=documents,
                             max_tokens=options.max_output_tokens,
                             source_tokens=usage.stage_tokens["skeleton"])
        usage.counts["skeleton_invocations"] += 1
        before = usage.counts["generative_requests"]
        try:
            response = self.api.complete([
                {"role": "system", "content": SKELETON_PROMPT},
                {"role": "user", "content": json.dumps(query, ensure_ascii=False)}],
                max_tokens=options.max_output_tokens, temperature=0)
        finally:
            usage.counts["skeleton_generative_requests"] += usage.counts["generative_requests"] - before
        text = (response.value.get("content") or "").strip()
        known = {item.id for item in requirements}
        selected = {item.id: [] for item in requirements}
        try:
            targets = json.loads(text[text.index("{"):text.rindex("}") + 1])["targets"]
            if not isinstance(targets, list) or len(targets) > options.entity_output_k:
                raise ValueError("骨架选择超过位置上限或不是列表")
            for order, target in enumerate(targets):
                identifier, owners = target["id"], target["requirements"]
                if (type(identifier) is not int or not 0 <= identifier < len(units)
                        or not isinstance(owners, list) or not owners
                        or any(not isinstance(owner, str) or owner not in known for owner in owners)):
                    raise ValueError("骨架选择包含未知位置或错误需求归属")
                for owner in dict.fromkeys(owners):
                    candidate = runtime.unit_candidate(units[identifier], owner)
                    candidate = replace(candidate, provenance=(Provenance(
                        "SkeletonSelection", operator_rank=order + 1,
                        strategy="skeleton", round=round),))
                    if candidate.location_id not in {item.location_id for item in selected[owner]}:
                        selected[owner].append(candidate)
        except (ValueError, KeyError, TypeError) as error:
            usage.counts["skeleton_rejections"] += 1
            self.recorder.record("skeleton_selection_rejected", round=round,
                                 error=str(error), response=text)
            return {}
        result = {owner: tuple(items) for owner, items in selected.items() if items}
        self.recorder.record("skeleton_selection_completed", round=round,
                             targets={owner: [item.location_id for item in items]
                                      for owner, items in result.items()})
        return result
