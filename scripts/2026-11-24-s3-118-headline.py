"""118 头部读数：规则的精确率、可用机会、以及它落在哪个区间。

三件事：
  1. 规则给出的提名与 gold 的关系（精确率）
  2. 这批题里「规则能救」的空位有多少（B/C 与 A 的差异能不能存在）
  3. 这 5 道适用题落在 116/117 已定义的哪个区间（A 已命中 / 181 个未兑现）

用法：
  python scripts/2026-11-24-s3-118-headline.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import importlib.util  # noqa: E402

import pool as P0  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "e118", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)

TRACE = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-trace/trace.json"
ARMS = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-arms/rows.jsonl"
STAGE = ROOT / "runs/s3-function-locator/_stage-baseline/20261124-stage-baseline/per_task.jsonl"


def main():
    trace = {r["iid"]: r for r in json.loads(TRACE.read_text(encoding="utf-8"))}
    arms = {json.loads(l)["iid"]: json.loads(l)
            for l in ARMS.open(encoding="utf-8") if l.strip()}
    stage = {json.loads(l)["iid"]: json.loads(l)
             for l in STAGE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())

    print("=" * 74)
    print("1. 规则的精确率")
    print("=" * 74)
    located = [i for i, t in trace.items() if t["settle"].get("status") == "located"]
    hit = 0
    for iid in located:
        t = trace[iid]
        g = {tuple(x) for x in (gold[iid].get("targets") or [])}
        c = (t["settle"]["path"], t["settle"]["qname"])
        ok = c in g
        hit += ok
        print(f"  {iid:<38} 提名 = gold ? {ok}")
    print(f"\n  提名命中 gold: {hit}/{len(located)}")

    print()
    print("=" * 74)
    print("2. 可替换机会（B/C 与 A 的差异能不能存在）")
    print("=" * 74)
    print(f"  {'题':<38} {'C 名次':>7} {'在 A 前 10 内':>13}")
    for iid in located:
        r = arms[iid]
        print(f"  {iid:<38} {r['c_rank']:>7} {str(r['c_rank'] <= 10):>13}")
    swappable = sum(1 for i in located if arms[i]["c_rank"] > 10)
    print(f"\n  可替换（C 在 A 前 10 之外）: {swappable}/{len(located)}")

    print()
    print("=" * 74)
    print("3. 5 道适用题落在 116/117 的哪个区间")
    print("=" * 74)
    buckets = {"A 前 10 已有命中": 0, "A 前 10 全空（181 未兑现区）": 0}
    for iid in trace:
        s = stage[iid]
        a_hit = s["hit10"]["s1_10_plus"]
        b = "A 前 10 已有命中" if a_hit > 0 else "A 前 10 全空（181 未兑现区）"
        buckets[b] += 1
        print(f"  {iid:<38} A K10 命中 {a_hit}  → {b}")
    print()
    for k, v in buckets.items():
        print(f"  {k}: {v} 道")

    print()
    print("=" * 74)
    print("4. 汇总")
    print("=" * 74)
    total = len(arms)
    print(f"  全部题                 {total}")
    print(f"  issue 满足三条判据     5  ({5/total:.2%})")
    print(f"  两路绑定到唯一语句     4  ({4/total:.2%})")
    print(f"  提名命中 gold          {hit} / {len(located)}")
    print(f"  提名在 A 前 10 之外    {swappable} / {len(located)}")


if __name__ == "__main__":
    main()
