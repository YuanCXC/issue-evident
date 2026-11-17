"""本版控制单路径继续、切换与停止；动作价值和位置分数分离。"""

from contracts import ControlAction, ControlDecision, SearchAction
from infra.usage import lexical_words
from options import RuntimeOptions
from search.state import SearchState, SearchUnit

BASE_ACTION_VALUE = {"PathSearch": 0.95, "SymbolSearch": 0.85, "FTS": 0.48,
                     "EntitySearch": 0.80,
                     "Containment": 0.80, "Definition": 0.65, "Callee": 0.45,
                     "Caller": 0.38, "Reference": 0.35, "GuardSearch": 0.60,
                     "Import": 0.45}


class SearchPolicy:
    def __init__(self, options: RuntimeOptions):
        self.options = options

    def action_value(self, unit: SearchUnit, action: SearchAction) -> float:
        value = BASE_ACTION_VALUE.get(action.operator, 0.30)
        if action.source_candidate_id:
            source = next((item for item in unit.rankings.values()
                           if item.candidate.candidate_id == action.source_candidate_id), None)
            if source is None:
                return 0.0
            value *= max(0.25, source.score)
            if action.query and action.operator == "Definition":
                terms = lexical_words(unit.requirement.claim + " " + (unit.requirement.issue_evidence or ""))
                if not lexical_words(action.query) & terms:
                    value *= 0.5
        value /= 1 + 0.5 * unit.empty_operators[action.operator]
        return value

    def _admit_with_pending(self, unit: SearchUnit,
                            actions: list[SearchAction]) -> ControlDecision | None:
        """队非空时按配额放行一条检索动作；不放行时返回 None。

        三条守则，缺一不可：
        1. 配额为 0 表示保留旧行为（完全不放行），便于消融对照；
        2. 只放行达到 min_action_value 的动作，避免把低价值检索塞进每一轮；
        3. 已被尝试过的动作不再放行（engine 也会按 action_id 去重，这里提前挡掉，
           否则配额会被重复动作白白消耗）。
        """
        if self.options.retrieval_quota <= 0:
            return None
        if unit.retrieval_admitted >= self.options.retrieval_quota:
            return None
        candidates = []
        for index, action in enumerate(actions):
            if action.action_id in unit.attempted:
                continue
            value = self.action_value(unit, action)
            if value >= self.options.min_action_value:
                candidates.append((value, index, action))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[0], item[1]))
        best = candidates[0][2]
        unit.retrieval_admitted += 1
        return ControlDecision(ControlAction.CONTINUE,
                               "队非空时按配额补充检索：" + best.purpose, (best,))

    def decide(self, state: SearchState, unit: SearchUnit,
               actions: list[SearchAction]) -> ControlDecision:
        pending = unit.pending(self.options.output_min_score)
        if pending and pending[0].candidate.location_id in unit.skeleton_frontier:
            return ControlDecision(ControlAction.CONTINUE, "执行骨架联合选择分配的深读名额")
        if pending and self.options.control_mode == "lookahead":
            observed = {item.candidate_id for item in unit.candidates.values()
                        if item.location_id in unit.inspected}
            structural = [action for action in actions
                          if action.source_candidate_id in observed]
            if structural:
                best = max(structural, key=lambda action: self.action_value(unit, action))
                if self.action_value(unit, best) >= self.options.min_action_value:
                    return ControlDecision(ControlAction.CONTINUE,
                                           "先比较已读入口的下一步实现与现有待读候选", (best,))
        if pending:
            # 第94轮：队非空时旧逻辑无条件丢弃全部检索动作，导致 Containment 一类
            # 「把已到文件转成实体候选」的动作几乎永不执行（实测 4076 个动作中源为
            # FILE 的 Containment 仅 5 次）。这里改为按需求发放有界配额：配额未用尽
            # 且存在达到动作价值门槛的候选时，放行其中最优的一条。engine._perform_round
            # 在执行动作后仍会调用 _inspect，因此深读名额不被挤占，改变的只是
            # "本轮是否附带一次补充检索"，不是"检索优先于深读"。
            admitted = self._admit_with_pending(unit, actions)
            if admitted is not None:
                return admitted
            return ControlDecision(ControlAction.CONTINUE, "检查仍有定位价值的未访问候选")
        if self.options.gap_mode == "targeted" and unit.gaps:
            ordered_ids = {gap.action.action_id for gap in unit.gaps}
            candidates = [action for action in actions
                          if action.action_id in ordered_ids and self.action_value(unit, action) > 0]
            if candidates:
                gap = next(item for item in unit.gaps
                           if item.action.action_id == candidates[0].action_id)
                return ControlDecision(ControlAction.CONTINUE,
                                       "证据缺口：" + gap.kind, (candidates[0],))
        scored = [(self.action_value(unit, action), index, action) for index, action in enumerate(actions)]
        scored.sort(key=lambda item: (-item[0], item[1]))
        useful = [item for item in scored if item[0] >= self.options.min_action_value]
        if useful:
            best = useful[0][2]
            if best.strategy != unit.strategy:
                return ControlDecision(ControlAction.SWITCH, "当前事实支持不同搜索组织方式",
                                       strategy=best.strategy)
            if best.operator == "EntitySearch" and self.options.fact_search != "off":
                operator = "FactEntitySearch" if self.options.fact_search == "entity" else "FactSpanSearch"
                alternative = next((action for action in actions if action.operator == operator
                                    and action.query == best.query), None)
                if alternative is not None:
                    return ControlDecision(ControlAction.CONTINUE,
                                           "共同获取正文与事实入口，再按真实代码选择读码位置",
                                           (best, alternative))
            return ControlDecision(ControlAction.CONTINUE, best.purpose, (best,))
        # 第78轮 RCSC-F：连续停滞且没有达到门槛的动作时，给已读入口的结构动作一次局部机会。
        if unit.no_progress >= 1 and self.options.control_mode == "single_path":
            structural = [item for item in scored if item[2].source_candidate_id and item[0] > 0]
            if structural:
                return ControlDecision(ControlAction.CONTINUE,
                                       "停滞时尝试已读入口的结构扩展", (structural[0][2],))
        deferred = any(key not in unit.inspected for key in unit.candidates)
        reason = "no_useful_alternative" if actions or deferred else "actions_exhausted"
        return ControlDecision(ControlAction.STOP, reason)
