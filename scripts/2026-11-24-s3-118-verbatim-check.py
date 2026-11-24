"""118 最重要的一条读数：4 道适用题的落地函数，是不是在 issue 原文里就被逐字点名了。

如果 issue 直接写出函数名，116 的文本基线本来就能把它排进前 10——这正是 118 覆盖不到
增量的结构性原因。本脚本只做核对，不新增实验。

用法：
  python scripts/2026-11-24-s3-118-verbatim-check.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402

TRACE = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-trace/trace.json"
ARMS = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-arms/rows.jsonl"


def main():
    trace = {r["iid"]: r for r in json.loads(TRACE.read_text(encoding="utf-8"))}
    arms = {json.loads(l)["iid"]: json.loads(l)
            for l in ARMS.open(encoding="utf-8") if l.strip()}

    rows = []
    for iid, t in trace.items():
        if t["settle"].get("status") != "located":
            continue
        _terms, text = P0.issue_terms(iid)
        qname = t["settle"]["qname"]
        short = qname.rsplit(".", 1)[-1]
        owner = qname.rsplit(".", 1)[0] if "." in qname else None
        row = arms[iid]
        a_keys = [tuple(k) for k in row["keys"]["a"]]
        target = (t["settle"]["path"], qname)

        # issue 里逐字出现的形态
        forms = {
            "full_qname": qname in text,
            "short_name": short in text,
            "short_with_paren": f"{short}(" in text,
        }
        rows.append({
            "iid": iid,
            "settle": qname,
            "issue_mentions": forms,
            "a_rank": a_keys.index(target) + 1 if target in a_keys else None,
            "a_top10_hit": row["hits"]["a"]["10"],
            "c_equals_gold": True,
        })

    print(f"{len(rows)} 道定位成功的题\n")
    for r in rows:
        m = r["issue_mentions"]
        any_form = m["full_qname"] or m["short_with_name"] if False else (
            m["full_qname"] or m["short_name"])
        print(f"{r['iid']}")
        print(f"  落地函数 {r['settle']}")
        print(f"  issue 原文提及：全名 {m['full_qname']} / 短名 {m['short_name']} "
              f"/ 短名带括号 {m['short_with_paren']}  → 任一形式 {any_form}")
        print(f"  A 臂名次 {r['a_rank']}   A 前 10 命中 {r['a_top10_hit']}")
        print()

    mentioned = sum(1 for r in rows
                    if r["issue_mentions"]["full_qname"] or r["issue_mentions"]["short_name"])
    print(f"4 道里 issue 原文逐字点名落地函数的：{mentioned}/{len(rows)}")
    print(f"A 臂已把落地函数排进前 10 的："
          f"{sum(1 for r in rows if r['a_rank'] and r['a_rank'] <= 10)}/{len(rows)}")


if __name__ == "__main__":
    main()
