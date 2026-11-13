"""多轮流程：1 次拆分 + N 轮判断。**实验性，非默认。**

## 与单轮的唯一差别

单轮读 read_budget 个函数体后判一次；多轮读 rounds x per_round 个、判 rounds 次，
每轮之间证据状态会影响下一轮读谁。

## 为什么仍是实验性

多轮证据累积**没有被证明端到端优于单轮**。R3 / R5 系列只在零调用与桩测试上
验证过机制能跑通，没有真模型的全量对照。故 registry 标为 experimental，
默认 feedback=none。

调用数 1 + rounds（默认 5 次）**单独计费**，不得与单轮的 2 次混算——
混算会让「每 token 收益」这类指标失去意义。
"""
from __future__ import annotations

from typing import Dict

from ..config.settings import Settings
from ..evidence.actions import ACTIONS, ActionEngine
from ..evidence.state import EvidenceState
from ..reasoning.judge import build_blocks, judge as judge_call
from ..reasoning.plan import plan as plan_call
from ..selection.candidates import build_candidates


def run_multi_round(world, reader, client, issue_text: str,
                    function_order, file_ranking,
                    settings: Settings, trace=None) -> Dict:
    """执行多轮流程。返回与单轮同构的报告（便于横向比较）。"""
    s = settings
    rep: Dict = {"mode": "multi_round",
                 "rounds": s.read.rounds, "per_round": s.read.per_round,
                 "arm_settings": s.to_dict() if hasattr(s, "to_dict") else {}}

    plan_c = build_candidates(function_order, file_ranking,
                              settings=s.candidate,
                              window_method=s.window_method,
                              read_order=s.read_order,
                              exclude_tests=s.exclude_tests,
                              read_budget=s.read.reads)
    rep["candidate_stats"] = plan_c.stats

    if client is None:
        keys = [f.key() for f in plan_c.ordered[:s.output.top_k]]
        rep.update({"plan_ok": None, "judge_ok": None, "gen_calls": 0,
                    "pred": [list(k) for k in keys], "mode": "zero_call"})
        return rep

    st = EvidenceState([], link_mode=s.evidence.link_mode,
                       w_support=s.evidence.w_support,
                       w_unresolved_linked=s.evidence.w_unresolved_linked,
                       w_counter=s.evidence.w_counter, w_s0=s.evidence.w_s0)
    eng = ActionEngine(st,
                       reader=lambda p, q: reader.read_function(p, q, s.read.body_max_lines),
                       siblings_of=lambda p, q: reader.world.containment(p, q)["siblings"],
                       link_mode=s.evidence.link_mode,
                       expand_per_route=s.evidence.expand_per_route,
                       max_expand_cids=s.evidence.max_expand_cids,
                       max_expand_added=s.evidence.max_expand_added,
                       enable=ACTIONS)
    eng.add_many(plan_c.ordered)
    for f in plan_c.pool_floor:
        eng.add(f.path, f.qname, f.s0_rank)

    pres, pinfo = plan_call(client, issue_text, plan_c.ordered,
                            max_symbols=s.candidate.desc_max_symbols,
                            sig_of=reader.signature_of,
                            cls_of=reader.world.containment,
                            max_tokens=s.model.max_tokens_plan)
    rep.update({"plan_info": pinfo, "plan_ok": pres.ok,
                "n_constraints": len(pres.constraints)})
    if not pres.ok:
        keys = [f.key() for f in plan_c.ordered[:s.output.top_k]]
        rep.update({"judge_ok": None, "gen_calls": 1, "fallback": "bm25_order",
                    "pred": [list(k) for k in keys]})
        return rep

    st.cons = {c.cid: c for c in pres.constraints}
    st.corder = [c.cid for c in pres.constraints]
    for k in list(eng.cands):
        eng.add(k[0], k[1], eng.st.funcs[k].s0_rank)

    start_key = None
    if pres.start_index is not None and pres.start_index < len(plan_c.ordered):
        start_key = plan_c.ordered[pres.start_index].key()
    if start_key is None or start_key not in eng.cands:
        start_key = min(eng.cands, key=lambda k: eng.st.funcs[k].s0_rank) if eng.cands else None
    eng.current = start_key

    rounds_log = []
    n_judge_fail = 0
    for r in range(1, s.read.rounds + 1):
        st.certify()
        before = len(eng.read_keys)
        if not eng.read_keys and eng.current:
            eng.read_now(eng.current)
        while len(eng.read_keys) - before < s.read.per_round:
            rec = eng.step("multi_round")
            if rec is None:
                break
            rec["seq"] = len(eng.log) + 1
            rec["round"] = r
            eng.log.append(rec)
            if eng.current and eng.current not in eng.read_keys:
                eng.read_now(eng.current)
        new_keys = [k for k in eng.read_seq[before:]]

        blocks, fmap = build_blocks(
            lambda p, q: eng.cands[(p, q)].body_raw if (p, q) in eng.cands else "",
            [eng.cands[k] for k in new_keys if k in eng.cands],
            max_lines=s.read.body_max_lines)
        if not blocks:
            rounds_log.append({"round": r, "n_read": 0, "stalled": True})
            continue
        jres, jinfo = judge_call(client, issue_text, pres.constraints, blocks, fmap,
                                hypothesis=pres.hypothesis,
                                max_tokens=s.model.max_tokens_judge)
        n_inst = 0
        for j in jres.judgments:
            p, q = j["func"]
            body = eng.cands[(p, q)].body_raw if (p, q) in eng.cands else ""
            if st.install(p, q, j["cid"], j["verdict"], j["evidence"], body):
                n_inst += 1
        if not jres.judgments:
            n_judge_fail += 1
        rounds_log.append({"round": r, "n_read": len(new_keys),
                           "n_judgments": len(jres.judgments),
                           "n_installed": n_inst,
                           "unresolved": len(st.unresolved())})

    st.certify()
    ranked = st.rank(list(eng.cands))[:s.output.top_k]
    rep.update({
        "gen_calls": 1 + s.read.rounds,
        "judge_ok": (n_judge_fail < s.read.rounds),
        "rounds_log": rounds_log,
        "state_stats": st.stats(),
        "engine_report": eng.finish_report(),
        "pred": [list(k) for k in ranked],
    })
    return rep
