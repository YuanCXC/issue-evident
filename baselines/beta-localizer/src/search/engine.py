"""唯一搜索循环：执行、读码、评分和状态更新在同一处记账。"""

from dataclasses import replace
import logging
from contracts import (Candidate, CandidateKind, ControlAction, Requirement, SearchAction,
                       SearchStatus, Task, identity)
from infra.models import ModelFailure
from infra.trace import TraceRecorder
from inspection.context import ContextReader, clip_views
from inspection.inspector import InspectionResult, Inspector
from inspection.selector import SemanticSelector
from inspection.skeleton import SkeletonSelector
from options import RuntimeOptions
from ranking.ranker import CandidateRanker
from repository.runtime import ResourceLimitReached, SnapshotRuntime
from retrieval.base import RetrievalContext
from retrieval.cues import code_cue, extract_search_cues
from retrieval.executor import RetrievalExecutor
from search.policy import SearchPolicy
from search.relations import (adjustment, initial_relations, open_cues, unresolved_priority,
                              update_relations)
from search.state import SearchState, SearchUnit
from search.strategy import SearchStrategy

logger = logging.getLogger(__name__)


class SearchEngine:
    def __init__(self, runtime: SnapshotRuntime, options: RuntimeOptions,
                 ranker: CandidateRanker, recorder: TraceRecorder,
                 selector: SemanticSelector | None = None):
        self.runtime, self.options, self.ranker, self.recorder = runtime, options, ranker, recorder
        self.selector = selector
        if options.skeleton_selection and selector is None:
            raise ValueError("骨架联合选择需要生成模型接口")
        self.skeleton = SkeletonSelector(selector.api, recorder) if (
            options.skeleton_selection and selector is not None) else None
        self.executor = RetrievalExecutor(recorder)
        self.context = ContextReader(runtime, options)
        self.inspector = Inspector(runtime)
        self.strategy, self.policy = SearchStrategy(options), SearchPolicy(options)
        # 跨需求共享的已读源码材料，只在 state_sharing != none 时填充。
        self.material: dict[str, dict] = {}

    @staticmethod
    def next_target(state: SearchState) -> SearchUnit | None:
        active = [unit for unit in state.units.values() if unit.status == SearchStatus.ACTIVE]
        return min(active, key=lambda unit: (unit.last_round, unit.unit_id)) if active else None

    def _register(self, unit: SearchUnit, candidates: list[Candidate] | tuple[Candidate, ...]) -> None:
        for candidate in candidates:
            if candidate.requirement_id != unit.requirement.id:
                raise ValueError("候选归属与当前需求不一致")
            if not self.runtime.validate(candidate):
                continue
            key = candidate.location_id
            previous = unit.candidates.get(key)
            if previous is not None:
                candidate = replace(candidate, provenance=tuple(dict.fromkeys(
                    previous.provenance + candidate.provenance)))
            unit.candidates[key] = candidate

    def _rank(self, state: SearchState, unit: SearchUnit) -> None:
        with self.runtime.usage.measure("ranking"):
            ranked = self.ranker.rank(state.task, unit.requirement,
                                      list(unit.candidates.values()), unit.views)
        if self.options.relation_mode == "structured":
            def adjusted(item):
                bonus = adjustment(unit.relations, unit.relation_sources, item.candidate,
                                   unit.facts.get(item.candidate.location_id, ()))
                return replace(item, score=min(1.0, max(0.0, item.score + bonus)))
            ranked = [adjusted(item) for item in ranked]
        unit.rankings = {item.candidate.location_id: item for item in ranked}

    def _preview_query(self, state: SearchState, unit: SearchUnit) -> str:
        """预览窗口的选择依据。

        默认仍用整体 Issue（既有行为）；requirement 模式改用当前需求的 claim 与原文
        证据，与后续评分、深读使用同一目标，用于核对"窗口展示与判断目标不一致"是否
        造成真实漏检。
        """
        if self.options.preview_scope == "requirement":
            return unit.requirement.claim + " " + (unit.requirement.issue_evidence or "")
        return state.task.problem_statement

    def _preview(self, state: SearchState, unit: SearchUnit,
                 preferred: set[str] | None = None,
                 groups: tuple[set[str], ...] = ()) -> None:
        self._rank(state, unit)
        selected = [item for item in unit.ordered() if item.candidate.location_id not in unit.views]
        if self.options.gap_mode in ("guided", "guided_full"):
            score_order = (sorted(selected, key=lambda item: item.candidate.location_id not in preferred)
                           if preferred else list(selected))
            gap_order = sorted(selected, key=lambda item: (
                -unresolved_priority(unit.relations, item.candidate,
                                     unit.facts.get(item.candidate.location_id, ())),
                -item.score, item.candidate.path, item.candidate.start_line or 0))
            chosen = score_order[:2]
            for item in gap_order:
                if len(chosen) >= self.options.preview_candidates:
                    break
                if item not in chosen and unresolved_priority(
                        unit.relations, item.candidate,
                        unit.facts.get(item.candidate.location_id, ())) > 0:
                    chosen.append(item)
            for item in score_order:
                if len(chosen) >= self.options.preview_candidates:
                    break
                if item not in chosen:
                    chosen.append(item)
            selected = chosen + [item for item in score_order if item not in chosen]
        elif preferred:
            # 先观察所选步骤真正返回的代码，再由同一重排模型决定是否值得深入。
            selected.sort(key=lambda item: item.candidate.location_id not in preferred)
        if groups:
            balanced, used = [], set()
            share = self.options.preview_candidates // len(groups)
            for group in groups:
                chosen = [item for item in selected if item.candidate.location_id in group
                          and item.candidate.location_id not in used][:share]
                balanced.extend(chosen)
                used.update(item.candidate.location_id for item in chosen)
            balanced.extend(item for item in selected if item.candidate.location_id not in used)
            selected = balanced
        for item in selected[:self.options.preview_candidates]:
            with self.runtime.usage.measure("code_preview"):
                views = self.context.preview(item.candidate, self._preview_query(state, unit))
            if views:
                unit.views[item.candidate.location_id] = views
                # 记录预览实际暴露的区间与所用查询来源，供离线核对"窗口选择依据"是否
                # 与后续评分/深读的需求目标一致；该事件只读，不改变搜索行为。
                self.recorder.record("candidate_previewed", unit.requirement.id, state.round,
                                     candidate_id=item.candidate.candidate_id,
                                     path=item.candidate.path,
                                     query_scope=self.options.preview_scope,
                                     intervals=[(view.start_line, view.end_line) for view in views])
        self._rank(state, unit)

    def _apply_inspection(self, unit: SearchUnit, candidate: Candidate,
                          views: tuple, result: InspectionResult, round: int) -> None:
        key = candidate.location_id
        unit.views[key] = tuple(dict.fromkeys(unit.views.get(key, ()) + views))
        unit.inspected.add(key)
        unit.facts[key] = tuple(dict.fromkeys(unit.facts.get(key, ()) + result.facts))
        if (self.options.relation_mode == "structured"
                or self.options.gap_mode in ("guided", "guided_query", "guided_full")):
            update_relations(unit.relations, unit.relation_sources, candidate,
                             result.facts, views)
            self.recorder.record("relations_updated", unit.requirement.id, round,
                                 statuses=dict(unit.relations))
        for evidence in result.evidence:
            unit.evidence[evidence.evidence_id] = evidence
        for cue in result.cues:
            if cue not in unit.cues:
                unit.cues.append(cue)
        self._register(unit, result.candidates)
        for derived in result.candidates:
            known_views = clip_views(derived, views)
            if known_views:
                # 新片段只能补充实体的已知上下文，不能抹掉此前读到的实现和调用事实。
                derived_key = derived.location_id
                unit.views[derived_key] = tuple(dict.fromkeys(
                    unit.views.get(derived_key, ()) + known_views))
                unit.inspected.add(derived.location_id)
                known_facts = tuple(
                    fact for fact in result.facts
                    if any(view.start_line <= fact.start_line <= fact.end_line <= view.end_line
                           for view in known_views))
                unit.facts[derived_key] = tuple(dict.fromkeys(
                    unit.facts.get(derived_key, ()) + known_facts))
            self.recorder.record("candidate_derived", unit.requirement.id, round,
                                 candidate_id=derived.candidate_id, kind=derived.kind,
                                 snapshot_id=derived.snapshot_id, file_version_id=derived.file_version_id,
                                 symbol=derived.symbol, role=derived.role,
                                 path=derived.path, start_line=derived.start_line,
                                 end_line=derived.end_line, source=candidate.candidate_id)
        self.recorder.record("candidate_inspected", unit.requirement.id, round,
                             candidate_id=candidate.candidate_id, path=candidate.path,
                             intervals=[(view.start_line, view.end_line) for view in views],
                             evidence_ids=[e.evidence_id for e in result.evidence],
                             facts=[{"kind": fact.kind, "start_line": fact.start_line,
                                     "end_line": fact.end_line, "target": fact.target,
                                     "owner": fact.owner} for fact in result.facts],
                             evidence_count=len(result.evidence))

    @staticmethod
    def _reattribute(result: InspectionResult, candidate: Candidate,
                     unit: SearchUnit) -> InspectionResult:
        evidence = tuple(replace(
            entry,
            evidence_id=identity(candidate.candidate_id, entry.kind, entry.start_line,
                                 entry.end_line, entry.target),
            requirement_id=unit.requirement.id, candidate_id=candidate.candidate_id)
            for entry in result.evidence)
        cues = tuple(code_cue(entry.value, candidate) for entry in result.cues)
        derived = tuple(replace(entry, requirement_id=unit.requirement.id,
                                branch_id=candidate.branch_id)
                        for entry in result.candidates)
        return InspectionResult(evidence, cues, derived, result.facts)

    def _inspect(self, state: SearchState, unit: SearchUnit) -> int:
        progress = 0
        pending = unit.pending(self.options.output_min_score)
        if self.options.gap_mode in ("guided", "guided_full"):
            def priority_of(item):
                return unresolved_priority(unit.relations, item.candidate,
                                           unit.facts.get(item.candidate.location_id, ()))
            score_pick = pending[0] if pending else None
            gap_pick = next((item for item in sorted(
                pending, key=lambda entry: (-priority_of(entry), -entry.score,
                                            entry.candidate.path,
                                            entry.candidate.start_line or 0))
                if score_pick is None or item.candidate.location_id != score_pick.candidate.location_id
                if priority_of(item) > 0), None)
            selected = (([score_pick] if score_pick else []) +
                        ([gap_pick] if gap_pick else []))[:self.options.inspect_batch]
            for item in pending:
                if len(selected) >= self.options.inspect_batch:
                    break
                if item not in selected:
                    selected.append(item)
        else:
            selected = pending[:self.options.inspect_batch]
        for item in selected:
            candidate = item.candidate
            if self.options.gap_mode == "guided":
                priority = unresolved_priority(unit.relations, candidate,
                                               unit.facts.get(candidate.location_id, ()))
                if priority > 0:
                    self.recorder.record("gap_guided", unit.requirement.id, state.round,
                                         stage="inspect", candidate_id=candidate.candidate_id,
                                         path=candidate.path, priority=priority,
                                         score=item.score)
            key = candidate.location_id
            material = self.material.get(key) if self.options.state_sharing != "none" else None
            if material is not None:
                views = material["views"]
                self.recorder.record("material_reused", unit.requirement.id, state.round,
                                     candidate_id=candidate.candidate_id, path=candidate.path,
                                     source_requirement=material.get("owner"),
                                     mode=self.options.state_sharing,
                                     intervals=[(view.start_line, view.end_line) for view in views])
                if self.options.state_sharing == "full" and material.get("result") is not None:
                    result = self._reattribute(material["result"], candidate, unit)
                else:
                    with self.runtime.usage.measure("inspection"):
                        result = self.inspector.inspect(candidate, views, unit.requirement, state.round)
                self._apply_inspection(unit, candidate, views, result, state.round)
                progress += 1
                continue
            query = unit.requirement.claim + " " + (unit.requirement.issue_evidence or "")
            with self.runtime.usage.measure("code_read"):
                views = self.context.read(candidate, query)
            if not views:
                if not self.runtime.lines(candidate.path):
                    unit.inspected.add(candidate.location_id)
                    self.recorder.record("candidate_inspected", unit.requirement.id, state.round,
                                         candidate_id=candidate.candidate_id, path=candidate.path,
                                         intervals=[], evidence_count=0, empty_file=True)
                    progress += 1
                    continue
                self._stop(state, unit, "resource_limit")
                break
            with self.runtime.usage.measure("inspection"):
                result = self.inspector.inspect(candidate, views, unit.requirement, state.round)
            self._apply_inspection(unit, candidate, views, result, state.round)
            if self.options.state_sharing != "none":
                self.material[key] = {"views": views, "facts": result.facts,
                                      "result": result, "owner": unit.requirement.id}
            progress += 1
        self._rank(state, unit)
        return progress

    def _stop(self, state: SearchState, unit: SearchUnit, reason: str) -> None:
        unit.status = SearchStatus.EXHAUSTED if reason == "actions_exhausted" else SearchStatus.STOPPED
        unit.stop_reason = reason
        self.recorder.record("requirement_stopped", unit.requirement.id, state.round,
                             reason=reason, status=unit.status)

    def _perform_round(self, state: SearchState, unit: SearchUnit,
                       actions: tuple[SearchAction, ...]) -> int:
        if not actions and any(key not in unit.inspected for key in unit.skeleton_frontier):
            # 骨架阶段已联合比较入口，这批名额直接深读，替代重复的逐候选预览准入。
            return self._inspect(state, unit)
        before = unit.pending(self.options.output_min_score)
        arrivals = set()
        groups = []
        for action in actions:
            unit.attempted.add(action.action_id)
            with self.runtime.usage.measure("retrieval"):
                candidates = self.executor.execute(RetrievalContext(
                    self.runtime, unit.requirement.id, action,
                    {item.candidate_id: item for item in unit.candidates.values()}, state.round))
            self._register(unit, candidates)
            groups.append({candidate.location_id for candidate in candidates})
            arrivals.update(candidate.location_id for candidate in candidates
                            if candidate.location_id not in unit.inspected)
            if not candidates:
                unit.empty_operators[action.operator] += 1
        lookahead = self.options.control_mode == "lookahead" and any(
            action.source_candidate_id for action in actions)
        fact_pair = len(actions) == 2 and actions[0].operator == "EntitySearch" and (
            actions[1].operator in ("FactEntitySearch", "FactSpanSearch"))
        self._preview(state, unit, arrivals if lookahead else None,
                      tuple(groups) if fact_pair else ())
        if fact_pair:
            self.runtime.usage.counts["fact_frontier_steps"] += 1
            self.recorder.record("fact_frontier_evaluated", unit.requirement.id, state.round,
                                 operators=[action.operator for action in actions],
                                 returned=[len(group) for group in groups],
                                 preview_limit=self.options.preview_candidates)
        if lookahead:
            selected = unit.pending(self.options.output_min_score)[:self.options.inspect_batch]
            self.runtime.usage.counts["lookahead_steps"] += 1
            promoted = [item for item in selected if item.candidate.location_id in arrivals]
            self.runtime.usage.counts["lookahead_promoted_candidates"] += len(promoted)
            self.recorder.record("lookahead_evaluated", unit.requirement.id, state.round,
                                 action_ids=[action.action_id for action in actions],
                                 arrived=len(arrivals),
                                 pending_before=[item.candidate.candidate_id
                                                 for item in before[:self.options.inspect_batch]],
                                 pending_before_score=before[0].score if before else None,
                                 arrived_scores=[{"candidate_id": unit.rankings[key].candidate.candidate_id,
                                                  "score": unit.rankings[key].score}
                                                 for key in sorted(arrivals) if key in unit.rankings],
                                 selected=[item.candidate.candidate_id for item in selected],
                                 promoted=[item.candidate.candidate_id for item in promoted])
        return self._inspect(state, unit)

    def _selection_pool(self, state: SearchState):
        pool, views = [], {}
        for unit in state.units.values():
            observed = {}
            for existing in unit.views.values():
                for view in existing:
                    if view.purpose != "inspection":
                        continue
                    key = (view.snapshot_id, view.file_version_id, view.path)
                    observed.setdefault(key, set()).add(view)
            for item in unit.ordered():
                candidate = item.candidate
                if candidate.kind != CandidateKind.ENTITY or candidate.role not in self.options.target_roles:
                    continue
                key = (candidate.snapshot_id, candidate.file_version_id, candidate.path)
                known = clip_views(candidate, tuple(observed.get(key, ())))
                if known:
                    pool.append(item)
                    views[candidate.location_id] = tuple(dict.fromkeys(
                        views.get(candidate.location_id, ()) + known))
        return pool, views

    def _select_skeleton(self, state: SearchState) -> None:
        if self.skeleton is None:
            return
        requirements = tuple(unit.requirement for unit in state.units.values())
        candidates = [item for unit in state.units.values() for item in unit.ordered()]
        try:
            selected = self.skeleton.select(state.task, requirements, candidates, self.context,
                {key: open_cues(unit.relations) for key, unit in state.units.items()}, state.round)
        except (ModelFailure, ResourceLimitReached) as error:
            self.runtime.usage.counts["skeleton_failures"] += 1
            self.recorder.record("skeleton_selection_failed", round=state.round, error=str(error))
            return
        for owner, entries in selected.items():
            unit = state.units[owner]
            if unit.stop_reason == "resource_limit":
                continue
            self._register(unit, entries)
            self._rank(state, unit)
            unit.skeleton_frontier = tuple(item.location_id for item in entries)
            if any(key not in unit.inspected for key in unit.skeleton_frontier):
                unit.status, unit.stop_reason = SearchStatus.ACTIVE, None

    def review(self, state: SearchState) -> None:
        if self.selector is None or self.options.feedback_mode == "off":
            return
        usage = self.runtime.usage
        pool, views = self._selection_pool(state)
        requirements = tuple(unit.requirement for unit in state.units.values())
        all_candidates = [item for unit in state.units.values() for item in unit.ordered()]
        needed, reason = self.selector.needs_review(pool, all_candidates, requirements)
        preferred = {key for unit in state.units.values() for key in unit.skeleton_frontier
                     if key in unit.inspected}
        if preferred:
            needed = len({item.candidate.location_id for item in pool}) > 1
            reason = "在实际已读实现上联合复核骨架选择"
        if self.options.feedback_mode == "always":
            needed, reason = len({item.candidate.location_id for item in pool}) > 1, "语义选择对照模式"
        if usage.elapsed >= self.options.max_seconds:
            needed, reason = False, "任务时间上限已达到"
        usage.counts["feedback_needed" if needed else "feedback_skipped"] += 1
        self.recorder.record("semantic_feedback_gate", round=state.round,
                             needed=needed, reason=reason,
                             candidates=len({item.candidate.location_id for item in pool}))
        if not needed:
            return
        try:
            frontier = None
            if self.options.feedback_pool == "history":
                frontier = {}
                for unit in state.units.values():
                    for key, score in unit.decision_frontier.items():
                        frontier[key] = max(frontier.get(key, 0.0), score)
            with self.runtime.usage.measure("semantic_selection"):
                priorities = self.selector.select(state.task, requirements, pool, views,
                                                  self.options.recall_limit, state.round, frontier,
                                                  preferred=preferred)
        except ModelFailure as error:
            # 可选反馈失败时保留已完成的搜索，并显式报告失败；不把任务从评价中移走。
            usage.counts["feedback_failures"] += 1
            self.recorder.record("semantic_feedback_failed", round=state.round, error=str(error))
            return
        state.semantic_priorities = priorities
        for item in pool:
            candidate = item.candidate
            if candidate.location_id not in priorities:
                continue
            unit = state.units[candidate.requirement_id]
            known = views[candidate.location_id]
            unit.views[candidate.location_id] = tuple(dict.fromkeys(
                unit.views.get(candidate.location_id, ()) + known))
            unit.inspected.add(candidate.location_id)
            # 语义选择仅改变输出次序；程序事实仍从实际已经读取的区间提取。
            with usage.measure("inspection"):
                result = self.inspector.inspect(candidate, known, unit.requirement, state.round)
            unit.facts[candidate.location_id] = tuple(dict.fromkeys(
                unit.facts.get(candidate.location_id, ()) + result.facts))
            for evidence in result.evidence:
                unit.evidence[evidence.evidence_id] = evidence
            self.recorder.record("candidate_inspected", unit.requirement.id, state.round,
                                 candidate_id=candidate.candidate_id, path=candidate.path,
                                 intervals=[(view.start_line, view.end_line) for view in known],
                                 evidence_ids=[entry.evidence_id for entry in result.evidence],
                                 evidence_count=len(result.evidence), reused_code=True)

    def run(self, task: Task, requirements: tuple[Requirement, ...]) -> SearchState:
        units = {}
        for requirement in requirements:
            cues = extract_search_cues(task, requirement)
            unit = SearchUnit(identity(task.instance_id, requirement.id), requirement, list(cues))
            if (self.options.relation_mode == "structured"
                    or self.options.gap_mode in ("guided", "guided_query", "guided_full")):
                unit.relations = initial_relations(cues)
            units[requirement.id] = unit
            self.recorder.record("requirement_loaded", requirement.id,
                                 requirement_type=requirement.requirement_type)
            for cue in cues:
                self.recorder.record("cue_extracted", requirement.id, kind=cue.kind,
                                     value=cue.value, source=cue.source)
        state = SearchState(task, units)
        skeleton_considered = False
        while (unit := self.next_target(state)) is not None:
            usage = self.runtime.usage
            if (state.operations >= self.options.max_operations or
                usage.elapsed >= self.options.max_seconds or
                usage.inspected_tokens >= self.options.max_inspected_tokens):
                for active in units.values():
                    if active.status == SearchStatus.ACTIVE:
                        self._stop(state, active, "resource_limit")
                break
            if (self.options.skeleton_selection and not skeleton_considered
                    and all(entry.rounds or entry.status != SearchStatus.ACTIVE
                            for entry in units.values())):
                reached = any(item.candidate.role in self.options.target_roles
                              and self.runtime.validate(item.candidate)
                              for entry in units.values() for item in entry.rankings.values())
                if reached:
                    skeleton_considered = True
                    state.operations += 1
                    self._select_skeleton(state)
                    continue
                # 首轮直接线索可能没有命中；等待真实文件到达，不提前耗掉唯一选择机会。
                usage.counts["skeleton_deferrals"] += 1
                self.recorder.record("skeleton_selection_deferred", round=state.round,
                                     reason="尚无真实源文件候选，继续原搜索")
            actions = self.strategy.propose_actions(state, unit)
            for gap in unit.gaps:
                self.recorder.record("gap_detected", unit.requirement.id, state.round,
                                     kind=gap.kind, target=gap.target,
                                     source=gap.source_candidate_id)
            decision = self.policy.decide(state, unit, actions)
            self.recorder.record("search_decided", unit.requirement.id, state.round,
                                 action=decision.action, reason=decision.reason,
                                 operators=[action.operator for action in decision.actions],
                                 action_ids=[action.action_id for action in decision.actions])
            state.operations += 1
            unit.last_round = state.round
            if decision.action == ControlAction.STOP:
                self._stop(state, unit, decision.reason)
                continue
            if decision.action == ControlAction.SWITCH:
                unit.strategy = decision.strategy or unit.strategy
                self.recorder.record("strategy_switched", unit.requirement.id, state.round,
                                     strategy=unit.strategy, reason=decision.reason)
                continue
            if decision.action != ControlAction.CONTINUE:
                raise RuntimeError("单路径引擎收到未支持的控制动作")
            state.round += 1
            unit.rounds += 1
            unit.last_round = state.round
            try:
                progress = self._perform_round(state, unit, decision.actions)
            except ResourceLimitReached:
                for active in units.values():
                    if active.status == SearchStatus.ACTIVE:
                        self._stop(state, active, "resource_limit")
                break
            unit.no_progress = 0 if progress else unit.no_progress + 1
            # 保留各需求曾进入决策前列的位置，防止后续局部排名抹掉已探索方向。
            for item in unit.ordered()[:self.options.entity_output_k]:
                key = item.candidate.location_id
                unit.decision_frontier[key] = max(unit.decision_frontier.get(key, 0.0), item.score)
            self.recorder.record("candidate_reranked", unit.requirement.id, state.round,
                                 ranking=[{"candidate_id": item.candidate.candidate_id,
                                           "score": item.score,
                                           "repair_score": item.repair_score,
                                           "requirement_support": item.requirement_support}
                                          for item in unit.ordered()[:10]])
            self.recorder.record("search_checkpoint", unit.requirement.id, state.round,
                                 inspected_tokens=usage.inspected_tokens,
                                 inspected_candidates=len(unit.inspected), progress=progress,
                                 no_progress=unit.no_progress)
        if self.options.skeleton_selection and not skeleton_considered:
            self.runtime.usage.counts["skeleton_skipped"] += 1
        logger.info("搜索完成：%s，%s 轮，%s 次控制操作", task.instance_id, state.round, state.operations)
        return state
