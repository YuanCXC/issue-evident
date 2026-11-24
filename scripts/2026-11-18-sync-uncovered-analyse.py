"""031 补充：A2 失败的成因——未覆盖的 105 个 gold 在函数序里到底排第几。

A2 预注册写的是「top@400 ≥ 364」，实测 267。需要区分两种情形：

  (a) 函数序**包含**它，只是名次 > 400（排序问题，可修）
  (b) 函数序**根本不包含**它（建图/口径问题，排序修不了）

判据：在 `Pool.functions` 全序里查它的位置；查不到即 (b)。
"""
from __future__ import annotations

import gc
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from pool import Pool, _is_test_path, issue_terms

RUN = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300"
FUNNEL = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300"
RSS_LIMIT = 2400


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    records = {r["iid"]: r for r in rows(RUN / "rows.jsonl")}
    funnel = {(r["iid"], r["path"], r["name"]): r["stage"] for r in rows(FUNNEL / "rows.jsonl")}
    assert len(funnel) == 372

    uncovered = {}
    for iid, r in records.items():
        hit = {(iid, a, b) for a, b in map(tuple, r["top"]["400"])}
        for path, name in r["gold"]:
            if (iid, path, name) not in hit:
                uncovered.setdefault(iid, []).append((path, name))
    print(f"未覆盖 {sum(len(v) for v in uncovered.values())} 个，涉及 {len(uncovered)} 题")

    memguard.watch(RSS_LIMIT)
    depth = []
    absent = []
    for n, iid in enumerate(sorted(uncovered), 1):
        pool = Pool(iid)
        try:
            terms, _ = issue_terms(iid)
            pool.build(terms)
            position = {(f["path"], f["qname"]): i for i, f in enumerate(pool.functions, 1)}
            position_nontest = {(f["path"], f["qname"]): i
                                for i, f in enumerate(
                                    [f for f in pool.functions if not _is_test_path(f["path"])], 1)}
            for path, name in uncovered[iid]:
                rank = position.get((path, name))
                rank_nt = position_nontest.get((path, name))
                stage = funnel.get((iid, path, name), "?")
                if rank is None:
                    absent.append({"iid": iid, "path": path, "name": name, "stage": stage})
                else:
                    depth.append({"iid": iid, "path": path, "name": name, "stage": stage,
                                  "rank": rank, "rank_nontest": rank_nt,
                                  "total": len(pool.functions)})
        finally:
            pool.close()
            del pool
            gc.collect()
        if n % 20 == 0 or n == len(uncovered):
            print(f"  {n}/{len(uncovered)} rss {memguard.rss_mb():.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    print(f"\n=== 未覆盖的 105 个：函数序里有没有它 ===")
    print(f"  函数序包含但名次 > 400 : {len(depth)}")
    print(f"  函数序**根本不包含**    : {len(absent)}")
    print()
    if depth:
        ranks = sorted(d["rank"] for d in depth)
        n = len(ranks)
        print(f"  包含者的名次分布（函数总数中位 "
              f"{sorted(d['total'] for d in depth)[n//2]}）：")
        print(f"    min={ranks[0]}  p25={ranks[n//4]}  med={ranks[n//2]}  "
              f"p75={ranks[3*n//4]}  max={ranks[-1]}")
        print(f"    名次 > 1000 的: {sum(1 for x in ranks if x > 1000)}")
        print(f"    名次 > 5000 的: {sum(1 for x in ranks if x > 5000)}")
        print(f"  按 030 stage:")
        for stage, count in Counter(d["stage"] for d in depth).most_common():
            print(f"    {stage:22s} {count:3d}")
    if absent:
        print(f"\n  不在函数序里的 {len(absent)} 个（前 15 条）：")
        for row in absent[:15]:
            print(f"    {row['iid']:34s} {row['path']}::{row['name']}  [{row['stage']}]")
        print(f"  按 030 stage: {dict(Counter(r['stage'] for r in absent))}")

    out = RUN / "uncovered.json"
    out.write_text(json.dumps({"depth": depth, "absent": absent}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
