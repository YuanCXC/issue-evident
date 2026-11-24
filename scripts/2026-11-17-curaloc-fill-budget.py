"""CuraLoc 读预算填充反事实：取证序读完后，用池序回填到上下文上限。

背景（027 的读数）：`evidence_order()` 产出的取证序中位只有 8 块，而 `rank`
阶段的提示词中位 token 仅 3,878，上下文上限 28,672 —— **约 86% 的上下文是空着的**。
本脚本测的正是这一块空白：把剩下的准入符号按池序继续装进去，能看到多少 gold。

零模型调用；不改候选池、不改取证序、不改终排逻辑。

用法：
    py -3.12 scripts/2026-11-17-curaloc-fill-budget.py --run-id <批次名> [--limit N]

预计：约 9.5 s/题（300 题 ≈ 48 min），峰值 RSS < 1.5 GiB。
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/012-curaloc/code"))
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

from curaloc import Repository, evidence_order, final_prompt, json_object
from run import PATHS, RUNS, issue_batch, load_gold, rows as readrows

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
CONTEXT = 28672
MAX_OUTPUT_RANK = 384
FUNCTIONS = {"function", "method"}


def keys(repo, sids):
    return {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in sids
            if repo.symbols[sid].kind in FUNCTIONS}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    table = out / "rows.jsonl"

    base = {row["iid"]: row for row in readrows(SOURCE / "rows.jsonl") if row["outcome"] == "ok"}
    plans = {row["iid"]: row for row in readrows(SOURCE / "requests.jsonl")
             if row.get("stage") == "plan" and row.get("status") == "ok" and row["iid"] in base}
    gold = load_gold(base)
    ids = [iid for iid in base if iid in plans]
    if args.limit:
        ids = ids[:args.limit]

    done = ({json.loads(line)["iid"] for line in table.open(encoding="utf-8")}
            if table.exists() else set())
    pending = [iid for iid in ids if iid not in done]
    print(f"tasks {len(ids)} | pending {len(pending)} | gold "
          f"{sum(len(gold[i].key_set()) for i in ids)}", flush=True)

    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection, \
            table.open("a", encoding="utf-8") as sink:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                admitted = repo.admit(base[iid]["scoped_files"])
                route = json_object(plans[iid]["text"])
                ordered, starts, assessments = evidence_order(repo, route, admitted)

                def fits(text):
                    return len(text) // 4 + MAX_OUTPUT_RANK <= CONTEXT

                # 臂 1：原样（只有取证序）
                _, plain = final_prompt(issues[iid]["problem_statement"], repo, route, ordered,
                                        starts, assessments, fits)
                # 臂 2：取证序 + 池序回填
                filled_order = list(dict.fromkeys([*ordered, *admitted]))
                _, filled = final_prompt(issues[iid]["problem_statement"], repo, route,
                                         filled_order, starts, assessments, fits)
                row = {"iid": iid,
                       "gold": sorted([list(k) for k in gold[iid].key_set()]),
                       "plain_blocks": len(plain), "filled_blocks": len(filled),
                       "plain_keys": [list(k) for k in keys(repo, plain)],
                       "filled_keys": [list(k) for k in keys(repo, filled)]}
            finally:
                del repo
                gc.collect()
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            if number % 25 == 0 or number == len(pending):
                elapsed = time.time() - started
                print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                      f"eta {elapsed / number * (len(pending) - number):.0f}s", flush=True)

    rows = [json.loads(line) for line in table.open(encoding="utf-8")]
    total = sum(len(set(map(tuple, row["gold"]))) for row in rows)
    tally = {arm: sum(len(set(map(tuple, row["gold"]))
                          & {(a, b) for a, b in row[f"{arm}_keys"]}) for row in rows)
             for arm in ("plain", "filled")}
    blocks = {arm: sum(row[f"{arm}_blocks"] for row in rows) for arm in ("plain", "filled")}
    summary = {"tasks": len(rows), "gold": total, "gold_shown": tally, "blocks": blocks,
               "recall": {k: v / total for k, v in tally.items()}}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print()
    print(f"gold {total}")
    for arm in ("plain", "filled"):
        print(f"  {arm:7s} blocks {blocks[arm]:6d} ({blocks[arm] / len(rows):5.1f}/题)  "
              f"gold {tally[arm]:3d} = {100 * tally[arm] / total:5.1f}%")
    print(f"  增量 {tally['filled'] - tally['plain']:+d} 个 gold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
