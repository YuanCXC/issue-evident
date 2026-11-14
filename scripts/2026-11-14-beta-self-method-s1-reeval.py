# -*- coding: utf-8 -*-
"""beta 自研方法 Lite300 预测 -> 本项目 S1 口径同条件重评。

只读引用 E:/Code_Personal/Subject/evident-beta 的 7 个 300 题预测批次，
不复制进本工作区、不调模型、不重跑、不读 patch/test_patch/FAIL_TO_PASS。

口径（本项目 2026-11-14 最终拍板，不得静默更改）：
  S1 gold (path, qname)，Micro 分母 372（Lite300 真实函数总数）
  Macro / MAP / MRR / NDCG 分母 294（m>0 可评价题）
  KS = (1,3,5,6,8,10,20)，主表 7 项，函数级 MRR 全排名 + @K
  pred = beta rankings.functions 的 (path, symbol) 有序列表

对照臂：
  - 7 个 beta 批次（iteration4/5/13/42-*，均为 beta 自研定位器的 300 题完整排名）
  - src/int2 真模型 P1（runs/locator/20261114T1530-p1-int2/rows.jsonl）
  - src/int2 零调用 P1（details.jsonl 的 candidate_keys[:10]）
  - 2x2 权威零调用 P1 基线（K=6 122/372 = 0.3280，仅作锚点核对）

身份边界：beta 的「最强/高分 flat / lite.json 正式主链」在 Lite300 上
没有 300 题正式产物（仅 40 题开发集与 60 题方案 A）；本脚本重评的是
beta 自研方法**确有完整 300 题排名**的历史批次，不是那两个子集。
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
from src.evaluation import ranking as R
from src.data.issues import lite_ids

BETA = Path("E:/Code_Personal/Subject/evident-beta")
BATCHES = [
    ("beta-iteration4-lite",  "exp/results/benchmark/iteration4-lite-report/results.jsonl"),
    ("beta-iteration4-rechk", "exp/results/benchmark/iteration4-lite-rechecked/results.jsonl"),
    ("beta-iteration5-lite",  "exp/results/benchmark/iteration5-lite-report/results.jsonl"),
    ("beta-iteration13-lite", "exp/results/benchmark/iteration13-lite-report/results.jsonl"),
    ("beta-iteration42-body", "exp/results/benchmark/iteration42-lite-body-report/results.jsonl"),
    ("beta-iteration42-ent",  "exp/results/benchmark/iteration42-lite-entity-report/results.jsonl"),
    ("beta-iteration42-span", "exp/results/benchmark/iteration42-lite-span-report/results.jsonl"),
]
INT2 = ROOT / "runs/locator/20261114T1530-p1-int2"
OUT = ROOT / "runs/baselines/20261114-beta-self-method-s1-reeval"
OUT.mkdir(parents=True, exist_ok=True)
KS = list(R.KS)
NL = chr(10)


def load_jsonl(path):
    out = {}
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            iid = d.get("iid") or d.get("instance_id")
            if iid:
                out[iid] = d
    return out


def beta_pred(d):
    r = d.get("rankings") or {}
    fs = r.get("functions") or []
    seen = set()
    out = []
    for x in fs:
        k = (x.get("path"), x.get("symbol"))
        if k[0] and k[1] and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def main():
    iids = sorted(lite_ids())
    gm = G.load_gold(iids=iids)
    gold_total = sum(len(gm[i].targets) for i in iids if i in gm)
    n_evaluable = sum(1 for i in iids if i in gm and gm[i].targets)
    print("Lite300 iids=%d  gold_total=%d  n_evaluable=%d" % (len(iids), gold_total, n_evaluable))

    # ---- 对照臂构造 ----
    arms = {}
    for name, rel in BATCHES:
        p = BETA / rel
        if not p.exists():
            print("  [skip] 缺失 %s" % p)
            continue
        rows = load_jsonl(p)
        preds = {i: beta_pred(rows[i]) for i in iids if i in rows}
        arms[name] = {"preds": preds, "source": str(p),
                      "n_pred": len(preds), "kind": "beta-self"}
        print("  %-26s n=%d  avg_len=%.1f" % (
            name, len(preds),
            sum(len(v) for v in preds.values()) / max(1, len(preds))))

    rows_int2 = load_jsonl(INT2 / "rows.jsonl")
    details = load_jsonl(INT2 / "details.jsonl")
    arms["src-int2-model-P1"] = {
        "preds": {i: [tuple(p) for p in (rows_int2[i].get("pred") or [])]
                  for i in iids if i in rows_int2},
        "source": str(INT2 / "rows.jsonl"), "kind": "src-real-model",
        "n_pred": sum(1 for i in iids if i in rows_int2)}
    arms["src-int2-zerocall-P1"] = {
        "preds": {i: [tuple(k) for k in ((details[i].get("interim") or {}).get("candidate_keys") or [])[:10]]
                  for i in iids if i in details},
        "source": str(INT2 / "details.jsonl"), "kind": "src-zerocall",
        "n_pred": sum(1 for i in iids if i in details)}

    # ---- 逐臂重评 ----
    result = {
        "meta": {
            "source": "beta self-method Lite300 predictions, S1 re-evaluation (read-only, no model, no rerun)",
            "beta_root": str(BETA),
            "gold_key": G.GOLD_KEY,
            "lite_iids": len(iids), "gold_total": gold_total,
            "n_evaluable": n_evaluable, "n_non_evaluable": len(iids) - n_evaluable,
            "ks": KS, "micro_denominator": gold_total, "hit_denominator": n_evaluable,
            "beta_pred_field": "rankings.functions -> (path, symbol)",
            "identity_boundary": "beta 高分 flat / lite.json 正式主链无 300 题产物；"
                                "本表重评的是 beta 自研方法确有 300 题完整排名之历史批次",
            "no_mixing": "beta 原件只读引用，未复制进本工作区；beta 自身 localization-ranking-v3 "
                         "成绩不进本表、不与主表混算",
        },
        "arms": {},
    }
    per_task = {}

    for name, arm in arms.items():
        preds = arm["preds"]
        ranked_rows = []
        micro = {k: 0 for k in KS}
        hit_tasks = {k: 0 for k in KS}
        file_hit = {k: 0 for k in (1, 5, 6, 10, 20)}
        mrr_full_sum = 0.0
        map_sum = {k: 0.0 for k in KS}
        mrr_sum = {k: 0.0 for k in KS}
        ndcg_sum = {k: 0.0 for k in KS}
        n_eval = 0
        per_task[name] = []
        for iid in iids:
            gt = gm.get(iid)
            targets = list(gt.targets) if gt else []
            gfiles = list(gt.gold_files) if gt else []
            pred = preds.get(iid, [])
            ev = R.evaluate_ranked(pred, targets, ks=KS, iid=iid)
            ranked_rows.append(ev.as_dict())
            if targets:
                n_eval += 1
                for k in KS:
                    micro[k] += ev.per_k[k]["hits"]
                    if ev.per_k[k]["hit"]:
                        hit_tasks[k] += 1
                    map_sum[k] += ev.per_k[k]["ap"]
                    mrr_sum[k] += ev.per_k[k]["mrr"]
                    ndcg_sum[k] += ev.per_k[k]["ndcg"]
                mrr_full_sum += ev.full.get("mrr_full") or 0.0
            for k in file_hit:
                if gfiles and any(p[0] in set(gfiles) for p in pred[:k]):
                    file_hit[k] += 1
            per_task[name].append({
                "iid": iid, "m": len(targets), "pred_len": len(pred),
                "k10_hits": ev.per_k[10]["hits"] if targets else None,
                "k10_hit": ev.per_k[10]["hit"] if targets else None,
            })
        agg = {
            "source": arm["source"], "kind": arm["kind"], "n_pred_tasks": arm["n_pred"],
            "micro_recall": {str(k): round(micro[k] / gold_total, 6) for k in KS},
            "micro_hits": {str(k): micro[k] for k in KS},
            "hit_rate_294": {str(k): round(hit_tasks[k] / n_evaluable, 6) for k in KS},
            "map_294": {str(k): round(map_sum[k] / n_evaluable, 6) for k in KS},
            "mrr_at_k_294": {str(k): round(mrr_sum[k] / n_evaluable, 6) for k in KS},
            "ndcg_at_k_294": {str(k): round(ndcg_sum[k] / n_evaluable, 6) for k in KS},
            "mrr_full_294": round(mrr_full_sum / n_evaluable, 6),
            "file_hit_rate_300": {str(k): round(file_hit[k] / len(iids), 6) for k in file_hit},
        }
        result["arms"][name] = agg
        print("  %-26s K6=%.4f K10=%.4f K20=%.4f  MRRfull=%.4f  FileHit@5=%.4f" % (
            name, agg["micro_recall"]["6"], agg["micro_recall"]["10"],
            agg["micro_recall"]["20"], agg["mrr_full_294"],
            agg["file_hit_rate_300"]["5"]))

    # 锚点核对：src-int2-zerocall-P1 应 = 144/372 = 0.387097
    z = result["arms"]["src-int2-zerocall-P1"]["micro_hits"]["10"]
    print(chr(10) + "锚点核对：src 零调用 P1 K=10 = %d/372 = %.6f（权威 2x2 = 144/372 = 0.387097）%s"
          % (z, z / gold_total, "PASS" if z == 144 else "FAIL"))

    (OUT / "reeval.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "per_task.jsonl").write_text(
        NL.join(json.dumps({"arm": a, **x}, ensure_ascii=False)
                for a, xs in per_task.items() for x in xs) + NL,
        encoding="utf-8")

    # 人读主表
    lines = [
        "# beta 自研方法 Lite300 预测 · 本项目 S1 口径重评",
        "",
        "gold_total=%d  可评价=%d  Micro 分母=%d  Hit 分母=%d  K=%s" % (
            gold_total, n_evaluable, gold_total, n_evaluable, KS),
        "",
        "beta 原件只读引用，未复制；beta 自身 v3 成绩不进本表；零模型、零重跑。",
        "",
        "## Micro Recall（分母 372）",
        "",
        "| 臂 | K=1 | K=3 | K=5 | K=6 | K=8 | K=10 | K=20 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, a in result["arms"].items():
        lines.append("| %s | %s |" % (name, " | ".join(
            "%.4f" % a["micro_recall"][str(k)] for k in KS)))
    lines.extend(["", "## 全排名 MRR（分母 294）与文件级 Hit@5（分母 300）", "",
                  "| 臂 | MRR full | File Hit@5 | 类型 |", "|---|---|---|---|"])
    for name, a in result["arms"].items():
        lines.append("| %s | %.4f | %.4f | %s |" % (
            name, a["mrr_full_294"], a["file_hit_rate_300"]["5"], a["kind"]))
    (OUT / "reeval.txt").write_text(NL.join(lines) + NL, encoding="utf-8")
    print(chr(10) + "写出 %s / %s / %s" % (OUT / "reeval.json", OUT / "reeval.txt", OUT / "per_task.jsonl"))


if __name__ == "__main__":
    main()
