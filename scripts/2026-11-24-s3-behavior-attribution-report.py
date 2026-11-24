"""119 报告用分析：C 相对 B 多带进/挤出哪些目标，按原 BM25 名次分桶。

主比较是 C 对 B。B 臂把路径函数按原文本序塞进候选，C 臂把改写函数提到前面。二者共用同一
条路径，差别只在「谁进候选、按什么顺序」。本脚本按原 BM25 名次分桶，重点单报第 20 名之后
的新增。

用法：
  python scripts/2026-11-24-s3-behavior-attribution-report.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import importlib.util  # noqa: E402

import pool as P0  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "e119r", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)

RUN = ROOT / "runs/s3-function-locator/119-behavior-attribution/20261124-candidates"


def main():
    rows = [json.loads(l) for l in (RUN / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(P0.lite_ids())

    for pair in (("c", "b"), ("b", "a"), ("c", "a")):
        x, y = pair
        print("=" * 72)
        print(f"{x.upper()} 对 {y.upper()}")
        print("=" * 72)
        for k in (10, 20, 50):
            new, lost = [], []
            for r in rows:
                tgt = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
                X = {tuple(v) for v in r[x][:k]}
                Y = {tuple(v) for v in r[y][:k]}
                new += [(r["iid"], t) for t in (X - Y) & tgt]
                lost += [(r["iid"], t) for t in (Y - X) & tgt]
            print(f"  K={k:<3} 新增 {len(new):>3}  挤出 {len(lost):>3}  净 {len(new)-len(lost):>+4}")
        print()

    # 重点：C 对 B 新增目标的原 BM25 名次分桶
    print("=" * 72)
    print("C 对 B 新增目标的原 BM25 名次分布（K=50）")
    print("=" * 72)
    rank = {}
    for r in rows:
        # 原 BM25 名次需要从 A 的完整序重建；rows 里只存了前 50，用 A 的位置近似
        for i, key in enumerate(r["a"]):
            rank[(r["iid"], tuple(key))] = i + 1
    buckets = Counter()
    detail = []
    for r in rows:
        tgt = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
        X = {tuple(v) for v in r["c"]}
        Y = {tuple(v) for v in r["b"]}
        for t in (X - Y) & tgt:
            pos = next((i + 1 for i, v in enumerate(r["a"]) if tuple(v) == t), None)
            key = "未进 A 前 50" if pos is None else (
                "1-10" if pos <= 10 else "11-20" if pos <= 20 else "21-50")
            buckets[key] += 1
            detail.append({"iid": r["iid"], "target": list(t), "a_rank": pos,
                           "bucket": key})
    for b in ("1-10", "11-20", "21-50", "未进 A 前 50"):
        print(f"  {b:<14} {buckets.get(b, 0)}")
    print(f"\n  合计 {sum(buckets.values())}")
    print()
    print("  明细（前 30 条）：")
    for d in detail[:30]:
        print(f"    {d['iid']:<38} A 名次 {d['a_rank']}  {d['target'][0]}::{d['target'][1]}")

    (RUN / "c_vs_b_detail.json").write_bytes(
        (json.dumps({"buckets": dict(buckets), "detail": detail},
                    indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(f"\nwrote {(RUN / 'c_vs_b_detail.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
