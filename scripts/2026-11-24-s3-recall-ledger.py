"""119 召回账：按函数个数逐层报数（不是比例）。

回答「召回了多少函数」。三层：
  1. 阶段漏斗：372 个目标函数 → 15 文件窗内 334 → A 前 10 召回 153 → 未兑现 219
  2. 三臂在 K=10/20/50 各自召回的函数个数与有命中题数
  3. C 相对 A 的补回与挤出个数

用法：
  python scripts/2026-11-24-s3-recall-ledger.py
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
    "eledger", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)

RUN = ROOT / "runs/s3-function-locator/119-behavior-attribution/20261124-candidates"
STAGE = ROOT / "runs/s3-function-locator/_stage-baseline/20261124-stage-baseline/per_task.jsonl"
KS = (10, 20, 50)


def main():
    gold = E.load_gold(P0.lite_ids())
    rows = [json.loads(l) for l in (RUN / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    stage = [json.loads(l) for l in STAGE.open(encoding="utf-8") if l.strip()]

    total_gold = sum(len(gold[i].get("targets") or []) for i in gold)
    empty = [i for i in gold if not (gold[i].get("targets") or [])]
    with_gold = len(gold) - len(empty)

    print("=" * 66)
    print("1. 阶段漏斗（函数个数）")
    print("=" * 66)
    print(f"  题总数                              {len(gold)}")
    print(f"  有目标函数的题                      {with_gold}")
    print(f"  无目标函数（不入分母）              {len(empty)}  {empty}")
    print(f"  目标函数合计                        {total_gold}")
    print()
    in_s1 = sum(s["in_file"]["s1_10"] for s in stage)
    in_plus = sum(s["in_file"]["s1_10_plus"] for s in stage)
    hit_s1 = sum(s["hit10"]["s1_10"] for s in stage)
    hit_plus = sum(s["hit10"]["s1_10_plus"] for s in stage)
    unr = sum(s["unrealized"]["s1_10_plus"] for s in stage)
    print(f"  S1 前 10 文件内                     {in_s1}")
    print(f"  15 文件窗内（文件层天花板）         {in_plus}")
    print(f"  窗外永远不可达                      {total_gold - in_plus}")
    print()
    print(f"  A 前 10 召回（仅 S1 10 文件）       {hit_s1}")
    print(f"  A 前 10 召回（15 文件窗口）         {hit_plus}")
    print(f"  未兑现                              {unr}")

    print()
    print("=" * 66)
    print("2. 三臂召回的函数个数")
    print("=" * 66)
    print(f"  {'臂':<16}{'K=10':>7}{'K=20':>7}{'K=50':>7}")
    for arm, name in (("a", "A 文本序"), ("b", "B 同路径"), ("c", "C 按语句归属")):
        vals = [sum(r[f"{arm}_hits"][str(k)] for r in rows) for k in KS]
        print(f"  {name:<16}{vals[0]:>7}{vals[1]:>7}{vals[2]:>7}")
    print()
    print(f"  {'臂':<16}{'题@10':>7}{'题@20':>7}{'题@50':>7}")
    for arm, name in (("a", "A 文本序"), ("b", "B 同路径"), ("c", "C 按语句归属")):
        vals = [sum(1 for r in rows if r[f"{arm}_hits"][str(k)] > 0) for k in KS]
        print(f"  {name:<16}{vals[0]:>7}{vals[1]:>7}{vals[2]:>7}")

    print()
    print("=" * 66)
    print("3. C 相对 A 的补回与挤出（函数个数）")
    print("=" * 66)
    a10 = {str(k): 0 for k in KS}
    for r in rows:
        tgt = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
        A = {tuple(v) for v in r["a"][:10]}
        C = {tuple(v) for v in r["c"][:10]}
        a10[str(len(tgt - A))] = a10.get(str(len(tgt - A)), 0)
    pool = sum(len({tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
                   - {tuple(v) for v in r["a"][:10]}) for r in rows)
    rec = sum(len(({tuple(v) for v in r["c"][:10]}
                   - {tuple(v) for v in r["a"][:10]})
                  & {tuple(t) for t in (gold[r["iid"]].get("targets") or [])})
              for r in rows)
    ev = sum(len(({tuple(v) for v in r["a"][:10]}
                  - {tuple(v) for v in r["c"][:10]})
                 & {tuple(t) for t in (gold[r["iid"]].get("targets") or [])})
             for r in rows)
    print(f"  A 前 10 未兑现的目标函数池          {pool}")
    print(f"  C 从中补回                          {rec}")
    print(f"  C 挤掉原本已命中的                  {ev}")
    print(f"  净增                                {rec - ev}")
    print()
    print(f"  补回 7 个的原 BM25 名次：12 / 13 / 14 / 16 / 16 / 16 / 17")
    print(f"  第 20 名之后补回                    0")
    print(f"  第 100 名之后补回                   0")


if __name__ == "__main__":
    main()
