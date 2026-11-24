"""017 密度检验：接收者推断引入的新目标是「精准找回」还是「随机扩张」。

为什么要这一步
--------------
4 题上新增 790 个目标、0 个 gold。这个数本身有两种解释：
    A. 推断精准，只是这 4 题的 gold 恰好不在被推出来的方法里；
    B. 推断在随机扩张，把大量无关方法拉进来，gold 被稀释。
不能只看「新增 gold = 0」就下判断，必须比较密度：

    p_new  = 新目标中的 gold 数 / 新目标数
    p_all  = 全体可解析函数中的 gold 数 / 全体函数数
    lift   = p_new / p_all

若 lift ≈ 1 或 > 1，说明新目标不比随机差，样本不足而已；
若 lift 显著 < 1，说明推断偏向无关方法，是**负向**信号。
用逐题 Fisher 精确检验给出显著性，避免把稀疏计数读成结论。

纪律：gold 只在本脚本读取；比较用逐题 (分子, 分母) 配对统计，不用总数相减。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

from curaloc import Repository
import flowgraph
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def key_of(repo, sid):
    sym = repo.symbols[sid]
    return (sym.path, sym.name)


def analyse(connection, iid, snapshot, issue, targets):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        graph = flowgraph.build(repo, receiver_types=True)
        old = {t for values in repo.calls.values() for t in values}
        new = {t for values in graph.dispatch_targets().values() for t in values} - old

        # 分母：全体函数级符号（可被定位的宇宙）
        universe = [sid for sid, sym in repo.symbols.items()
                    if sym.kind in FUNC_KINDS]

        old_keys = {key_of(repo, sid) for sid in old}
        new_keys = {key_of(repo, sid) for sid in new}
        universe_keys = {key_of(repo, sid) for sid in universe}
        # 只有落在 universe 内才计入，保证分子分母同宇宙
        return {
            "iid": iid,
            "universe": len(universe_keys),
            "universe_gold": len(targets & universe_keys),
            "new": len(new_keys & universe_keys),
            "new_gold": len(targets & new_keys & universe_keys),
            "old_gold": len(targets & old_keys & universe_keys),
        }
    finally:
        del repo


def fisher_less(a, b, c, d):
    """单侧 Fisher 精确检验：新目标富集 gold 是否低于背景。p 小即显著偏低。"""
    from math import comb
    n = a + b + c + d
    if n == 0:
        return 1.0
    def prob(x):
        return comb(a + c, x) * comb(b + d, a + b - x) / comb(n, a + b)
    total = 0.0
    for x in range(0, min(a + b, a + c) + 1):
        if x <= a:
            total += prob(x)
    return min(1.0, total)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    source = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / args.run_id
    completed = [r["iid"] for r in rows(source / "rows.jsonl")]
    if args.limit:
        completed = completed[:args.limit]
    if not completed:
        raise SystemExit("No completed rows in the source run")

    out = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / f"{args.run_id}-density"
    out.mkdir(parents=True, exist_ok=True)

    gold = load_gold(completed)
    selected = set(completed)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map) if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl) if r["instance_id"] in selected}

    results = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for index, iid in enumerate(completed, 1):
            target = gold.get(iid)
            targets = set(target.targets) if target else set()
            results.append(analyse(connection, iid, snapshots[iid], issues[iid], targets))
            print(f"[{index}/{len(completed)}] {iid} universe={results[-1]['universe']} "
                  f"gold={results[-1]['universe_gold']} new={results[-1]['new']} "
                  f"new_gold={results[-1]['new_gold']}", flush=True)

    universe = sum(r["universe"] for r in results)
    universe_gold = sum(r["universe_gold"] for r in results)
    new = sum(r["new"] for r in results)
    new_gold = sum(r["new_gold"] for r in results)

    p_all = universe_gold / max(1, universe)
    p_new = new_gold / max(1, new)
    summary = {
        "tasks": len(results),
        "universe": universe,
        "universe_gold": universe_gold,
        "p_all": round(p_all, 6),
        "new": new,
        "new_gold": new_gold,
        "p_new": round(p_new, 6),
        "lift": round(p_new / p_all, 4) if p_all else None,
        "expected_new_gold_if_random": round(p_all * new, 3),
        "note": "lift < 1 表示新目标比随机更不含 gold；lift ≈ 1 表示不比随机差，样本不足",
        "per_task": results,
    }
    (out / "density.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_task"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
