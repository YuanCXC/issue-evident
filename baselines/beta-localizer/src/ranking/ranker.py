"""独立需求评分，重复来源不提高位置分数。"""

from collections.abc import Mapping, Sequence
from contracts import Candidate, CodeView, RankedCandidate, Requirement, Task, identity
from infra.cache import MemoryCache
from infra.usage import UsageLedger
from ranking.features import features_for
from ranking.scorer import DiscriminativeScorer, RuleScorer

class CandidateRanker:
    def __init__(self, usage: UsageLedger, cache: MemoryCache,
                 scorer: RuleScorer | DiscriminativeScorer | None = None,
                 score_cache_mode: str = "shared"):
        if score_cache_mode not in ("shared", "isolated"):
            raise ValueError("评分缓存模式必须是 shared 或 isolated")
        self.usage, self.cache = usage, cache
        # 索引和源码的大量写入不能驱逐当前任务仍会使用的评分；缓存键与容量不变。
        self.score_cache = cache if score_cache_mode == "shared" else MemoryCache(cache.capacity)
        self.scorer = scorer if scorer is not None else RuleScorer()
        self.metadata_scorer = RuleScorer()

    def rank(self, task: Task, requirement: Requirement, candidates: Sequence[Candidate],
             views: Mapping[str, tuple[CodeView, ...]]) -> list[RankedCandidate]:
        features = [features_for(task, requirement, item, views.get(item.location_id, ()))
                    for item in candidates]
        repairs: list[float | None] = []
        keys = []
        missing = []
        selected_scorers = []
        for index, feature in enumerate(features):
            selected_scorer = self.scorer if feature.code else self.metadata_scorer
            selected_scorers.append(selected_scorer)
            key = identity(selected_scorer.model_id, selected_scorer.query(feature),
                           feature.repair_input(), feature.view_identity)
            score = self.score_cache.get("repair_score", key)
            self.usage.counts["repair_score_cache_misses" if score is None else "repair_score_cache_hits"] += 1
            repairs.append(score)
            keys.append(key)
            if score is None:
                missing.append(index)
        if missing:
            for selected_scorer in (self.metadata_scorer, self.scorer):
                subset = [index for index in missing if selected_scorers[index] is selected_scorer]
                if not subset:
                    continue
                scores = selected_scorer.repair_batch([features[index] for index in subset])
                for index, score in zip(subset, scores, strict=True):
                    repairs[index] = score
                    self.score_cache.put("repair_score", keys[index], score)
            self.usage.counts["scored_repair_samples"] += len(missing)
        result = []
        for index, candidate in enumerate(candidates):
            feature = features[index]
            support_key = identity(self.scorer.model_id, feature.requirement, feature.path,
                                   feature.symbol, feature.kind, feature.code, feature.view_identity)
            support = self.score_cache.get("requirement_support", support_key)
            self.usage.counts["support_score_cache_misses" if support is None else "support_score_cache_hits"] += 1
            if support is None:
                support = self.scorer.support(feature)
                self.score_cache.put("requirement_support", support_key, support)
                self.usage.counts["scored_support_samples"] += 1
            # 同一位置的最佳来源排名参与融合，追加重复查询不会增加奖励。
            retrieval = max((1.0 / max(1, p.operator_rank or 1) for p in candidate.provenance), default=0.0)
            repair = float(repairs[index])
            score = 0.65 * repair + 0.25 * support + 0.10 * retrieval
            result.append(RankedCandidate(candidate, score, repair, support))
        result.sort(key=lambda item: (-item.score, item.candidate.path,
                                     item.candidate.start_line or 0, item.candidate.kind))
        return result
