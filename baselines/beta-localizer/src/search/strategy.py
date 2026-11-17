"""搜索提案来自当前线索和已检查事实，需求类型不参与路由。"""

from contracts import CandidateKind, CueKind, EntityKind, SearchAction
from infra.usage import lexical_words
from options import RuntimeOptions
from retrieval.cues import query_terms
from search.gaps import GapDetector
from search.relations import open_cues
from search.state import SearchState, SearchUnit


class SearchStrategy:
    def __init__(self, options: RuntimeOptions):
        self.options = options
        self.gap_detector = GapDetector(options)

    def propose_actions(self, state: SearchState, unit: SearchUnit) -> list[SearchAction]:
        gaps = self.gap_detector.detect(unit) if self.options.gap_mode == "targeted" else []
        unit.gaps = gaps
        actions = [gap.action for gap in gaps]
        limit = self.options.recall_limit
        for cue in unit.cues:
            if cue.source_candidate_id:
                continue
            operator = "PathSearch" if cue.kind == CueKind.PATH else (
                "SymbolSearch" if cue.kind in (CueKind.SYMBOL, CueKind.IDENTIFIER) else "FTS")
            actions.append(SearchAction(operator, cue.value, cue=cue,
                                        purpose="查找需求中的直接入口", limit=limit))
        query = unit.requirement.claim + " " + (unit.requirement.issue_evidence or "")
        if self.options.entity_search and self.options.query_mode == "single":
            actions.append(SearchAction("EntitySearch", query,
                                        purpose="直接检索与需求相关的实体实现", limit=limit))
            if self.options.fact_search != "off":
                operator = "FactEntitySearch" if self.options.fact_search == "entity" else "FactSpanSearch"
                actions.append(SearchAction(operator, query,
                                            purpose="由短程序事实补充正文难以区分的实现位置",
                                            limit=limit))
        if self.options.query_mode == "multi":
            # 多查询臂：每轮只发一条查询，依次轮换需求表述、原文证据与 Issue 词面；
            # 候选在同一重排池融合。与单查询臂相同的每轮预算，不并发双查询。
            variants = [("需求表述", unit.requirement.claim)]
            if unit.requirement.issue_evidence:
                variants.append(("原文证据", unit.requirement.issue_evidence))
            gap = next(iter(open_cues(unit.relations)), None) if (
                self.options.gap_mode in ("guided_query", "guided_full")) else None
            if gap is not None:
                kind, value = gap
                operator = ("PathSearch" if kind == CueKind.PATH.value else
                            "SymbolSearch" if kind == CueKind.SYMBOL.value else "EntitySearch")
                actions.append(SearchAction(operator, value,
                                            purpose="缺口查询：未解决的具体线索",
                                            strategy="gap_query", limit=limit))
            if gap is None or self.options.gap_mode != "guided_query":
                issue_terms = query_terms(state.task.problem_statement, limit=8)
                if issue_terms:
                    variants.append(("Issue 词面", " ".join(issue_terms)))
            for purpose, text in variants:
                if text and text != query:
                    actions.append(SearchAction("EntitySearch", text,
                                                purpose="多查询：" + purpose,
                                                strategy="multi_query", limit=limit))
        terms = lexical_words(query)
        ordered = unit.ordered()
        ranked_sources = {item.candidate.location_id: item for item in ordered[:4]}
        # 第63轮：已召回但排在整体前 4 名之外的文件从不触发 Containment，于是文件里的
        # 实体永远不会成为候选。全 Lite 300 的 83 个「未生成」Gold 函数位置里有 47 个
        # 就是这种情况（同一条路径上只有 3–5 个实体候选），离线复算表明其中 44 个只要
        # 对该文件发一次展开就落在前 30 名内。这里给文件候选单独留两个名额；新候选在
        # 被预览前只走规则评分，不增加重排请求。
        ranked_sources.update((item.candidate.location_id, item) for item in
                              [entry for entry in ordered
                               if entry.candidate.kind == CandidateKind.FILE][:2])
        # 两个对照共用实际已读入口，待检查候选不能把已有事实挤出动作空间。
        if self.options.control_mode != "single_path":
            inspected = [item for item in ordered
                         if item.candidate.location_id in unit.inspected
                         and item.candidate.kind == CandidateKind.ENTITY]
            ranked_sources.update((item.candidate.location_id, item) for item in inspected[:4])
        for ranked in ranked_sources.values():
            source = ranked.candidate
            if source.kind == CandidateKind.FILE or source.entity_kind == EntityKind.CLASS:
                actions.append(SearchAction("Containment", query, source.candidate_id,
                                            purpose="从命中文件选择实际实现实体",
                                            strategy="implementation", limit=limit))
                continue
            if source.location_id not in unit.inspected or ranked.score < self.options.output_min_score:
                continue
            facts = unit.facts.get(source.location_id, ())
            calls = [fact for fact in facts if fact.kind == "call" and fact.target]
            relevant_calls = [fact for fact in calls if lexical_words(fact.text) & terms]
            for fact in relevant_calls[:3]:
                actions.append(SearchAction("Definition", fact.target, source.candidate_id,
                                            purpose="解析已观察到的相关调用实现",
                                            strategy="structure", limit=limit))
            if source.callable and relevant_calls:
                actions.append(SearchAction("Callee", source_candidate_id=source.candidate_id,
                                            purpose="沿相关 callable 的调用边界扩展",
                                            strategy="structure", limit=limit))
            if source.callable and ranked.requirement_support < 0.45:
                actions.append(SearchAction("Caller", source_candidate_id=source.candidate_id,
                                            purpose="检查低支持实现的调用入口",
                                            strategy="structure", limit=limit))
            if any(fact.kind in ("assignment", "parameter") and lexical_words(fact.target) & terms
                   for fact in facts) and source.symbol:
                actions.append(SearchAction("Reference", source_candidate_id=source.candidate_id,
                                            purpose="检查当前实现的引用和使用位置",
                                            strategy="structure", limit=limit))
            if any(cue.kind == CueKind.EXCEPTION for cue in unit.cues):
                actions.append(SearchAction("GuardSearch", query, source.candidate_id,
                                            purpose="细化异常或条件的真实代码区间",
                                            strategy="constraint", limit=limit))
            if source.role.value != "SOURCE" and source.symbol:
                actions.append(SearchAction("SymbolSearch", source.symbol,
                                            purpose="由制品中的符号寻找源码实现",
                                            strategy="bridge", limit=limit))
                actions.append(SearchAction("Import", source_candidate_id=source.candidate_id,
                                            purpose="沿真实导入连接制品和源码",
                                            strategy="bridge", limit=limit))
        fallback = ([item for item in ordered
                     if item.candidate.location_id in unit.inspected
                     and item.candidate.callable and item.candidate.symbol
                     and item.candidate.location_id not in ranked_sources][:2]
                    if unit.no_progress >= 1 else [])
        for ranked in fallback:
            source = ranked.candidate
            facts = unit.facts.get(source.location_id, ())
            calls = [fact for fact in facts if fact.kind == "call" and fact.target]
            relevant = [fact for fact in calls if lexical_words(fact.text) & terms]
            for fact in relevant[:2]:
                actions.append(SearchAction("Definition", fact.target, source.candidate_id,
                                            purpose="停滞时解析已读调用的实现",
                                            strategy="structure", limit=limit))
            if relevant:
                actions.append(SearchAction("Callee", source_candidate_id=source.candidate_id,
                                            purpose="停滞时沿已读调用边界扩展",
                                            strategy="structure", limit=limit))
            if ranked.requirement_support < 0.45:
                actions.append(SearchAction("Caller", source_candidate_id=source.candidate_id,
                                            purpose="停滞时检查低支持实现的调用入口",
                                            strategy="structure", limit=limit))
            if any(fact.kind in ("assignment", "parameter") and lexical_words(fact.target) & terms
                   for fact in facts):
                actions.append(SearchAction("Reference", source_candidate_id=source.candidate_id,
                                            purpose="停滞时检查当前实现的引用",
                                            strategy="structure", limit=limit))
        unique = {action.action_id: action for action in actions if action.action_id not in unit.attempted}
        return list(unique.values())
