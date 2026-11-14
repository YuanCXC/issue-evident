# -*- coding: utf-8 -*-
"""预算扫描：用 int2 已落盘的全中间数据，零成本离线算预算-收益曲线。

不调模型、不重跑、不回写在线预测、不读 patch/test_patch/FAIL_TO_PASS。
只读 runs/.../rows.jsonl + details.jsonl + 本工作区 derived_gold。

回答四个问题：
  1. 输出预算 top_k 从 10 拉高，召回能涨多少？（零调用检索序 vs 真实模型 pred）
  2. 读取预算 read.reads 从 6 拉高，Inspection Recall 能涨多少？（检索序代理）
  3. 候选宇宙天花板是多少？「提高预算」到底能不能碰到窗口外的 gold？
  4. 瓶颈是不是预算？还是结构性天花板（15 文件窗口 / 剔测试）？

口径（与主指标报告一致）：
  Micro Recall 分母 372（gold 函数总数）
  Hit rate 分母 294（可评价题 m>0）
  不可评价题 m=0 的 6 题对函数级指标不贡献分子也不进 hit 分母
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation import gold as G
from src.index.file_index import is_test_path

BASE = ROOT / "runs/locator/20261114T1530-p1-int2"
ROWS = BASE / "rows.jsonl"
DETAILS = BASE / "details.jsonl"
OUT = BASE / "budget-scan"
OUT.mkdir(parents=True, exist_ok=True)

KS = [1, 3, 5, 6, 8, 10, 15, 20, 30, 40, 60, 100, 200, 400]
BS = [1, 3, 5, 6, 8, 10, 15, 20, 30, 40, 60]
NL = chr(10)


def load_jsonl(path):
    out = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            iid = d.get("iid")
            if iid:
                out[iid] = d
    return out


def rate(n, d):
    return round(n / d, 6) if d else None


def main():
    rows = load_jsonl(ROWS)
    details = load_jsonl(DETAILS)
    gold_map = G.load_gold(iids=list(rows.keys()))

    common = [i for i in rows if i in details and i in gold_map]
    common.sort()
    gold_total = sum(len(gold_map[i].targets) for i in common)
    n_evaluable = sum(1 for i in common if gold_map[i].targets)
    n_noneval = len(common) - n_evaluable

    micro_hits_zerocall = {k: 0 for k in KS}
    micro_hits_model = {k: 0 for k in KS}
    model_pred_avail = {k: 0 for k in KS}
    hit_tasks_zerocall = {k: 0 for k in KS}
    hit_tasks_model = {k: 0 for k in KS}
    micro_hits_readB = {b: 0 for b in BS}

    tot_in_window = 0
    tot_in_window_test = 0
    tot_out_window = 0
    tot_in_cand = 0
    tot_in_universe = 0
    tot_floor_extra = 0
    tot_gold = 0

    per_task = []

    for iid in common:
        gt = gold_map[iid]
        tset = set(tuple(t) for t in gt.targets)
        m = len(tset)
        tot_gold += m
        im = details[iid].get("interim") or {}
        cand = [tuple(k) for k in (im.get("candidate_keys") or [])]
        floor = [tuple(k) for k in (im.get("pool_floor_keys") or [])]
        win_files = set(im.get("window_files") or [])
        pred = [tuple(p) for p in (rows[iid].get("pred") or [])]

        seen = set()
        universe = []
        for k in cand + floor:
            if k not in seen:
                seen.add(k)
                universe.append(k)
        uset = set(universe)
        cset = set(cand)
        fset = set(floor)

        in_win = {t for t in tset if t[0] in win_files}
        in_win_test = {t for t in in_win if is_test_path(t[0])}
        out_win = tset - in_win
        in_cand = tset & cset
        in_universe = tset & uset
        floor_extra = (tset & fset) - in_win
        tot_in_window += len(in_win)
        tot_in_window_test += len(in_win_test)
        tot_out_window += len(out_win)
        tot_in_cand += len(in_cand)
        tot_in_universe += len(in_universe)
        tot_floor_extra += len(floor_extra)

        for k in KS:
            h = len(tset & set(cand[:k]))
            micro_hits_zerocall[k] += h
            if m > 0 and h > 0:
                hit_tasks_zerocall[k] += 1
            hm = len(tset & set(pred[:k]))
            micro_hits_model[k] += hm
            if k <= len(pred):
                model_pred_avail[k] += 1
            if m > 0 and hm > 0:
                hit_tasks_model[k] += 1
        for b in BS:
            micro_hits_readB[b] += len(tset & set(cand[:b]))

        per_task.append({
            "iid": iid, "m": m,
            "n_candidate_keys": len(cand), "n_floor": len(floor),
            "n_universe": len(universe), "n_window_files": len(win_files),
            "gold_in_window": len(in_win), "gold_in_window_test": len(in_win_test),
            "gold_out_window": len(out_win), "gold_in_cand": len(in_cand),
            "gold_in_universe": len(in_universe), "gold_floor_extra": len(floor_extra),
            "pred_len": len(pred),
            "recall_zerocall_k6": (len(tset & set(cand[:6])) / m) if m else None,
            "recall_zerocall_k10": (len(tset & set(cand[:10])) / m) if m else None,
            "recall_model_k10": (len(tset & set(pred[:10])) / m) if m else None,
        })

    k_curve = []
    for k in KS:
        k_curve.append({
            "K": k,
            "zerocall_micro_recall": rate(micro_hits_zerocall[k], gold_total),
            "zerocall_hits": micro_hits_zerocall[k],
            "zerocall_hit_rate_294": rate(hit_tasks_zerocall[k], n_evaluable),
            "model_micro_recall": rate(micro_hits_model[k], gold_total),
            "model_hits": micro_hits_model[k],
            "model_hit_rate_294": rate(hit_tasks_model[k], n_evaluable),
            "model_pred_len_avail_tasks": model_pred_avail[k],
            "model_has_data_K_le_10": k <= 10,
        })

    b_curve = []
    for b in BS:
        b_curve.append({
            "B": b,
            "inspection_micro_recall": rate(micro_hits_readB[b], gold_total),
            "hits": micro_hits_readB[b],
        })

    note = ("检索序拉到 K=inf 也只能覆盖窗口内(剔测试后)的 gold = %d/%d；"
            "扩到候选宇宙(含 pool_floor)= %d/%d；窗口外 %d 个 gold "
            "提高 output.top_k / read.reads 都碰不到，必须扩 file_window 或改检索。"
            % (tot_in_cand, tot_gold, tot_in_universe, tot_gold, tot_out_window))
    ceilings = {
        "gold_total": gold_total,
        "n_tasks": len(common),
        "n_evaluable": n_evaluable,
        "n_non_evaluable": n_noneval,
        "gold_in_window_15files": tot_in_window,
        "gold_in_window_rate": rate(tot_in_window, tot_gold),
        "gold_in_window_test_path": tot_in_window_test,
        "gold_out_window": tot_out_window,
        "gold_out_window_rate": rate(tot_out_window, tot_gold),
        "gold_in_ordered_after_exclude_tests": tot_in_cand,
        "gold_in_candidate_universe": tot_in_universe,
        "gold_candidate_universe_rate": rate(tot_in_universe, tot_gold),
        "gold_floor_extra_from_pool_floor": tot_floor_extra,
        "zerocall_recall_ceiling": rate(tot_in_cand, tot_gold),
        "universe_recall_ceiling": rate(tot_in_universe, tot_gold),
        "note": note,
    }

    result = {
        "meta": {
            "source": "int2 offline replay (no model, no rerun)",
            "rows": str(ROWS), "details": str(DETAILS),
            "n_aligned_tasks": len(common),
            "gold_total": gold_total, "n_evaluable": n_evaluable,
            "micro_denominator": gold_total, "hit_denominator": n_evaluable,
            "KS": KS, "BS": BS,
            "settings_of_source_run": "arm=P1 w2/global/exclude_tests, read.reads=6, output.top_k=10, file_window=15",
        },
        "k_curve": k_curve,
        "b_curve": b_curve,
        "ceilings": ceilings,
    }

    (OUT / "budget-scan.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "per_task.jsonl").write_text(
        NL.join(json.dumps(x, ensure_ascii=False) for x in per_task) + NL,
        encoding="utf-8")

    lines = []
    lines.append("# 预算扫描（int2 离线重放，零成本）")
    lines.append("")
    lines.append("源运行：P1 / w2+global+exclude_tests / reads=6 / top_k=10 / file_window=15")
    lines.append("对齐 %d 题，gold_total=%d，可评价=%d，Micro 分母=%d，Hit 分母=%d"
                 % (len(common), gold_total, n_evaluable, gold_total, n_evaluable))
    lines.append("")
    lines.append("## 输出预算 K 曲线")
    lines.append("")
    lines.append("| K | 零调用检索序 Micro Recall | 零调用命中 gold | 模型 pred Micro Recall | 模型命中 gold | 模型有数据? |")
    lines.append("|---|---|---|---|---|---|")
    for r in k_curve:
        lines.append("| %d | %.4f | %d | %.4f | %d | %s |" % (
            r["K"], r["zerocall_micro_recall"], r["zerocall_hits"],
            r["model_micro_recall"], r["model_hits"],
            "是" if r["model_has_data_K_le_10"] else "否(pred 长度=10)"))
    lines.append("")
    lines.append("注：模型 pred 长度恒为 10，K>10 无数据，Micro Recall 只是 pred[:10] 的重复值，不是外推。")
    lines.append("")
    lines.append("## 读取预算 B 曲线（Inspection Recall@B，检索序代理）")
    lines.append("")
    lines.append("| B | Inspection Micro Recall | 命中 gold |")
    lines.append("|---|---|---|")
    for r in b_curve:
        lines.append("| %d | %.4f | %d |" % (r["B"], r["inspection_micro_recall"], r["hits"]))
    lines.append("")
    lines.append("注：真实模型只 judge 了读过的 6 个函数，B>6 的模型判断无法离线外推；"
                 "此曲线是「纯检索序多读几个能覆盖多少 gold」的上界代理。")
    lines.append("")
    lines.append("## 天花板分解（瓶颈判定）")
    lines.append("")
    for k, v in ceilings.items():
        if k == "note":
            continue
        lines.append("- %s: %s" % (k, v))
    lines.append("")
    lines.append("**" + note + "**")
    (OUT / "budget-scan.txt").write_text(NL.join(lines) + NL, encoding="utf-8")

    print("写出：budget-scan.json / budget-scan.txt / per_task.jsonl")
    print("对齐 %d 题  gold_total=%d  可评价=%d" % (len(common), gold_total, n_evaluable))
    print("")
    print("K 曲线（零调用检索序 Micro Recall / 模型 pred Micro Recall）：")
    for r in k_curve:
        print("  K=%3d  zerocall=%.4f (%3d)   model=%.4f (%3d)  %s" % (
            r["K"], r["zerocall_micro_recall"], r["zerocall_hits"],
            r["model_micro_recall"], r["model_hits"],
            "" if r["model_has_data_K_le_10"] else "K>10 无数据"))
    print("")
    print("天花板：窗口内 gold=%d/%d=%.4f  候选宇宙=%d/%d=%.4f  窗口外=%d/%d=%.4f" % (
        tot_in_window, tot_gold, tot_in_window / tot_gold,
        tot_in_universe, tot_gold, tot_in_universe / tot_gold,
        tot_out_window, tot_gold, tot_out_window / tot_gold))
    print(note)


if __name__ == "__main__":
    main()
