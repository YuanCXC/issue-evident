"""047 后续阶段的**兑现检验**：046 的三个候选改动，下游到底能不能兑现。

## 046 留下的三个悬案

046 测出三件事，但都停在「准入层」或「块预算」上，**没有回答下游能否兑现**：

| 046 读数 | 悬案 |
|---|---|
| `current\\|F10\\|T5` 比 `T3` 多 **+9 gold**（p=0.0039） | 这 9 个 gold 是「进了池」，但 046 同时测出池里有 **125 个 gold 从没进过读序**。**多准入不等于多读到。** |
| `pool_order` 在 K=100 有 176，比 `poll` 的 133 多 **+43** | 但池序在 K=10 只有 60（poll 125）。**前位差 65，后位多 43**，两条序形状相反。 |
| `sequential` 与 `poll` 逐 K 完全一致（p=1.0） | 轮询这一机制看似可删，但要先确认它不是因为「多数题只有一个起点」而**必然等价**。 |

## 三条要测的

### A. T=3→5 的兑现率

对每题算两个准入集，再看**新增的 gold 在现状读序（poll）里排第几**：

- 新增 gold 在 poll 前 100 块内 → 兑现
- 新增 gold 在 poll 全序里都没有 → **只是让池变大，不产生任何可见收益**
- 新增 gold 在全仓准入里都没有 → 属于 L1，准入改不了

兑现率低于一半，则 `T` 的调整只是「把 gold 挪进一个读不到的池子」。

### B. 两条序合并（L3 那 125 个的唯一解法）

`poll` 与 `pool_order` 形状相反，故测六种拼法，**全部在等块预算 K 下比**：

| 臂 | 拼法 |
|---|---|
| `poll` | 现状 |
| `pool` | 纯池序 |
| `rrf60` / `rrf10` | RRF 融合（k=60 / k=10） |
| `interleave` | 逐块轮流取 |
| `poll_then_pool` | poll 全读完再接池序（= 027 的回填形态） |

`interleave` 与 `rrf` 的区别必须分开看：前者保证前几位里 poll 占一半，后者按名次加权。
若只有 `poll_then_pool` 好，说明收益全在后段；若 `rrf60` 也好，说明前段能同时改善。

### C. 轮询为什么等价

统计每题「有邻居的起点数」与「最大邻居数」。若中位只有 1 个起点有邻居，
则轮询与顺序拼接**在构造上就是同一条序**，`sequential == poll` 是恒等式而非发现。

## 判据（运行前冻结）

| 序 | 情形 | 判定 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | 新增 gold 兑现率 < 50% | **`T` 调整只是扩大池子**，不采纳 |
| 3 | 某合并臂在 K=20 与 K=50 都优于 `poll` 且 p<0.05 | 读序合并**可采纳** |
| 4 | 合并臂只在 K≥100 好转 | 收益全在后段，**前位无改善**，须按需取舍 |
| 5 | 中位「有邻居的起点数」≤ 1 | 轮询**结构性冗余**，可删；否则保留 |

用法：
    py -3.12 experiments/047-curaloc-stage-payoff/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import ACTIONS, Repository, json_object
from run import PATHS, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
BASE_RUN = ROOT / "runs/curaloc-base/046-curaloc-later-stage-audit/20261118-laterstage300"
F, T = 10, 3
KS = (10, 20, 50, 100, 200)
RSS_LIMIT = 2400
FUNCTIONS = {"function", "method"}


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def admit(repo, paths, t):
    """curaloc.Repository.admit() 的等价复刻，仅把 T 参数化。"""
    top = set(paths[:t])
    kept = []
    for path in paths[:F]:
        all_symbols = path in top or bool(repo.file_imports[path] & top)
        for sid in repo.by_file[path]:
            if all_symbols or any(repo.symbols[near].path in top for near in repo.connected(sid)):
                kept.append(sid)
    return list(dict.fromkeys(kept))


def poll_order(repo, route, admitted):
    """现状读序：**直接调真实现**，同时单独统计交错深度。

    为什么不再自己拼一遍：046 的 A2 已经证明手写拼法容易漏掉
    `expand_local` 的排序键（`(x not in assessments, -score, x not in connected, start, x)`），
    漏了就会与真实现不一致，读序全部作废。故这里只统计宽度，顺序交给 `evidence_order`。
    """
    from curaloc import evidence_order
    ordered, starts, _ = evidence_order(repo, route, admitted)
    allowed = set(admitted)
    widths = []
    for sid, (action, _) in starts.items():
        if action == "expand_local":
            owner = repo.symbols[sid].owner
            widths.append(len(set(repo.methods.get(owner, [])) & allowed - {sid}))
        else:
            choices = {"follow_calls": repo.calls[sid], "follow_called_by": repo.called_by[sid],
                       "check_override": repo.overrides[sid] | repo.overridden_by[sid]}[action]
            widths.append(len(choices & allowed - {sid}))
    return list(ordered), widths


def rrf(rankings, k=60):
    score = {}
    for ranking in rankings:
        for pos, item in enumerate(ranking, 1):
            score[item] = score.get(item, 0.0) + 1.0 / (k + pos)
    return sorted(score, key=lambda x: (-score[x], x))


def interleave(a, b):
    seen, out = set(), []
    for pair in zip(a, b):
        for item in pair:
            if item not in seen:
                seen.add(item)
                out.append(item)
    for item in list(a) + list(b):
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def analyse(iid, gold_keys, base_row):
    con = sqlite3.connect(PATHS.db, uri=True)
    try:
        repo = Repository(con, base_row["snapshot"], base_row["repo"], base_row["commit"])
    finally:
        con.close()
    try:
        paths = list(base_row["scoped_files"])
        route = json_object(base_row["plan_text"])

        admitted3 = admit(repo, paths, 3)
        admitted5 = admit(repo, paths, 5)
        assert len(admitted3) == base_row["admitted_symbols"], (
            f"{iid} A1 失败 {len(admitted3)} != {base_row['admitted_symbols']}")

        poll, widths = poll_order(repo, route, admitted3)

        # A2：读序前 20 项与 027 落盘逐位一致
        if base_row["ordered_keys"]:
            mine = [(repo.symbols[s].path, repo.symbols[s].name) for s in poll
                    if repo.symbols[s].kind in FUNCTIONS]
            head = min(20, len(base_row["ordered_keys"]), len(mine))
            assert mine[:head] == base_row["ordered_keys"][:head], f"{iid} A2 失败"

        def keys_of(sids):
            return [(repo.symbols[s].path, repo.symbols[s].name) for s in sids]

        gold3 = gold_keys & set(keys_of(admitted3))
        gold5 = gold_keys & set(keys_of(admitted5))
        new_gold = gold5 - gold3

        poll_keys = keys_of(poll)
        poll_pos = {}
        for pos, key in enumerate(poll_keys, 1):
            poll_pos.setdefault(key, pos)
        new_in_poll = sum(1 for g in new_gold if g in poll_pos)
        new_reachable = sum(1 for g in new_gold
                            if g in poll_pos and poll_pos[g] <= 100)

        # ---- 组 B：六种拼法，等块预算
        pool = list(admitted3)
        arms = {
            "poll": poll,
            "pool": pool,
            "rrf60": rrf([poll, pool], 60),
            "rrf10": rrf([poll, pool], 10),
            "interleave": interleave(poll, pool),
            "poll_then_pool": list(dict.fromkeys(poll + pool)),
        }
        orders = {}
        for name, seq in arms.items():
            keys = keys_of(seq)
            orders[name] = {"n": len(seq),
                            **{f"gold@{k}": len(gold_keys & set(keys[:k])) for k in KS}}

        return {
            "iid": iid,
            "gold": sorted([list(k) for k in gold_keys]),
            "admitted_gold_T3": len(gold3),
            "admitted_gold_T5": len(gold5),
            "new_gold_T5": len(new_gold),
            "new_gold_in_poll": new_in_poll,
            "new_gold_in_poll100": new_reachable,
            "order_cover": {
                "starts": len(widths),
                "starts_with_neighbors": sum(1 for w in widths if w > 0),
                "max_neighbors": max(widths) if widths else 0,
                "total_neighbors": sum(widths),
            },
            "orders": orders,
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


BASE = {}


def prepare(iids, funnel):
    base = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    plans = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
             if r.get("stage") == "plan" and r.get("status") == "ok"}
    issues, snapshots = issue_batch(iids)
    for iid in iids:
        row = base[iid]
        BASE[iid] = {
            "snapshot": snapshots[iid], "repo": issues[iid]["repo"],
            "commit": issues[iid]["base_commit"],
            "scoped_files": list(row["scoped_files"]),
            "admitted_symbols": row["admitted_symbols"],
            "plan_text": plans[iid],
            "ordered_keys": list(map(tuple, funnel[iid]["ordered_keys"])) if iid in funnel else [],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/047-curaloc-stage-payoff" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "047-curaloc-stage-payoff",
                "source": str(SOURCE.relative_to(ROOT)),
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "ks": list(KS), "F": F, "T": T}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"]: r for r in rows(out / "rows.jsonl") if "orders" in r}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)
    if pending:
        prepare(pending, {r["iid"]: r for r in rows(FUNNEL / "rows.jsonl")})

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        row = analyse(iid, gold[iid].key_set(), BASE[iid])
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 10 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[i] for i in iids if i in done]
    total = sum(len(r["gold"]) for r in records)
    arms = ("poll", "pool", "rrf60", "rrf10", "interleave", "poll_then_pool")
    summary = {"tasks": len(records), "gold": total, "ks": list(KS),
               "admitted_gold_T3": sum(r["admitted_gold_T3"] for r in records),
               "admitted_gold_T5": sum(r["admitted_gold_T5"] for r in records),
               "new_gold_T5": sum(r["new_gold_T5"] for r in records),
               "new_gold_in_poll": sum(r["new_gold_in_poll"] for r in records),
               "new_gold_in_poll100": sum(r["new_gold_in_poll100"] for r in records),
               "orders": {a: {f"gold@{k}": sum(r["orders"][a][f"gold@{k}"] for r in records)
                              for k in KS} | {"n": sum(r["orders"][a]["n"] for r in records)}
                          for a in arms},
               "order_cover": {k: sorted(r["order_cover"][k] for r in records)
                               for k in ("starts", "starts_with_neighbors",
                                         "max_neighbors", "total_neighbors")},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total} gold ===")
    print(f"  A. T=3 准入 gold {summary['admitted_gold_T3']} → T=5 {summary['admitted_gold_T5']} "
          f"（新增 {summary['new_gold_T5']}）")
    print(f"     其中在现状读序里出现 {summary['new_gold_in_poll']}，"
          f"在前 100 块内 {summary['new_gold_in_poll100']}")
    print()
    print("  B. 六种拼法（等块预算）")
    print(f"    {'臂':>16s}" + "".join(f"{f'@{k}':>8s}" for k in KS))
    for a in arms:
        print(f"    {a:>16s}" + "".join(f"{summary['orders'][a][f'gold@{k}']:>8d}" for k in KS))
    print()
    print("  C. 轮询的交错深度")
    for k in ("starts", "starts_with_neighbors", "max_neighbors"):
        v = summary["order_cover"][k]
        print(f"    {k:24s} min {v[0]:4d}  med {v[len(v) // 2]:4d}  max {v[-1]:5d}")
    print()
    print(f"  peak rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
