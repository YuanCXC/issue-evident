# -*- coding: utf-8 -*-
"""全指标离线聚合：真实模型端到端运行后，一次算清所有指标与各阶段指标。

用法：
    python scripts/2026-11-14-full-metrics.py --rows <rows.jsonl> --out <outdir>

只读 rows.jsonl 与 gold 标签，不改 src/ 任何代码，不回写在线预测。
产出：
    metrics.json     机器可读全量指标
    metrics.txt       人读主表 / 机制表 / 阶段表 / 效率表
    per_task.jsonl    逐题完整指标（可复核）

口径（用户 2026-11-14 最终拍板，不得静默更改）：
  ①A KS=(1,3,5,6,8,10,20)，HISTORICAL_KS=(6,8,10,20) 逐字保留
  ②修改A Micro 分母 372 / Macro·MAP·MRR·NDCG·MBMR 分母 294 /
          函数级 All-hit 分母 294 / 文件级分母 300
  ③C 主表 7 项，删重复 Acc，函数级 MRR 全排名 + @K 两版
  ④A 评价代码与单测先交付；本脚本在真实运行后产出完整数值
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config.paths import PATHS  # noqa: E402
from src.evaluation import gold as G
from src.evaluation import metrics as M
from src.evaluation import ranking as R
from src.evaluation import report as RP
from src.index.file_index import is_test_path

KS = list(R.KS)
HIST = list(R.HISTORICAL_KS)
BUDGETS = list(R.BUDGETS)


def load_rows(path: Path) -> List[dict]:
    rows = []
    seen = set()
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            iid = r.get("iid")
            if not iid or iid in seen:
                continue
            seen.add(iid)
            rows.append(r)
    return rows


def _mean(vals: Sequence[Optional[float]]) -> Optional[float]:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def _rate(n: int, d: int) -> Optional[float]:
    return round(n / d, 6) if d else None


def classify_failure(r: dict, rep: dict) -> str:
    """单点失败分类，互斥，用于阶段诊断。"""
    if "error" in r or "pred" not in r:
        return "exception"
    if rep.get("mode") == "zero_call" or rep.get("gen_calls") in (None, 0):
        return "zero_call"
    if rep.get("plan_ok") is False:
        return "plan_failed_fallback_bm25"
    if rep.get("judge_ok") is False:
        return "judge_measurement_failure"
    return "ok"


def stage_metrics(rows: List[dict], gold_map: Dict[str, Any]) -> Dict:
    """逐阶段机制指标：只看真实落盘量，不造数、不用总量相减补链。"""
    out: Dict[str, Any] = {"n_rows": len(rows), "stages": {}}

    # ---- 阶段 1 候选构造（selection）----
    cand = []
    for r in rows:
        cs = (r.get("report") or {}).get("candidate_stats") or {}
        if cs:
            cand.append(cs)
    def _cmean(key):
        return _mean([c.get(key) for c in cand if isinstance(c.get(key), (int, float))])
    out["stages"]["S2.5_candidate"] = {
        "n_with_stats": len(cand),
        "n_window_files_mean": _cmean("n_window_files"),
        "n_window_files_test_mean": _cmean("n_window_files_test"),
        "first_window_file_is_test_rate": _rate(
            sum(1 for c in cand if c.get("first_window_file_is_test")), len(cand)) if cand else None,
        "n_funcs_in_window_raw_mean": _cmean("n_funcs_in_window_raw"),
        "n_funcs_in_window_test_mean": _cmean("n_funcs_in_window_test"),
        "n_ordered_mean": _cmean("n_ordered"),
        "n_floor_mean": _cmean("n_floor"),
        "n_floor_test_mean": _cmean("n_floor_test"),
        "n_candidates_mean": _cmean("n_candidates"),
        "n_check_plan_mean": _cmean("n_check_plan"),
        "n_check_test_mean": _cmean("n_check_test"),
        "n_check_files_mean": _cmean("n_check_files"),
        "note": "n_check_files 是检查计划覆盖的文件数；读序缺陷下该值接近 1",
    }

    # ---- 阶段 2 规划 plan() ----
    plans = []
    for r in rows:
        rep = r.get("report") or {}
        if rep.get("mode") == "zero_call":
            continue
        plans.append(rep)
    out["stages"]["S4a_plan"] = {
        "n_calls": len(plans),
        "plan_ok_true": sum(1 for p in plans if p.get("plan_ok") is True),
        "plan_ok_false": sum(1 for p in plans if p.get("plan_ok") is False),
        "n_constraints_mean": _mean([p.get("n_constraints") for p in plans]),
        "anchor_rejected_tasks": sum(1 for p in plans if p.get("anchor_rejected")),
        "n_anchor_rejected_total": sum(len(p.get("anchor_rejected") or []) for p in plans),
        "plan_prompt_chars_mean": _mean([(p.get("plan_info") or {}).get("prompt_chars") for p in plans]),
        "plan_usage_prompt_tokens_mean": _mean(
            [((p.get("plan_info") or {}).get("usage") or {}).get("prompt_tokens") for p in plans]),
        "plan_usage_completion_tokens_mean": _mean(
            [((p.get("plan_info") or {}).get("usage") or {}).get("completion_tokens") for p in plans]),
        "n_symbols_described_mean": _mean(
            [(p.get("plan_info") or {}).get("n_symbols_described") for p in plans]),
        "note": "起始符号可见面 = n_symbols_described / 候选池规模，需另报",
    }

    # ---- 阶段 3 五动作读（evidence/actions）----
    eng = []
    for r in rows:
        e = (r.get("report") or {}).get("engine_report") or {}
        if e:
            eng.append(e)
    ac = Counter()
    for e in eng:
        for k, v in (e.get("action_counts") or {}).items():
            ac[k] += int(v or 0)
    out["stages"]["S4b_actions"] = {
        "n_with_engine_report": len(eng),
        "action_counts_total": dict(ac),
        "n_steps_mean": _mean([e.get("n_steps") for e in eng]),
        "n_read_mean": _mean([e.get("n_read") for e in eng]),
        "n_expand_added_mean": _mean([e.get("n_expand_added") for e in eng]),
        "read_fallback_n_mean": _mean(
            [(r.get("report") or {}).get("read_fallback_n") for r in rows
             if (r.get("report") or {}).get("read_fallback_n") is not None]),
        "note": "五动作纯程序；pre_judge 优先级 expand>continue>switch>pause，resume 不启用",
    }

    # ---- 阶段 4 判断 judge() ----
    judges = []
    for r in rows:
        rep = r.get("report") or {}
        if rep.get("mode") == "zero_call":
            continue
        judges.append(rep)
    out["stages"]["S4c_judge"] = {
        "n_calls": len(judges),
        "judge_ok_true": sum(1 for j in judges if j.get("judge_ok") is True),
        "judge_ok_false": sum(1 for j in judges if j.get("judge_ok") is False),
        "judge_ok_false_note": "测量失败，不是模型判 unknown；该题标无效、不进函数级分母",
        "n_judgments_mean": _mean([j.get("n_judgments") for j in judges]),
        "judge_rejected_total": sum(len(j.get("judge_rejected") or []) for j in judges),
        "judge_prompt_chars_mean": _mean(
            [(j.get("judge_info") or {}).get("prompt_chars") for j in judges]),
        "judge_usage_prompt_tokens_mean": _mean(
            [((j.get("judge_info") or {}).get("usage") or {}).get("prompt_tokens") for j in judges]),
        "judge_usage_completion_tokens_mean": _mean(
            [((j.get("judge_info") or {}).get("usage") or {}).get("completion_tokens") for j in judges]),
    }

    # ---- 阶段 5 证据闸门（install/certify）----
    st_stats = []
    for r in rows:
        s = (r.get("report") or {}).get("state_stats") or {}
        if s:
            st_stats.append(s)
    out["stages"]["S4d_gate"] = {
        "n_with_state_stats": len(st_stats),
        "n_installed_mean": _mean(
            [(r.get("report") or {}).get("n_installed") for r in rows
             if (r.get("report") or {}).get("n_installed") is not None]),
        "n_supported_cids_mean": _mean([s.get("n_supported_cids") for s in st_stats]),
        "n_unresolved_mean": _mean([s.get("n_unresolved") for s in st_stats]),
        "n_retracted_total": sum(int(s.get("n_retracted") or 0) for s in st_stats),
        "n_downgraded_total": sum(int(s.get("n_downgraded") or 0) for s in st_stats),
        "n_judged_mean": _mean([s.get("n_judged") for s in st_stats]),
        "n_paused_mean": _mean([s.get("n_paused") for s in st_stats]),
        "note": "evidence 必须逐字 in body_raw；不过闸当场 retracted，certify 二次确认",
    }

    # ---- 阶段 6 最终输出（pred）----
    preds = [r.get("pred") or [] for r in rows if "pred" in r]
    out["stages"]["S5_output"] = {
        "n_with_pred": len(preds),
        "pred_len_mean": _mean([len(p) for p in preds]),
        "pred_len_min": min((len(p) for p in preds), default=None),
        "pred_len_max": max((len(p) for p in preds), default=None),
        "n_distinct_keys_mean": _mean([len(set(tuple(x) for x in p)) for p in preds]),
    }
    return out


def efficiency(rows: List[dict]) -> Dict:
    """效率表：真实 API 用量 + 源码读取估算，严格分开，不相加当总 token。"""
    ledgers = [r.get("ledger") or {} for r in rows if r.get("ledger")]
    walls = [r.get("wall_s") for r in rows if r.get("wall_s") is not None]
    def _sum(key):
        return sum(int(l.get(key) or 0) for l in ledgers)
    def _rss():
        return None
    return {
        "scope": "真实模型端到端（本次运行实测）",
        "n_ledgers": len(ledgers),
        "gen_calls_total": _sum("gen_calls"),
        "gen_prompt_tokens_total": _sum("gen_prompt_tokens"),
        "gen_output_tokens_total": _sum("gen_output_tokens"),
        "embed_tokens_total": _sum("embed_tokens"),
        "funcs_read_total": _sum("funcs_read"),
        "lines_read_total": _sum("lines_read"),
        "chars_read_total": _sum("chars_read"),
        "read_tokens_est_total": _sum("read_tokens_est"),
        "read_tokens_est_note": "chars_read//4 是估算，不是 API 真值，不得与 gen_prompt_tokens 相加当总 token",
        "wall_s_total": round(sum(walls), 2) if walls else None,
        "wall_s_mean": round(_mean(walls), 3) if walls else None,
        "wall_s_max": round(max(walls), 3) if walls else None,
        "gen_calls_per_task_mean": _mean([l.get("gen_calls") for l in ledgers]),
        "gen_prompt_tokens_per_task_mean": _mean([l.get("gen_prompt_tokens") for l in ledgers]),
        "gen_output_tokens_per_task_mean": _mean([l.get("gen_output_tokens") for l in ledgers]),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--details", default=None,
                    help="int2 details.jsonl；有它则精确算跨阶段链前两节点")
    ap.add_argument("--gold-total", type=int, default=None)
    args = ap.parse_args()

    rows = load_rows(Path(args.rows))
    details_map = {}
    if args.details and Path(args.details).exists():
        for line in Path(args.details).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            details_map[d.get("iid")] = d.get("interim") or {}
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    gold_map = G.load_gold(iids=[r["iid"] for r in rows])
    # 逐题完整指标
    per_task = []
    ranked_rows = []
    v2_rows = []
    failure = Counter()
    file_rows = []
    checked_final = []

    for r in rows:
        iid = r["iid"]
        gt = gold_map.get(iid)
        rep = r.get("report") or {}
        cls = classify_failure(r, rep)
        failure[cls] += 1
        pred = [tuple(p) for p in (r.get("pred") or [])]
        targets = list(gt.targets) if gt else []
        gfiles = list(gt.gold_files) if gt else []

        ev = R.evaluate_ranked(pred, targets, ks=KS, budgets=BUDGETS, iid=iid)
        ranked_rows.append(ev.as_dict())
        v2 = M.evaluate_one(gt, pred, ks=HIST) if gt else None

        # 机制指标（逐题）：检查预算 B=6 下的名额分布
        mech = {
            "iid": iid,
            "m": len(targets),
            "evaluable": bool(targets),
            "inspection_recall_at_b": R.inspection_recall_at_b(pred, targets, 6),
            "distinct_files_at_b": R.distinct_files_at_b(pred, 6),
            "top_file_share_at_b": R.top_file_share_at_b(pred, 6),
            "test_slot_share_at_b": R.test_slot_share_at_b(pred, 6, is_test=is_test_path),
            "first_gold_rank": ev.full.get("first_gold_rank"),
            "mrr_full": ev.full.get("mrr_full"),
            "mbmr": ev.full.get("mbmr"),
            "failure_class": cls,
            "plan_ok": rep.get("plan_ok"),
            "judge_ok": rep.get("judge_ok"),
            "n_installed": rep.get("n_installed"),
            "gen_calls": rep.get("gen_calls"),
            "pred_len": len(pred),
        }
        # 文件级指标（分母 300，含 m=0 题）
        file_rows.append({
            "iid": iid,
            "file_mrr": M.file_mrr(pred, gfiles),
            "file_hit_at_1": int(bool(pred) and pred[0][0] in set(gfiles)) if gfiles else 0,
            "file_hit_at_k": {str(k): int(any(p[0] in set(gfiles) for p in pred[:k])) if gfiles else 0
                              for k in HIST},
        })
        # 已检查 -> 最终输出保留（用集合，不做总量相减）
        checked = [tuple(k) for k in (rep.get("read_keys") or [])]
        if checked and targets:
            cf = R.checked_to_final_retention(checked, pred, targets)
            cf["iid"] = iid
            checked_final.append(cf)

        per_task.append({
            "iid": iid, "m": len(targets), "evaluable": bool(targets),
            "failure_class": cls, "pred": [list(p) for p in pred],
            "gold_targets": [list(t) for t in targets],
            "gold_files": gfiles,
            "ranked": ev.as_dict(),
            "v2": v2.as_dict() if v2 else None,
            "mechanism": mech,
            "file_level": file_rows[-1],
            "report_plan_ok": rep.get("plan_ok"),
            "report_judge_ok": rep.get("judge_ok"),
            "report_gen_calls": rep.get("gen_calls"),
            "report_n_installed": rep.get("n_installed"),
            "ledger": r.get("ledger") or {},
            "wall_s": r.get("wall_s"),
        })

    # 主表与全排名聚合
    gold_total = args.gold_total if args.gold_total is not None else sum(
        int(x["m"]) for x in ranked_rows)
    agg = RP.aggregate_ranked(ranked_rows, ks=KS, gold_total=gold_total)

    # 跨阶段保留链：int2 有 details 时五节点全精确；int1 无 details 时前两节点
    # 按断链纪律标 None，绝不用总量相减补链。
    win_ret = cand_ret = checked_ret = final_ret = 0
    n_with_cand = 0
    for r in rows:
        gt = gold_map.get(r["iid"])
        if not gt:
            continue
        tset = set(gt.targets)
        rep = r.get("report") or {}
        pred = set(tuple(p) for p in (r.get("pred") or []))
        checked = set(tuple(k) for k in (rep.get("read_keys") or []))
        im = details_map.get(r["iid"]) or {}
        if im.get("candidate_keys") is not None:
            n_with_cand += 1
            cand = set(tuple(k) for k in im["candidate_keys"])
            floor = set(tuple(k) for k in (im.get("pool_floor_keys") or []))
            win_files = set(im.get("window_files") or [])
            # 文件窗口节点：窗口文件集合内含的 gold 函数数
            win_ret += sum(1 for t in tset if t[0] in win_files)
            # 候选池节点：ordered + pool_floor 的并集内含的 gold 函数数
            cand_ret += len((cand | floor) & tset)
        checked_ret += len(checked & tset)
        final_ret += len(pred & tset)
    has_full_chain = n_with_cand == len(rows) and len(rows) > 0
    if has_full_chain:
        stage_chain = RP.stage_report(
            retained=[gold_total, win_ret, cand_ret, checked_ret, final_ret],
            gold_total=gold_total)
        stage_chain["note"] = ("int2：五节点全部由落盘的真实键集合精确计数"
                              "（窗口文件集 / ordered+floor / read_keys / pred ∩ gold），"
                              "未用任何总量相减补链；n_with_candidate_keys=%d" % n_with_cand)
    else:
        stage_chain = RP.stage_report(
            retained=[gold_total, None, None, checked_ret, final_ret],
            gold_total=gold_total)
        stage_chain["note"] = ("未传 --details 或候选键不全（%d/%d 题）：文件窗口 / 候选池"
                               "两节点按断链纪律标 None，不用总量相减补链；"
                               "「实际检查」「最终输出」两节点仍用集合交集精确计数。"
                               % (n_with_cand, len(rows)))

    # 失败分类
    failure_tbl = dict(failure)

    # 文件级聚合（分母 300）
    file_agg = {
        "n_tasks": len(file_rows),
        "file_mrr_mean": _mean([f["file_mrr"] for f in file_rows]),
        "file_hit_at_1_rate": _rate(sum(f["file_hit_at_1"] for f in file_rows), len(file_rows)) if file_rows else None,
        "file_hit_at_k_rate": {
            str(k): _rate(sum(f["file_hit_at_k"][str(k)] for f in file_rows), len(file_rows))
            for k in HIST
        } if file_rows else {},
    }

    # 机制表聚合（只看可评价题，且失败类单独列）
    def _mvals(key, only_ok=False):
        return [p["mechanism"][key] for p in per_task
                if p["evaluable"] and (not only_ok or p["failure_class"] == "ok")
                and p["mechanism"].get(key) is not None]
    mech_agg = {
        "n_evaluable": sum(1 for p in per_task if p["evaluable"]),
        "inspection_recall_at_b6_mean": _mean(_mvals("inspection_recall_at_b")),
        "distinct_files_at_b6_mean": _mean(_mvals("distinct_files_at_b")),
        "top_file_share_at_b6_mean": _mean(_mvals("top_file_share_at_b")),
        "test_slot_share_at_b6_mean": _mean(_mvals("test_slot_share_at_b")),
        "first_gold_rank_mean_on_hit": _mean(_mvals("first_gold_rank")),
        "first_gold_rank_hit_rate": _rate(len(_mvals("first_gold_rank")),
                                           sum(1 for p in per_task if p["evaluable"])),
        "mrr_full_mean": _mean(_mvals("mrr_full")),
        "mbmr_mean": _mean(_mvals("mbmr")),
        "checked_to_final": {
            "n_tasks": len(checked_final),
            "n_checked_gold_total": sum(c["n_checked_gold"] for c in checked_final),
            "n_checked_gold_retained_total": sum(c["n_checked_gold_retained"] for c in checked_final),
            "rate_pooled": _rate(sum(c["n_checked_gold_retained"] for c in checked_final),
                                 sum(c["n_checked_gold"] for c in checked_final)),
            "final_not_subset_of_checked_tasks": sum(
                1 for c in checked_final if c["final_not_subset_of_checked"]),
        },
    }

    eff = efficiency(rows)
    stages = stage_metrics(rows, gold_map)

    result = {
        "meta": {
            "rows_file": str(Path(args.rows)),
            "n_rows": len(rows),
            "ks": KS,
            "historical_ks": HIST,
            "budgets": BUDGETS,
            "gold_key": G.GOLD_KEY,
            "gold_total": gold_total,
            "denominators": agg["denominators"],
            "n_evaluable": agg["n_evaluable"],
            "n_non_evaluable": agg["n_non_evaluable"],
            "failure_classes": failure_tbl,
            "details_used": bool(details_map),
            "stage_chain_full": has_full_chain,
        },
        "main_table": agg,
        "file_level": file_agg,
        "mechanism": mech_agg,
        "stage_chain": stage_chain,
        "stages": stages["stages"],
        "efficiency": eff,
    }

    (outdir / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "per_task.jsonl").write_text(
        chr(10).join(json.dumps(x, ensure_ascii=False) for x in per_task) + chr(10),
        encoding="utf-8")

    txt = []
    txt.append("# 真实模型端到端 · 全指标报告")
    txt.append("")
    txt.append("rows=%d  gold_total=%d  可评价=%d  不可评价(m=0)=%d  K=%s" %
               (len(rows), gold_total, agg["n_evaluable"], agg["n_non_evaluable"], KS))
    txt.append("失败分类：" + json.dumps(failure_tbl, ensure_ascii=False))
    txt.append("")
    txt.append("## 主表（7 项 × 各 K）")
    txt.append("")
    txt.append(RP.format_main_table(agg, ks=KS))
    txt.append("")
    txt.append("## 全排名指标")
    txt.append("")
    txt.append(json.dumps(agg["full"], ensure_ascii=False, indent=1))
    txt.append("")
    txt.append("## 文件级指标（分母 %d）" % len(file_rows))
    txt.append("")
    txt.append(json.dumps(file_agg, ensure_ascii=False, indent=1))
    txt.append("")
    txt.append("## 机制表（检查预算 B=6）")
    txt.append("")
    txt.append(json.dumps(mech_agg, ensure_ascii=False, indent=1))
    txt.append("")
    txt.append("## 跨阶段保留链（断链纪律：None 不补数）")
    txt.append("")
    txt.append(json.dumps(stage_chain, ensure_ascii=False, indent=1))
    txt.append("")
    txt.append("## 各阶段明细指标")
    txt.append("")
    txt.append(json.dumps(stages["stages"], ensure_ascii=False, indent=1))
    txt.append("")
    txt.append("## 效率表（真实 API 用量；read_tokens_est 是估算不得相加）")
    txt.append("")
    txt.append(json.dumps(eff, ensure_ascii=False, indent=1))
    (outdir / "metrics.txt").write_text(chr(10).join(txt) + chr(10), encoding="utf-8")

    print("已写出 %s / %s / %s" %
          (outdir / "metrics.json", outdir / "metrics.txt", outdir / "per_task.jsonl"))
    print("rows=%d gold_total=%d 可评价=%d 失败分类=%s" %
          (len(rows), gold_total, agg["n_evaluable"], failure_tbl))
    print(RP.format_main_table(agg, ks=KS))


if __name__ == "__main__":
    main()
