"""115 诊断：去重规则是否有可能改变前 10 成员。

规则只在「出处重复的纯转发函数」上触发，而它只在被下沉的函数原本位于前 10 时
才可能改变命中数。本脚本从 115 的 rows.jsonl 读出三件事：

  1. 触发题数、下沉函数数、纯转发函数数（已有 summary.json）
  2. **被下沉的函数里有几个原本在前 10**——这是规则能不能改变读数的上界
  3. 分组键是否跨文件误配：`(被调名, 实参)` 不解析到仓内符号时，
     两个不同文件转发到同一个库函数会被并成一组

用法：
  python scripts/2026-11-24-s3-dedup-diagnostic.py
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s3-function-locator/115-evidence-dedup/20261124-forwarder-dedup"


def main():
    rows = [json.loads(l) for l in (RUN / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    print(f"tasks {len(rows)}")

    demoted_total = sum(r["stats"]["demoted"] for r in rows)
    forwarders = sum(r["stats"]["pure_forwarders"] for r in rows)
    cands = sum(r["stats"]["candidates"] for r in rows)
    print(f"candidates {cands}  pure forwarders {forwarders} "
          f"({forwarders / max(1, cands):.4%})  demoted {demoted_total}")

    # 被下沉的函数原本的名次分布
    ranks = []
    for r in rows:
        base = r["gold_rank_base"]
        for iid_key, g in r.get("gold_rank_base", {}).items():
            pass
        for g in r["stats"]["groups_fired"]:
            for member in g["members"]:
                if member != g["kept"]:
                    ranks.append((r["iid"], tuple(member), g["key"]))
    print(f"\ndemoted member records {len(ranks)}")

    # 直接统计：原本在前 10 的函数里有多少个是「出处重复组的非首个成员」
    # rows 里没有存 base 前 10 的成员列，只能从 gold_rank 反推——不够。
    # 因此这里报告的是上界判据：分组里的被下沉成员是否有任何一个属于 gold。
    gold_hits = 0
    for r in rows:
        gs = set(r["gold_rank_base"])
        for g in r["stats"]["groups_fired"]:
            for member in g["members"]:
                if member != g["kept"] and f"{member[0]}::{member[1]}" in gs:
                    gold_hits += 1
    print(f"demoted members that are gold functions: {gold_hits}")

    # 分组键形态：被调名里有没有点（跨文件/库函数）
    dotted = 0
    plain = 0
    for r in rows:
        for g in r["stats"]["groups_fired"]:
            (". " if "." in g["key"] else "").strip()
            if "." in g["key"]:
                dotted += 1
            else:
                plain += 1
    print(f"\ngroups fired: {dotted + plain}")
    print(f"  callee name contains a dot (library / cross-file target): {dotted}")
    print(f"  bare name (same-file or same-class target): {plain}")

    # 每个触发题的分组数
    per_task = Counter(len(r["stats"]["groups_fired"]) for r in rows)
    print("\ngroups per task (only tasks with >=1):")
    for k in sorted(per_task):
        if k:
            print(f"  {k} group(s): {per_task[k]} tasks")


if __name__ == "__main__":
    main()
