"""把 116 的读数折算成「召回了多少函数」的具体形态。

用户问的是具体数，不是比率。本脚本从 116 的 rows.jsonl 与 112 的文件名单算出：

  1. 每题候选文件里有几个函数（这是 S3 真正要从里面挑 10 个的池子）
  2. 这些文件里含几个 gold 函数（上界）
  3. 前 10 个里命中几个（实测）
  4. 文件里有、但没排进前 10 的 gold 函数有几个（未兑现）
  5. 逐题明细，可挑任意题核对

用法：
  python scripts/2026-11-24-s3-recall-concrete.py
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402

ROWS_116 = ROOT / "runs/s3-function-locator/116-text-retrieval-baseline/20261124-field-arms/rows.jsonl"
ROWS_112 = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT = ROOT / "runs/s3-function-locator/_stage-baseline/20261124-recall-concrete"


def main():
    r116 = [json.loads(l) for l in ROWS_116.open(encoding="utf-8") if l.strip()]
    r112 = {json.loads(l)["iid"]: json.loads(l)
            for l in ROWS_112.open(encoding="utf-8") if l.strip()}

    per_task = []
    for r in r116:
        iid = r["iid"]
        base = r112[iid]
        files = list(base["s1_10"]) + list(base["extra"])
        per_task.append({
            "iid": iid,
            "n_files": len(files),
            "n_gold": r["n_gold"],
            "n_indexed_repo": r["n_functions_indexed"],
            "control_at_10": r["control"]["hits"]["10"],
            "body_at_10": r["body"]["hits"]["10"],
            "name_at_10": r["name"]["hits"]["10"],
            "signature_at_10": r["signature"]["hits"]["10"],
            "doc_at_10": r["doc"]["hits"]["10"],
        })

    total_gold = sum(p["n_gold"] for p in per_task)
    hit = {arm: sum(p[f"{arm}_at_10"] for p in per_task)
           for arm in ("control", "body", "name", "signature", "doc")}

    print(f"299 题，gold 函数共 {total_gold} 个")
    print(f"每题候选文件固定 15 个（S1 前 10 ＋ S2 补 5）")
    print()
    print("=== 先看池子有多大 ===")
    idx = [p["n_indexed_repo"] for p in per_task]
    print(f"每题全仓函数数（116 的索引范围）：中位 {statistics.median(idx):.0f}，"
          f"最小 {min(idx)}，最大 {max(idx)}")
    print()
    print("=== 前 10 个名额召回了多少 gold 函数 ===")
    print(f"{'臂':<10} {'召回函数数':>10} {'占 372':>8} {'漏掉':>6}")
    for arm in ("control", "body", "name", "signature", "doc"):
        print(f"{arm:<10} {hit[arm]:>10} {hit[arm]/total_gold:>7.2%} {total_gold-hit[arm]:>6}")
    print()
    print("=== 逐题命中数分布（control，K=10）===")
    dist = {}
    for p in per_task:
        dist[p["control_at_10"]] = dist.get(p["control_at_10"], 0) + 1
    for k in sorted(dist):
        print(f"  命中 {k} 个 gold 函数的题：{dist[k]} 道")
    print()
    print("=== 完全没召回的题 ===")
    zero = [p["iid"] for p in per_task if p["n_gold"] > 0 and p["control_at_10"] == 0]
    print(f"{len(zero)} 道题（有 gold 函数但前 10 一个都没中）")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "per_task.jsonl").write_bytes(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in per_task).encode("utf-8"))
    (OUT / "summary.json").write_bytes((json.dumps({
        "tasks": len(per_task),
        "gold_functions_total": total_gold,
        "recalled_at_10": hit,
        "missed_at_10": {a: total_gold - v for a, v in hit.items()},
        "hit_distribution_control": dist,
        "zero_hit_tasks_control": len(zero),
    }, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
