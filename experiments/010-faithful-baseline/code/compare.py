# -*- coding: utf-8 -*-
"""S5/G3 评分入口：作者 loc_outputs -> 本项目 S1 口径。

按 2026-11-15 协议修订冻结的 8 条评分契约实现：
1. 300 题号对齐、失败分类单列、Micro/Macro 分母固定；
2. 投影去重后再 TopK（不动 ranking.py 主指标实现）；
3. 完整序列交给 evaluate_ranked，不预截断；
4. 投影覆盖作者 function:/class:/variable:/line: 与方法上下文；
5. 独立文件榜算 File MRR / File Hit@K；效率指标需 live 记录；
6. 另报 63 道多函数题上的 All-hit；
7. G3 = Micro Recall@10 >= 0.3406 且与旧 P1 配对 McNemar 单侧 p<0.05；
8. 未到 300 题全 ok=True 前，输出只标「过程快照 / 非正式」。
"""
from __future__ import annotations
import argparse
import json
import math
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.config.paths import PATHS
from src.config.faithful import FAITHFUL
from src.evaluation import gold as G
from src.evaluation import ranking as R
from src.evaluation import report as RP
from src.faithful.attempts import index_attempts

G3_BASELINE = 0.3306
G3_DELTA = 0.01


def project(related: dict) -> tuple:
    """按作者 preprocess_data.py:143-220 投影为 (path,qname) 序列 + 计数。

    - function: Q / function: Class.method -> (path, Q)
    - class: Class.method（含点号走方法分支）-> (path, "Class.method")
    - class: Class（无点号）-> 类上下文，S1 无函数级目标，跳过计数
    - 裸方法名（当前类上下文内）-> (path, "Class.method")
    - variable: / line: / 其它 -> 跳过计数（无作者 span 工具 / S1 无函数级目标）
    """
    pred, current_class = [], ""
    counts = Counter()
    if not isinstance(related, dict):
        return pred, counts
    for path, locs in related.items():
        if isinstance(locs, str):
            locs = [locs]
        for item in locs or []:
            for line in str(item).splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("function: "):
                    counts["function"] += 1
                    pred.append((path, line.split(":", 1)[1].strip()))
                    current_class = ""
                elif line.startswith("class: "):
                    name = line[len("class: "):].strip()
                    if "." in name:
                        counts["class_method"] += 1
                        pred.append((path, name))
                        current_class = ""
                    else:
                        counts["class_context"] += 1
                        current_class = name
                elif line.startswith("variable: "):
                    counts["variable_skipped"] += 1
                elif line.startswith("line: "):
                    counts["line_skipped"] += 1
                elif "." in line and not line.startswith("class: "):
                    counts["bare_method"] += 1
                    pred.append((path, line))
                elif current_class:
                    counts["class_context_method"] += 1
                    pred.append((path, current_class + "." + line))
                else:
                    counts["unknown_skipped"] += 1
    return pred, counts


def dedup(pred):
    """首次出现去重，保持顺序（评分入口消除重复项，不动 ranking.py）。"""
    seen, out = set(), []
    for k in pred:
        if k not in seen:
            seen.add(k); out.append(k)
    return out


def file_metrics(pred_files, gold_files, ks):
    """独立文件榜：第一个 gold 文件的倒数名次 + 各 K 命中。"""
    gs = set(gold_files or [])
    mrr = 0.0
    for i, p in enumerate(pred_files or [], 1):
        if p in gs:
            mrr = 1.0 / i; break
    hits = {str(k): int(any(p in gs for p in (pred_files or [])[:k])) for k in ks}
    return {"file_mrr": mrr, "file_hit_at_k": hits}


def lines_of(p):
    p = Path(p)
    if p.suffix == ".gz":
        import gzip
        return [l for l in gzip.open(p, "rt", encoding="utf-8")]
    return p.read_text(encoding="utf-8").splitlines()


def baseline_hits_at_10(rows, gold):
    """核对冻结 P1 的题号、S1 真值和 Recall@10 锚点，返回可评价题的 Hit。"""
    seen = set()
    flags = {}
    total_hits = 0
    for row in rows:
        iid = row["iid"]
        if iid in seen or iid not in gold:
            raise ValueError(f"旧 P1 包含重复或未知题号 {iid}")
        seen.add(iid)
        targets = set(gold[iid].targets)
        if {tuple(t) for t in row["gold_targets"]} != targets:
            raise ValueError(f"旧 P1 的 S1 真值不一致 {iid}")
        if not targets:
            continue
        at_10 = row["ranked"]["per_k"]["10"]
        hits = at_10["hits"]
        hit = at_10["hit"]
        if type(hits) is not int or not 0 <= hits <= min(len(targets), 10) or hit != int(hits > 0):
            raise ValueError(f"旧 P1 的 Hit@10 与命中数不一致 {iid}")
        flags[iid] = int(hit)
        total_hits += hits
    if seen != set(gold):
        raise ValueError(f"旧 P1 缺少 {len(set(gold) - seen)} 道题")
    if round(total_hits / FAITHFUL.micro_denominator, 4) != G3_BASELINE:
        raise ValueError(f"旧 P1 的 Micro Recall@10 与冻结锚点不一致，命中数为 {total_hits}")
    return flags


def evaluate_g3(records, base_hits, micro_recall):
    candidate_hits = {r["iid"]: r["per_k"]["10"]["hit"] for r in records if r["m"] > 0}
    if set(candidate_hits) != set(base_hits) or len(base_hits) != FAITHFUL.macro_denominator:
        raise ValueError("G3 配对题号或有效题数量与冻结名单不一致")
    paired_iids = sorted(base_hits)
    mc = RP.mcnemar([candidate_hits[iid] for iid in paired_iids],
                    [base_hits[iid] for iid in paired_iids])
    discordant = mc["a_only"] + mc["b_only"]
    # 单侧右尾用原始计数，避免从四舍五入的双侧 p 值反推。
    p_one = sum(math.comb(discordant, i) for i in range(mc["a_only"], discordant + 1))
    p_one /= 2 ** discordant
    threshold = G3_BASELINE + G3_DELTA
    passed = micro_recall >= threshold and p_one < 0.05
    return {"status": "PASS" if passed else "FAIL", "main_metric": micro_recall,
            "threshold": threshold, "baseline": G3_BASELINE, "paired_n": len(paired_iids),
            "mcnemar": mc, "p_one_sided": p_one, "baseline_hits_available": len(base_hits)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loc", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--baseline", type=Path,
                    default=ROOT / "runs/locator/20261114T1530-p1-int2/metrics-final/per_task.jsonl",
                    help="旧 P1 逐题命中，用于 G3 配对 McNemar")
    args = ap.parse_args()
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)

    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))
    expected = list(lite["instance_ids"])
    expected_set = set(expected)
    if len(expected) != FAITHFUL.file_denominator or len(expected_set) != len(expected):
        raise SystemExit("Lite 300 题号不齐全或不唯一")

    raw = [json.loads(l) for l in lines_of(args.loc) if l.strip()]
    by_iid, retried_iids, dup_iids = index_attempts(raw)
    unknown_iids = sorted(set(by_iid) - expected_set)

    # 失败分类：请求失败 / 执行失败 / 未完成 / 成功
    n_request_fail = n_exec_fail = n_missing = n_ok = 0
    classes = {}
    for iid in expected:
        r = by_iid.get(iid)
        if r is None:
            classes[iid] = "missing"; n_missing += 1
        elif r.get("ok") is not True:
            err = str(r.get("error", ""))
            if (r.get("class") == "request_failed"
                    or "429" in err or "重试上限" in err or "rate" in err.lower()):
                classes[iid] = "request_failed"; n_request_fail += 1
            else:
                classes[iid] = "exec_failed"; n_exec_fail += 1
        else:
            classes[iid] = "ok"; n_ok += 1
    complete = n_ok == len(expected) and not dup_iids and not unknown_iids

    gold = G.load_gold(iids=expected)
    denominators = {"micro_recall": FAITHFUL.micro_denominator,
                    "macro_and_map": FAITHFUL.macro_denominator,
                    "function_all_hit": FAITHFUL.macro_denominator,
                    "file_level": FAITHFUL.file_denominator}
    if (set(gold) != expected_set
            or sum(g.m for g in gold.values()) != denominators["micro_recall"]
            or sum(g.m > 0 for g in gold.values()) != denominators["macro_and_map"]):
        raise SystemExit("S1 真值的题号或分母与冻结口径不一致")
    per_task, total_counts = [], Counter()
    records = []
    file_rows = []
    for iid in expected:
        cls = classes[iid]
        r = by_iid.get(iid) or {}
        pred_raw, counts = project(r.get("found_related_locs") or {})
        total_counts.update(counts)
        pred = dedup(pred_raw)                     # 去重，不预截断
        pred_files = dedup(list(r.get("found_files") or []))
        gt = gold.get(iid)
        m = gt.m if gt else 0
        pt = {"iid": iid, "class": cls, "m": m, "n_pred_raw": len(pred_raw),
              "n_pred_dedup": len(pred), "n_dup_removed": len(pred_raw) - len(pred),
              "n_pred_files": len(pred_files), "loc_counts": dict(counts)}
        if gt is not None and cls == "ok":
            rec = R.evaluate_ranked(pred, gt.targets, ks=FAITHFUL.ks, iid=iid)
            recd = rec.as_dict()
            records.append(recd)
            pt["per_k"] = recd["per_k"]
            pt["full"] = recd["full"]
            fm = file_metrics(pred_files, gt.gold_files, FAITHFUL.ks)
            file_rows.append({"iid": iid, "m": m, **fm})
            pt["file_metrics"] = fm
        per_task.append(pt)

    # 只有完整批次才会自然得到冻结的全量分母。
    summary = RP.aggregate_ranked(records, ks=FAITHFUL.ks) if records else None
    pk10 = (summary["per_k"].get(10) or summary["per_k"].get("10") or {}) if summary else {}
    k10 = pk10.get("micro_recall")
    # 63 道多函数题的 All-hit@10
    multi = [r for r in records if int(r.get("m") or 0) > 1]
    multi_all_hit = (sum(1 for r in multi if (r["per_k"].get("10") or {}).get("all_hit") == 1) / len(multi)) if multi else None
    single = [r for r in records if int(r.get("m") or 0) == 1]
    file_mrr_mean = (sum(f["file_mrr"] for f in file_rows) / len(file_rows)) if file_rows else None
    file_hit = {str(k): (sum(f["file_hit_at_k"][str(k)] for f in file_rows) / len(file_rows)) if file_rows else None for k in FAITHFUL.ks}

    # G3 配对 McNemar（仅 complete 时执行）
    g3 = {"status": "NOT_EVALUATED", "reason": "批次未到 300 题全 ok=True，按协议 §8 禁止提前评分"}
    if complete:
        try:
            base_hits = baseline_hits_at_10(
                (json.loads(l) for l in lines_of(args.baseline) if l.strip()), gold)
            g3 = evaluate_g3(records, base_hits, k10)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            g3 = {"status": "NOT_EVALUATED", "reason": f"旧 P1 配对校验失败：{exc}"}

    metrics = {
        "formal": complete,
        "note": "全量定位评分" if complete else "过程快照 / 非正式，不得用于 G3（协议 §8）",
        "cohort": {"expected": len(expected), "unique": len(expected_set),
                   "n_rows_raw": len(raw), "dup_iids": dup_iids, "unknown_iids": unknown_iids,
                   "retried_iids": retried_iids,
                   "n_ok": n_ok, "n_request_failed": n_request_fail,
                   "n_exec_failed": n_exec_fail, "n_missing": n_missing},
        "denominators": summary["denominators"] if summary else dict.fromkeys(denominators, 0),
        "expected_denominators": denominators,
        "gold_split_lite300": {"m_gt0": 294, "m_eq1": 231, "m_gt1": 63},
        "loc_projection_counts": dict(total_counts),
        "n_scored_rows": len(records),
        "KS": list(FAITHFUL.ks),
        "summary": summary,
        "K10_micro_recall": k10,
        "all_hit_at_10_multi_63": multi_all_hit,
        "all_hit_at_10_single_231": (sum(1 for r in single if (r["per_k"].get("10") or {}).get("all_hit") == 1) / len(single)) if single else None,
        "file_mrr_mean": file_mrr_mean,
        "file_hit_at_k": file_hit,
        "G3": g3,
    }
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "per_task.jsonl").open("w", encoding="utf-8") as f:
        for t in per_task:
            f.write(json.dumps(t, ensure_ascii=False) + chr(10))
    (out / "metrics.txt").write_text(
        ("S5 全量定位评分" if complete else "S5 过程快照 / 非正式") + chr(10) +
        json.dumps(metrics, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps({"formal": complete, "n_ok": n_ok,
                      "n_request_failed": n_request_fail, "n_missing": n_missing,
                      "K10_micro_recall": k10, "G3": g3.get("status")}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
