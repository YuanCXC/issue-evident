"""公开入口，负责准备输入、连接引擎及组织三级结果。"""

from collections.abc import Mapping
import logging
from pathlib import Path
from typing import Any
from contracts import LocalizationResult, Requirement, Task
from infra.api import ApiSettings, ApiTransport, ModelAPI
from infra.models import ModelRunner
from infra.trace import TraceRecorder
from infra.usage import UsageLedger
from inspection.selector import SemanticSelector
from options import RuntimeOptions
from ranking.ranker import CandidateRanker
from ranking.scorer import DiscriminativeScorer, RuleScorer
from repository.runtime import RepositoryRuntime
from requirements import RequirementProvider
from result import ResultBuilder
from search.engine import SearchEngine
from search.state import SearchState

logger = logging.getLogger(__name__)


class LocalizationFailure(RuntimeError):
    def __init__(self, message: str, usage: dict[str, Any], trace_reference: str | None):
        super().__init__(message)
        self.usage, self.trace_reference = usage, trace_reference


class Localizer:
    def __init__(self, repository: RepositoryRuntime, options: RuntimeOptions | None = None,
                 trace_directory: Path | None = None,
                 api_settings: ApiSettings | None = None,
                 api_transport: ApiTransport | None = None):
        self.repository = repository
        self.options = options if options is not None else RuntimeOptions()
        self.trace_directory = trace_directory
        self.api_settings, self.api_transport = api_settings, api_transport
        if (self.options.scorer_mode == "discriminative" or self.options.feedback_mode != "off"
                or self.options.skeleton_selection):
            if self.api_settings is None:
                self.api_settings = ApiSettings.from_env(Path.cwd() / ".env")
        if self.options.scorer_mode == "discriminative":
            self.api_settings.model("discriminative")
        self.last_trace = ()

    def model_metadata(self) -> dict[str, Any]:
        if (self.options.scorer_mode == "rule" and self.options.feedback_mode == "off"
                and not self.options.skeleton_selection):
            return {"scorer": RuleScorer.model_id, "transport": "none"}
        scorer = self.api_settings.model_id("discriminative") if self.options.scorer_mode != "rule" else RuleScorer.model_id
        return {"scorer": scorer,
                **self.api_settings.metadata()}

    def _result(self, state: SearchState, usage: UsageLedger,
                reference: str | None) -> LocalizationResult:
        ranked = [item for unit in state.units.values() for item in unit.ordered()
                  if item.candidate.location_id in unit.inspected
                  or item.candidate.location_id in state.semantic_priorities]
        evidence = [entry for unit in state.units.values() for entry in unit.evidence.values()]
        return ResultBuilder(self.options).build(
            state.task, ranked, evidence,
            {key: str(unit.status) for key, unit in state.units.items()},
            {key: unit.stop_reason or "actions_exhausted" for key, unit in state.units.items()},
            usage.summary(), state.round, reference, priorities=state.semantic_priorities)

    def _review(self, engine: SearchEngine, state: SearchState) -> None:
        """保留搜索与终端决策的边界，研究对照可复用已完成搜索而不重做检索。"""
        engine.review(state)

    def _create_engine(self, runtime, ranker, recorder, selector):
        """让隔离研究复用同一输入、预算及账本，默认仍组装原搜索引擎。"""
        return SearchEngine(runtime, self.options, ranker, recorder, selector)

    def localize(self, task: Task | Mapping[str, Any]) -> LocalizationResult:
        task = task if isinstance(task, Task) else Task.from_mapping(task)
        usage = UsageLedger()
        usage.counts["agent_interaction_rounds"] = 0
        recorder = TraceRecorder(task.instance_id, self.trace_directory)
        reference = str(recorder.path.resolve()) if recorder.path is not None else None
        runtime = None
        try:
            with usage.measure("input_preparation"):
                if self.options.requirement_mode == "whole":
                    requirements = (Requirement("R0", task.problem_statement),)
                else:
                    requirements = RequirementProvider().resolve(task)
                runtime = self.repository.bind(task.repo, task.base_commit, usage)
            runtime.configure_deadline(self.options.max_seconds)
            scorer = None
            api = None
            if self.api_settings is not None:
                api = ModelAPI(self.api_settings, ModelRunner(
                    usage, runtime.cache, allow_generation=(self.options.feedback_mode != "off"
                                                           or self.options.skeleton_selection)), self.api_transport)
            if self.options.scorer_mode == "discriminative":
                scorer = DiscriminativeScorer(api)
            ranker = CandidateRanker(usage, runtime.cache, scorer, self.options.score_cache_mode)
            selector = SemanticSelector(api, recorder, max_tokens=self.options.max_output_tokens) if (
                self.options.feedback_mode != "off" or self.options.skeleton_selection) else None
            engine = self._create_engine(runtime, ranker, recorder, selector)
            state = engine.run(task, requirements)
            usage.counts["search_operations"] = state.operations
            if selector is not None and self.options.feedback_mode != "off":
                baseline = self._result(state, usage, reference)
                recorder.record("semantic_feedback_baseline", round=state.round, result=baseline.to_dict())
                self._review(engine, state)
            result = self._result(state, usage, reference)
            recorder.record("result_finalized", round=state.round,
                            files=len(result.files), entities=len(result.entities), spans=len(result.spans),
                            usage=result.usage)
            logger.info("定位完成：%s，文件 %s，实体 %s，区间 %s", task.instance_id,
                        len(result.files), len(result.entities), len(result.spans))
            return result
        except Exception as error:
            recorder.record("runtime_failure", error_type=type(error).__name__, error=str(error),
                            usage=usage.summary())
            raise LocalizationFailure(f"任务定位失败：{task.instance_id}，{error}",
                                      usage.summary(), reference) from error
        finally:
            if runtime is not None:
                runtime.clear_deadline()
            self.last_trace = tuple(recorder.events)
            recorder.close()
