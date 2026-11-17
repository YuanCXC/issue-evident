"""规则参考评分与统一 API 的判别式批量评分。"""

import math
import json
from infra.api import ModelAPI
from ranking.features import CandidateFeatures, meaningful_words, weighted_words


class RuleScorer:
    model_id = "rule-continuous-v2"

    @staticmethod
    def query(feature: CandidateFeatures) -> str:
        return feature.issue

    @staticmethod
    def _overlap(query: str, feature: CandidateFeatures) -> float:
        weights = weighted_words(query)
        if not weights:
            return 0.0
        names = meaningful_words(feature.path + " " + feature.symbol)
        body = meaningful_words(feature.code)
        total = sum(weights.values())
        name = sum(weight for word, weight in weights.items() if word in names)
        covered = sum(weight for word, weight in weights.items() if word in names or word in body)
        # 这是可复现参考分数，不把词面支持冒充已校准概率。
        raw = (0.65 * covered + 0.35 * name) / max(1.0, math.sqrt(total))
        # 连续压缩保留高匹配候选之间的差异，避免截断后退化为路径字典序。
        return raw / (1.0 + raw)

    def repair_batch(self, features: list[CandidateFeatures]) -> list[float]:
        return [self._overlap(item.issue, item) for item in features]

    def support(self, feature: CandidateFeatures) -> float:
        return self._overlap(feature.requirement, feature)


class DiscriminativeScorer:
    def __init__(self, api: ModelAPI):
        self.api = api
        self.model_id = api.settings.model_id("discriminative")
        self.support_scorer = RuleScorer()

    @staticmethod
    def query(feature: CandidateFeatures) -> str:
        # 已标注需求提供语义焦点，Issue 标题保留背景；不额外生成或翻译需求。
        return "\n".join((feature.issue.partition("\n")[0].strip(), feature.requirement.strip())).strip()

    def repair_batch(self, features: list[CandidateFeatures]) -> list[float]:
        if not features:
            return []
        issue = features[0].issue
        requirement = features[0].requirement
        if any(feature.issue != issue or feature.requirement != requirement or not feature.code for feature in features):
            raise ValueError("API 重排必须使用同一 Issue／需求且仅包含已读取源码的候选")
        documents = [json.dumps({name: value for name, value in feature.repair_input().items() if name != "issue"},
                                ensure_ascii=False, sort_keys=True) for feature in features]
        response = self.api.rerank(self.query(features[0]), documents)
        return [float(value) for value in response.value]

    def support(self, feature: CandidateFeatures) -> float:
        return self.support_scorer.support(feature)
