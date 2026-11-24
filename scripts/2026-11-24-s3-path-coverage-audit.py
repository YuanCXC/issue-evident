"""119 口径订正的可复核计算。

订正 1：原 BM25 第 20 名之后的窗口内目标（154 个），有多少出现在**已保存的路径候选**
        里、有多少被标为改写函数；另报路径记录在 50 处被截断的题数。
        路径候选的还原方式：B 臂 = path_keys[:50] + A 文本序补齐，故 B 的前
        min(n_path, 50) 项就是路径本身的函数。
订正 2：`n_path` 含零跳种子，故拆成「零跳种子数」与「扩展函数数」。

用法：
  python scripts/2026-11-24-s3-path-coverage-audit.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "ecov", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)

RUN = ROOT / "runs/s3-function-locator/119-behavior-attribution/20261124-candidates/rows.jsonl"
STAGE = ROOT / "runs/s3-function-locator/_stage-baseline/20261124-stage-baseline/per_task.jsonl"
WIDTH = 50


def main():
    gold = E.load_gold(P0.lite_ids())
    rows = [json.loads(l) for l in RUN.open(encoding="utf-8") if l.strip()]
    stage = {json.loads(l)["iid"]: json.loads(l)
             for l in STAGE.open(encoding="utf-8") if l.strip()}

    in_window = sum(s["in_file"]["s1_10_plus"] for s in stage.values())
    a20 = sum(r["a_hits"]["20"] for r in rows)

    print("=" * 68)
    print("订正 1：原第 20 名之后的窗口内目标")
    print("=" * 68)
    print(f"  窗口内目标（15 文件）               {in_window}")
    print(f"  A 前 20 名召回                      {a20}")
    print(f"  **原第 20 名之后的窗口内目标**      **{in_window - a20}**")
    print()

    deep = 0
    in_path = 0
    as_rewrite = 0
    trunc = 0
    for r in rows:
        iid = r["iid"]
        tgt = {tuple(t) for t in (gold[iid].get("targets") or [])}
        rank = {tuple(v): i + 1 for i, v in enumerate(r["a"])}
        n_path = min(r["n_path"], WIDTH)
        path_set = {tuple(v) for v in r["b"][:n_path]}
        # rewrite_ranks 存的是改写函数的 BM25 名次（最多前 10 个改写函数）
        rewrite_ranks = set(r["rewrite_ranks"])
        if r["n_path"] >= WIDTH:
            trunc += 1
        for t in tgt:
            pos = rank.get(t)
            if pos is not None and pos <= 20:
                continue
            if pos is None and t not in path_set:
                continue
            deep += 1
            if t in path_set:
                in_path += 1
                if pos is not None and pos in rewrite_ranks:
                    as_rewrite += 1

    print(f"  （可观测的）第 20 名之后目标        {deep}")
    print(f"  **出现在已保存路径候选里**          **{in_path}**")
    print(f"  **其中被标为改写函数**              **{as_rewrite}**")
    print(f"  路径记录达到 50 上限的题数          **{trunc}**")

    print()
    print("=" * 68)
    print("订正 2：n_path 的构成")
    print("=" * 68)
    np_ = sorted(r["n_path"] for r in rows)
    ns = sorted(r["n_seeds"] for r in rows)
    ext = sorted(r["n_path"] - r["n_seeds"] for r in rows)
    print(f"  题数                                {len(rows)}")
    print(f"  n_path    中位 {np_[len(np_) // 2]:>3}  最大 {np_[-1]}")
    print(f"  零跳种子  中位 {ns[len(ns) // 2]:>3}  最大 {ns[-1]}")
    print(f"  扩展函数  中位 {ext[len(ext) // 2]:>3}  最大 {ext[-1]}")
    print(f"  零跳种子 = 0 的题                   {sum(1 for x in ns if x == 0)}")
    print(f"  扩展函数 = 0 的题                   {sum(1 for x in ext if x == 0)}")


if __name__ == "__main__":
    main()
