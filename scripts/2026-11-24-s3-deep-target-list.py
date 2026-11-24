"""列出「原第 20 名之后、且出现在已保存路径候选里」的目标，逐个核对是否为改写函数。

用法：
  python scripts/2026-11-24-s3-deep-target-list.py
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
    "edl", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)

RUN = ROOT / "runs/s3-function-locator/119-behavior-attribution/20261124-candidates/rows.jsonl"
WIDTH = 50


def main():
    gold = E.load_gold(P0.lite_ids())
    rows = [json.loads(l) for l in RUN.open(encoding="utf-8") if l.strip()]

    print(f"{'题':<38} {'目标函数':<38} {'BM25':>6} {'改写名次':>10}")
    print("-" * 96)
    found = []
    for r in rows:
        iid = r["iid"]
        tgt = {tuple(t) for t in (gold[iid].get("targets") or [])}
        rank = {tuple(v): i + 1 for i, v in enumerate(r["a"])}
        n_path = min(r["n_path"], WIDTH)
        path_set = {tuple(v) for v in r["b"][:n_path]}
        rr = list(r["rewrite_ranks"])
        for t in sorted(tgt):
            pos = rank.get(t)
            if pos is not None and pos <= 20:
                continue
            if pos is None and t not in path_set:
                continue
            if t not in path_set:
                continue
            is_rw = pos is not None and pos in rr
            found.append((iid, t, pos, rr, is_rw))
            print(f"{iid:<38} {t[1]:<38} {str(pos):>6} {str(rr[:6]):>10}"
                  f"  改写={is_rw}")
    print("-" * 96)
    print(f"合计 {len(found)} 个；其中被标为改写函数的 "
          f"{sum(1 for x in found if x[4])} 个")


if __name__ == "__main__":
    main()
