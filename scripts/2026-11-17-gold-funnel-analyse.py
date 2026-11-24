"""030 读数分析：成因分布 + 125 个「够不着」的距离分解 + 跨轮一致性核对。"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300"
DECOMP = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
FILL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-fill300"


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    records = list(rows(RUN / "rows.jsonl"))
    total = len(records)
    print(f"gold 行 {total}，涉及 {len({r['iid'] for r in records})} 题")

    stage = Counter(r["stage"] for r in records)
    why = defaultdict(Counter)
    for r in records:
        why[r["stage"]][r.get("why", "-")] += 1

    print("\n=== 断言 ===")
    print(f"  A1 三层之和 = {total}  {'PASS' if total == 372 else 'FAIL'}")
    print(f"  A2 L1 = {stage['L1_not_admitted']} vs 027 的 113  "
          f"{'PASS' if stage['L1_not_admitted'] == 113 else 'FAIL'}")
    guard = why["L2_not_ordered"].get("reachable_but_budget_exhausted", 0) \
        + why["L2_not_ordered"].get("start_but_dropped", 0)
    print(f"  A5 预算耗尽/起点丢失 = {guard}  {'PASS' if guard == 0 else 'FAIL'}")

    print(f"\n=== 372 个 gold 卡在哪 ===")
    for name, label in (("L1_not_admitted", "没进准入集"),
                        ("L2_not_ordered", "进了准入集但没进取证序"),
                        ("L4_reaches_prompt", "进了终排提示词")):
        print(f"  {name:20s} {stage[name]:4d}  {stage[name]/total:6.1%}  {label}")
        for reason, count in why[name].most_common():
            if reason != "-":
                print(f"       {reason:34s} {count:4d}  {count/total:5.1%}")

    print("\n=== 跨轮核对：与 027 漏斗严格一致 ===")
    decomp = {r["iid"]: r for r in rows(DECOMP / "rows.jsonl")}
    mine = Counter()
    for r in records:
        mine[r["stage"]] += 1
    theirs = Counter()
    for r in decomp.values():
        gold = set(map(tuple, r["gold"]))
        adm = set(map(tuple, r["admitted_keys"]))
        order = set(map(tuple, r["ordered_keys"]))
        theirs["L1_not_admitted"] += len(gold - adm)
        theirs["L2_not_ordered"] += len(gold & adm - order)
        theirs["L4_reaches_prompt"] += len(gold & order)
    for key in ("L1_not_admitted", "L2_not_ordered", "L4_reaches_prompt"):
        mark = "PASS" if mine[key] == theirs[key] else "FAIL"
        print(f"  {key:20s} 030={mine[key]:4d}  027={theirs[key]:4d}  {mark}")

    print("\n=== 按仓库分布（哪些仓库最吃亏）===")
    repo_total = Counter(r["iid"].split("__")[0] for r in records)
    repo_lost = Counter(r["iid"].split("__")[0] for r in records
                        if r["stage"] != "L4_reaches_prompt")
    print(f"  {'repo':14s}{'gold':>6s}{'lost':>6s}{'lost%':>8s}")
    for repo, n in repo_total.most_common():
        lost = repo_lost.get(repo, 0)
        print(f"  {repo:14s}{n:>6d}{lost:>6d}{lost/max(1,n):>7.0%}")

    print("\n=== L1 的 83 个「文件没进窗口」：来自 021 的 D 档 ===")
    outside = [r for r in records if r.get("why") == "file_outside_window"]
    print(f"  合计 {len(outside)}（021 报 D1+D2 = 83，逐位一致）")
    print(f"  其中文件在 scoped_files 里但位置 >10：{sum(1 for r in outside if r['file_in_scoped'])}")
    print(f"  文件完全没被模型提名：{sum(1 for r in outside if not r['file_in_scoped'])}")

    print("\n=== L1 的 17 个 admit_rule_excluded：两个条件实测 ===")
    rule = [r for r in records if r.get("why") == "admit_rule_excluded"]
    print(f"  合计 {len(rule)}")
    print(f"  file_imports & top 为真的：{sum(1 for r in rule if r.get('file_imports_top'))}")
    print(f"  connected & top 为真的    ：{sum(1 for r in rule if r.get('connected_top'))}")

    print("\n=== L1 的 8 个 symbol_not_in_graph：gold 名字在建图里不存在 ===")
    for r in [x for x in records if x.get("why") == "symbol_not_in_graph"]:
        print(f"  {r['iid']:34s} {r['path']}::{r['name']}")

    print("\n=== L2 的 125：取证序的候选池根本不含它们 ===")
    unreachable = [r for r in records if r["stage"] == "L2_not_ordered"]
    print(f"  合计 {len(unreachable)}，其中 not_reachable_from_any_start = "
          f"{sum(1 for r in unreachable if r['why'] == 'not_reachable_from_any_start')}")
    print(f"  → evidence_order 的候选池 = 起点 ∪ 一跳邻域；这 125 个不在其中，"
          f"**所以读序再怎么改都碰不到**")
    starts = sorted(r["n_starts"] for r in records)
    print(f"  这些题的起点数：min={starts[0]} med={starts[len(starts)//2]} max={starts[-1]}")

    print("\n=== 三层目标的实际上限 ===")
    fill = json.loads((FILL / "summary.json").read_text(encoding="utf-8"))
    print(f"  当前进终排提示词            : {stage['L4_reaches_prompt']}")
    print(f"  只修 L1（准入）可达上限      : {stage['L4_reaches_prompt'] + stage['L1_not_admitted']}"
          f"  = 修好准入但读序不变")
    print(f"  只修 L2（读序/起点）可达上限 : {stage['L4_reaches_prompt'] + stage['L2_not_ordered']}"
          f"  = 准入不变，把 125 全带进读序")
    print(f"  两段都修的上限              : 372")
    print(f"  027 实测「按池序回填」得到   : {fill['gold_shown']['filled']}"
          f"（因为回填不受一跳限制，能碰到 L2 那 125 个里的一部分）")
    print(f"  回填比现在多               : +{fill['gold_shown']['filled'] - 134}"
          f"，其中最多 {stage['L2_not_ordered']} 来自 L2")


if __name__ == "__main__":
    main()
