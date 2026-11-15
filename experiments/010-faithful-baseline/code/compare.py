# -*- coding: utf-8 -*-
"""S5：把作者 loc_outputs 投影到本项目 S1 口径并用既有评价协议算指标。

边界：
- 只读作者输出与 src/evaluation/gold.py 的 S1 gold；不改 gold、不改口径。
- 作者 found_related_locs 为 {path: ["function: Q", "class: X", "line: N", ...]}。
- 投影：function: Q -> (path, Q)；class: 不产生函数级候选（S1 取最小命中符号，
  类不是 qname）；line: 需作者 entity_at / span 工具，本工作区无，故如实跳过并计数。
- 文件级预测取 found_files；函数级预测按 dict 出现顺序展开。
- 输出 schema 与 20261114T1530-p1-int2/metrics-final 一致。
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
import sys
sys.path.insert(0, str(ROOT))
from src.config.paths import PATHS  # noqa: E402
from src.config.faithful import FAITHFUL  # noqa: E402
from src.evaluation import gold as G  # noqa: E402
from src.evaluation import ranking as R  # noqa: E402  # 新协议
from src.evaluation import report as RP  # noqa: E402


def project(related: dict) -> tuple:
    """返回 (函数级预测序, 跳过的行/类 loc 数)。"""
    pred, skipped = [], 0
    if not isinstance(related, dict):
        return pred, skipped
    for path, locs in related.items():
        if isinstance(locs, str):
            locs = [locs]
        for item in locs or []:
            for line in str(item).splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("function:"):
                    q = line.split(":", 1)[1].strip()
                    pred.append((path, q))
                elif line.startswith("class:"):
                    skipped += 1
                elif line.startswith("line:"):
                    skipped += 1
                else:
                    skipped += 1
    return pred, skipped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loc", required=True, help="作者 loc_outputs.jsonl(.gz)")
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)

    def lines_of(p):
        p = Path(p)
        if p.suffix == ".gz":
            import gzip
            return [l for l in gzip.open(p, "rt", encoding="utf-8")]
        return p.read_text(encoding="utf-8").splitlines()

    rows = [json.loads(l) for l in lines_of(args.loc) if l.strip()]
    gold = G.load_gold()

    per_task, n_skipped = [], 0
    for r in rows:
        iid = r["instance_id"]
        pred, skipped = project(r.get("found_related_locs") or {})
        n_skipped += skipped
        gt = gold.get(iid)
        per_task.append({
            "iid": iid,
            "pred": pred[:FAITHFUL.output_top_k],
            "pred_files": (r.get("found_files") or [])[:FAITHFUL.output_top_k],
            "m": gt.m if gt else 0,
            "skipped_locs": skipped,
        })

    # 用新协议算主指标（aggregate_ranked）
    records = []
    for t in per_task:
        gt = gold.get(t["iid"])
        if gt is None:
            continue
        rec = R.evaluate_ranked(t["pred"], gt.targets, ks=FAITHFUL.ks, iid=t["iid"])
        records.append(rec.as_dict())

    summary = RP.aggregate_ranked(records, gold_total=FAITHFUL.micro_denominator)
    metrics = {
        "n_rows": len(rows),
        "n_with_gold": len(records),
        "gold_total": FAITHFUL.micro_denominator,
        "n_evaluable": FAITHFUL.macro_denominator,
        "n_skipped_locs": n_skipped,
        "KS": list(FAITHFUL.ks),
        "HISTORICAL_KS": list(FAITHFUL.historical_ks),
        "summary": summary,
        "caliber_note": "作者 loc_outputs 投影到 S1；line:/class: 位置因缺作者 span 工具跳过，属口径边界，非漏算",
    }
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "per_task.jsonl").open("w", encoding="utf-8") as f:
        for t in per_task:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    (out / "metrics.txt").write_text(
        "S5 同口径评测\n" + json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"n_rows": metrics["n_rows"], "n_with_gold": metrics["n_with_gold"],
                      "n_skipped_locs": n_skipped}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
