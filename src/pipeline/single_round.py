"""单轮流程：1 次拆分 + 1 次判断。

## 完整步骤（与已验证的流程逐步对应）

  1. 建索引：文件层四路 RRF + 全仓函数序
  2. 候选构造：窗口 + 读序 + 剔测试 -> 有序候选
  3. 并入 pool_floor（候选宇宙下限）
  4. 第 1 次模型调用：拆约束 + 选起点
  5. 读起点函数体
  6. 五动作驱动读，直到读满 read_budget
  7. 不够则按候选序兜底补齐（记 read_fallback_n）
  8. 第 2 次模型调用：逐 (函数, 约束) 判责任 + 逐字证据
  9. 闸门：证据逐字核对，不过关当场撤销
 10. 程序化排序取前 output_budget 个

## 两处必须如实记录的失败

  plan_ok   = False  模型没拆出任何有效约束 -> 退回 BM25 序
  judge_ok  = False  模型输出无法映射到任何 (函数, 约束) 对 -> 该题无效

后者不是「模型判了 unknown」，是**测量失败**。早期实现把它置 True，
导致 n_judged=0 被当成「模型在该位置没判出」，把工具失败伪装成模型行为，
已经错过三次。现在一律判 False，上层据此把该题标为无效、不进分母。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..config.settings import Settings
from ..evidence.actions import ACTIONS, ActionEngine
from ..evidence.state import CERTIFIED, EvidenceState
from ..evidence.linking import LINK_MODE_NAME_ONLY
from ..reasoning.judge import build_blocks, judge as judge_call
from ..reasoning.plan import plan as plan_call
from ..selection.candidates import build_candidates
from ..selection.read_order import build_order


def _account(ledger, info: dict) -> None:
    """把一次模型调用的用量记进账本。

    **必须在 pipeline 里记，不能只靠 client 自己记**：桩 client 与回放
    都不经过 client 的记账路径，只记在 client 里会让「用了桩的实验」
    显示零成本——那正好是最需要看成本的时候。

    同时记 gen_calls：一次 plan/judge 调用就是一次生成式调用，
    不论走真 HTTP 还是桩。
    """
    usage = (info or {}).get("usage") or {}
    if hasattr(usage, "as_dict"):
        usage = usage.as_dict()
    ledger.add(gen_calls=1,
               gen_prompt_tokens=int(usage.get("prompt_tokens") or 0),
               gen_output_tokens=int(usage.get("completion_tokens") or 0))


def _usage_dict(info: dict) -> dict:
    """把 CallUsage 对象换成可 JSON 序列化的 dict（回报用）。"""
    u = (info or {}).get("usage") or {}
    if hasattr(u, "as_dict"):
        u = u.as_dict()
    out = dict(info or {})
    out["usage"] = u
    return out


def _constraint_dict(c) -> dict:
    """一条约束的完整原文（供离线重放 plan / judge）。"""
    return {"cid": c.cid, "trigger": c.trigger, "actual": c.actual,
            "expected": c.expected, "anchors": list(c.anchors),
            "source_span": c.source_span}


def _funcstate_dict(fs) -> dict:
    """一个候选函数的状态 + 读到的函数体原文（供离线重放闸门/排序）。"""
    return {"path": fs.path, "qname": fs.qname, "s0_rank": fs.s0_rank,
            "status": fs.status, "read": fs.read, "judged": fs.judged,
            "linked": sorted(fs.linked), "weak_linked": sorted(fs.weak_linked),
            "body_raw": fs.body_raw,
            "claims": [{"cid": cl.get("cid"), "verdict": cl.get("verdict"),
                        "evidence": cl.get("evidence")} for cl in fs.claims]}


def _interim_new() -> dict:
    """int2 schema 的全中间数据容器。只观察、不改变任何算法路径。"""
    return {"schema_version": "int2", "constraints": [], "plan_raw": {},
            "start_symbol": "", "start_index": None, "relation": "",
            "hypothesis": "", "candidate_keys": [], "window_files": [],
            "check_plan": [], "pool_floor_keys": [], "judgments": [],
            "judge_raw": {}, "judge_rejected": [], "engine_log": [],
            "func_states": [], "retracted": [], "downgraded": []}


def run_single_round(world, reader, client, issue_text: str,
                     function_order, file_ranking,
                     settings: Settings,
                     trace=None) -> Dict:
    """执行单轮流程。返回完整报告（含预测、成本、状态、动作流水）。

    world        world.WorldAccess
    reader       world.SourceReader
    client       reasoning.LLMClient（可为 None：零调用模式，直接返回候选序）
    """
    s = settings
    rep: Dict = {"arm_settings": s.to_dict() if hasattr(s, "to_dict") else {}}
    _im = _interim_new()
    rep["_interim"] = _im

    # ---------- 2. 候选构造 ----------
    plan_c = build_candidates(function_order, file_ranking,
                              settings=s.candidate,
                              window_method=s.window_method,
                              read_order=s.read_order,
                              exclude_tests=s.exclude_tests,
                              read_budget=s.read.reads)
    rep["candidate_stats"] = plan_c.stats
    _im["window_files"] = list(plan_c.window_files)
    _im["check_plan"] = [list(f.key()) for f in plan_c.check_plan]
    _im["candidate_keys"] = [list(f.key()) for f in plan_c.ordered]
    _im["pool_floor_keys"] = [list(f.key()) for f in plan_c.pool_floor]
    if trace is not None:
        trace.record_step("selection", "build_candidates", **plan_c.stats)

    # ---------- 零调用模式 ----------
    if client is None:
        keys = [f.key() for f in plan_c.ordered[:s.output.top_k]]
        _im["window_files"] = list(plan_c.window_files)
        _im["check_plan"] = [list(f.key()) for f in plan_c.check_plan]
        _im["candidate_keys"] = [list(f.key()) for f in plan_c.ordered]
        _im["pool_floor_keys"] = [list(f.key()) for f in plan_c.pool_floor]
        rep.update({"plan_ok": None, "judge_ok": None,
                    "gen_calls": 0, "pred": [list(k) for k in keys],
                    "mode": "zero_call"})
        return rep

    # ---------- 3-4. 第 1 次调用 ----------
    st = EvidenceState([], link_mode=s.evidence.link_mode,
                       w_support=s.evidence.w_support,
                       w_unresolved_linked=s.evidence.w_unresolved_linked,
                       w_counter=s.evidence.w_counter,
                       w_s0=s.evidence.w_s0)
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
    _account(world.ledger, pinfo)
    rep["plan_info"] = _usage_dict(pinfo)
    rep["plan_ok"] = pres.ok
    rep["n_constraints"] = len(pres.constraints)
    rep["anchor_rejected"] = pres.rejected[:12]
    _im["constraints"] = [_constraint_dict(c) for c in pres.constraints]
    _im["plan_raw"] = pres.raw or {}
    _im["start_symbol"] = pres.start_symbol
    _im["start_index"] = pres.start_index
    _im["relation"] = pres.relation
    _im["hypothesis"] = pres.hypothesis
    if trace is not None:
        trace.record_call("call1", pinfo["prompt_chars"],
                          (pinfo.get("usage") or {}).__dict__
                          if hasattr(pinfo.get("usage"), "__dict__") else {})

    if not pres.ok:
        keys = [f.key() for f in plan_c.ordered[:s.output.top_k]]
        _im["engine_log"] = list(eng.log)
        _im["func_states"] = [_funcstate_dict(eng.st.funcs[k]) for k in eng.cands]
        rep.update({"judge_ok": None, "gen_calls": 1, "fallback": "bm25_order",
                    "pred": [list(k) for k in keys]})
        return rep

    st.cons = {c.cid: c for c in pres.constraints}
    st.corder = [c.cid for c in pres.constraints]
    for k in list(st.funcs):
        eng.st.funcs[k].linked.clear()
    for k in list(eng.cands):
        eng.add(k[0], k[1], eng.st.funcs[k].s0_rank)

    # ---------- 5. 起点 ----------
    start_key: Optional[tuple] = None
    if pres.start_index is not None and pres.start_index < len(plan_c.ordered):
        f = plan_c.ordered[pres.start_index]
        start_key = f.key()
    if start_key is None or start_key not in eng.cands:
        start_key = min(eng.cands, key=lambda k: eng.st.funcs[k].s0_rank) if eng.cands else None
    eng.current = start_key

    # ---------- 6-7. 读到预算 ----------
    if start_key is not None:
        eng.read_now(start_key)
    if eng.enable:
        eng.run("pre_judge", max_reads=max(0, s.read.reads - 1))
    before_fill = len(eng.read_keys)
    if len(eng.read_keys) < s.read.reads:
        order = ([start_key] if start_key else []) + [k for k in eng.cands
                                                      if k != start_key]
        for k in order:
            if len(eng.read_keys) >= s.read.reads:
                break
            eng.read_now(k)
    read_keys = list(eng.read_seq)
    rep["read_fallback_n"] = len(eng.read_keys) - before_fill
    rep["read_keys"] = [list(k) for k in read_keys]

    # ---------- 8-9. 第 2 次调用 + 闸门 ----------
    read_records = [eng.cands[k] for k in read_keys if k in eng.cands]
    blocks, fmap = build_blocks(
        lambda p, q: eng.cands[(p, q)].body_raw if (p, q) in eng.cands else "",
        read_records, max_lines=s.read.body_max_lines)
    jres, jinfo = judge_call(client, issue_text, pres.constraints, blocks, fmap,
                            hypothesis=pres.hypothesis,
                            max_tokens=s.model.max_tokens_judge)
    _account(world.ledger, jinfo)
    rep["judge_info"] = _usage_dict(jinfo)
    rep["n_judgments"] = len(jres.judgments)
    rep["judge_rejected"] = jres.rejected[:12]
    rep["judge_ok"] = bool(jres.judgments)
    _im["judgments"] = [{"func": list(j["func"]), "cid": j["cid"],
                          "verdict": j["verdict"], "raw_verdict": j.get("raw_verdict"),
                          "evidence": j.get("evidence")} for j in jres.judgments]
    _im["judge_rejected"] = list(jres.rejected)
    _im["judge_raw"] = jres.raw or {}
    if trace is not None:
        trace.record_call("call2", jinfo["prompt_chars"],
                          (jinfo.get("usage") or {}).__dict__
                          if hasattr(jinfo.get("usage"), "__dict__") else {})

    n_installed = 0
    for j in jres.judgments:
        p, q = j["func"]
        body = eng.cands[(p, q)].body_raw if (p, q) in eng.cands else ""
        if st.install(p, q, j["cid"], j["verdict"], j["evidence"], body):
            n_installed += 1
    rep["n_installed"] = n_installed
    st.certify()

    # ---------- 10. 排序 ----------
    ranked = st.rank(list(eng.cands))[:s.output.top_k]
    _im["engine_log"] = list(eng.log)
    _im["func_states"] = [_funcstate_dict(eng.st.funcs[k]) for k in eng.cands]
    _im["retracted"] = list(st.retracted)
    _im["downgraded"] = list(st.downgraded)
    rep.update({
        "gen_calls": 1 + (1 if jres.judgments or jres.rejected else 0),
        "state_stats": st.stats(),
        "engine_report": eng.finish_report(),
        "pred": [list(k) for k in ranked],
    })
    return rep