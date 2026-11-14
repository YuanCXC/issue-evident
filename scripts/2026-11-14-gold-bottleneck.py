# -*- coding: utf-8 -*-
"""gold 卡点分解：把 372 个 gold 函数逐个归类到互斥环节，量化每块可补回多少。

不调模型、不重跑、只读 int2 已落盘数据 + 本工作区 gold。
口径：Micro 分母 372，S1 (path, qname)。

互斥分类（按优先级判定）：
  A 已解决(模型 K=10)   gold ∈ pred[:10]
  B 排序未放出           gold ∈ 候选宇宙 但 ∉ pred[:10]   —— 提 K 能捞回
  C 窗口内被丢弃         gold.path ∈ window_files 但 gold ∉ 候选宇宙
                          （exclude_tests 剔除 / ordered 未收）
  D 窗口外够不到         gold.path ∉ window_files          —— 扩窗口/改检索才能碰

同时给：
  - 零调用检索序在各 K 的放出情况（模型排序 vs 纯检索序谁拖后腿）
  - C 里有多少是「is_test_path 为真」的主动剔除（合理）vs 其余（可查）
  - D 里有多少被 pool_floor 意外捞回（预期为 0，验证 pool_floor 是否失效）
  - 窗口外 gold 的 path 分布，供扩窗口/改检索定位
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation import gold as G
from src.index.file_index import is_test_path

BASE = ROOT / "runs/locator/20261114T1530-p1-int2"
OUT = BASE / "budget-scan"
NL = chr(10)


def load_jsonl(path):
    out = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if d.get("iid"):
                out[d["iid"]] = d
    return out


def main():
    rows = load_jsonl(BASE / "rows.jsonl")
    details = load_jsonl(BASE / "details.jsonl")
    gold_map = G.load_gold(iids=list(rows.keys()))
    common = sorted(i for i in rows if i in details and i in gold_map)

    cnt = Counter()
    c_is_test = 0
    c_not_test = 0
    out_win_paths = Counter()
    out_win_tasks = 0
    floor_extra = 0
    per_task = []

    # 零调用检索序各 K 的放出（对照模型排序）
    zc_ks = (6, 10, 20, 50, 100, 200, 400)
    zc_hits = {k: 0 for k in zc_ks}

    for iid in common:
        gt = gold_map[iid]
        tset = set(tuple(t) for t in gt.targets)
        im = details[iid].get("interim") or {}
        pred10 = set(tuple(p) for p in (rows[iid].get("pred") or [])[:10])
        cand = [tuple(k) for k in (im.get("candidate_keys") or [])]
        floor = [tuple(k) for k in (im.get("pool_floor_keys") or [])]
        win = set(im.get("window_files") or [])
        uset = set(cand) | set(floor)
        cset = set(cand)

        local = Counter()
        for t in tset:
            if t in pred10:
                local["A_solved_model_k10"] += 1
            elif t in uset:
                local["B_ranking_not_surfaced"] += 1
            elif t[0] in win:
                local["C_in_window_but_dropped"] += 1
                if is_test_path(t[0]):
                    c_is_test += 1
                else:
                    c_not_test += 1
            else:
                local["D_out_of_window"] += 1
                out_win_paths[t[0]] += 1
                if t in set(floor):
                    floor_extra += 1
        if local["D_out_of_window"]:
            out_win_tasks += 1
        for k, v in local.items():
            cnt[k] += v
        for k in zc_ks:
            zc_hits[k] += len(tset & set(cand[:k]))
        per_task.append({"iid": iid, "m": len(tset),
                         "A": local["A_solved_model_k10"],
                         "B": local["B_ranking_not_surfaced"],
                         "C": local["C_in_window_but_dropped"],
                         "D": local["D_out_of_window"]})

    total = sum(cnt.values())
    def pct(n):
        return round(n / total, 6) if total else None

    blocks = []
    for key, label, meaning in (
        ("A_solved_model_k10", "A 已解决", "模型 K=10 已返回"),
        ("B_ranking_not_surfaced", "B 排序未放出", "候选宇宙里有，但没进前 10；提 K 可捞"),
        ("C_in_window_but_dropped", "C 窗口内被丢弃", "文件在窗口内，但函数被剔测试/未收进候选"),
        ("D_out_of_window", "D 窗口外够不到", "文件不在 15 窗口内；扩窗口/改检索才能碰"),
    ):
        blocks.append({"key": key, "label": label, "n": cnt[key], "rate": pct(cnt[key]),
                       "meaning": meaning})

    result = {
        "meta": {
            "source": "int2 offline gold bottleneck decomposition (no model, no rerun)",
            "n_tasks": len(common), "gold_total": total,
            "micro_denominator": total,
            "classification": "互斥：A > B > C > D 逐级判定",
            "model_k10_source": "rows.pred[:10] (真实模型输出)",
            "candidate_universe": "candidate_keys ∪ pool_floor_keys",
        },
        "blocks": blocks,
        "C_breakdown": {
            "is_test_path_true": c_is_test,
            "is_test_path_false": c_not_test,
            "note": "is_test_path 为真=exclude_tests 主动剔除（合理，不该补）；为假=需查为何未进候选",
        },
        "D_breakdown": {
            "n_tasks_with_out_of_window_gold": out_win_tasks,
            "floor_accidentally_recovered": floor_extra,
            "note": "pool_floor 取全仓函数序前 20，与 W2 窗口同源；预期捞不回窗口外 gold",
            "top_paths": out_win_paths.most_common(20),
            "n_distinct_paths": len(out_win_paths),
        },
        "zerocall_retrieval_k": {str(k): {"hits": zc_hits[k], "rate": pct(zc_hits[k])}
                                 for k in zc_ks},
        "recovery_potential": {
            "B_if_K_raised_to_400_model": "见 model-rank-rebuild.json：K=400 命中 267",
            "C_if_tests_kept": "需消融 drop/exclude_tests；部分与 B 重叠，非简单相加",
            "D_if_window_expanded": "由 window-budget-surface 实验给出（正在跑）",
            "warning": "A/B/C/D 是同一 gold 集合的互斥划分，不是可独立叠加的收益；"
                       "补 D 时排序难度会上升，B 的放出率不会保持不变",
        },
    }
    (OUT / "gold-bottleneck.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "bottleneck-per-task.jsonl").write_text(
        NL.join(json.dumps(x, ensure_ascii=False) for x in per_task) + NL,
        encoding="utf-8")

    print("gold 卡点分解  n_tasks=%d  gold_total=%d" % (len(common), total))
    print("")
    for b in blocks:
        print("  %-22s %3d  %.4f   %s" % (b["label"], b["n"], b["rate"], b["meaning"]))
    print("")
    print("C 细分：is_test_path 真=%d（主动剔除）  假=%d（需查）" % (c_is_test, c_not_test))
    print("D 细分：%d 题含窗口外 gold；pool_floor 意外捞回=%d；不同路径数=%d"
          % (out_win_tasks, floor_extra, len(out_win_paths)))
    print("  窗口外 gold 最常见路径：%s" % out_win_paths.most_common(8))
    print("")
    print("零调用检索序各 K 已放出：")
    for k in zc_ks:
        print("  K=%3d  %3d  %.4f" % (k, zc_hits[k], pct(zc_hits[k])))
    print("")
    print("写出 gold-bottleneck.json / bottleneck-per-task.jsonl")


if __name__ == "__main__":
    main()
