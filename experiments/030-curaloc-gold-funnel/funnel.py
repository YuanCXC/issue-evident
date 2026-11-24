"""030 诊断：372 个 gold 函数里，没被找到的各自卡在哪一步。

## 为什么要重算

027 已给出漏斗（L1 未准入 113 / L2 未进取证序 125 / L4 进提示词 134），
但 027 只到「进没进」为止，没有回答**为什么**。本轮把两段各自拆开：

  L1 未准入 → 拆成「gold 文件没进 scoped_files 前 10」与「文件进了但 admit() 规则排除」
  L2 未进取证序 → 拆成「不是任何起点」「是起点但预算轮不到」「一跳根本够不着」
  L3 进了提示词但终排没选 → 用 012 落盘的 ranked_gold@10 对齐

## 口径

- gold = `load_gold()` 的 `(path, qname)`，372 个，300 题
- `admitted` = `repo.admit(scoped_files)`，与 027 同源
- `ordered` = `evidence_order(repo, route, admitted)`，与 027 同源
- 终点 = 012 落盘的 `ranked_gold@10`（123）
- 零模型调用
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import ACTIONS, Repository, evidence_order, json_object
from run import RUNS, issue_batch
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
F, T = 10, 3
RSS_LIMIT = 2400
FUNCTIONS = ("function", "method")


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


def analyse(repo, iid, scoped, route, admitted, gold_keys):
    """对每个 gold 判定它卡在哪一层，以及该层的具体成因。"""
    allowed = set(admitted)
    ordered, starts, _ = evidence_order(repo, route, admitted)
    ordered_set = set(ordered)
    admitted_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in admitted
                     if repo.symbols[s].kind in FUNCTIONS}
    ordered_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in ordered
                    if repo.symbols[s].kind in FUNCTIONS}
    top = set(scoped[:T])
    window = set(scoped[:F])

    # 起点的一跳邻域（evidence_order 只走一跳）
    reach = set()
    for sid, (action, _hypothesis) in starts.items():
        if action == "expand_local":
            owner = repo.symbols[sid].owner
            reach |= set(repo.methods.get(owner, []))
        else:
            reach |= {"follow_calls": repo.calls[sid],
                      "follow_called_by": repo.called_by[sid],
                      "check_override": repo.overrides[sid] | repo.overridden_by[sid]}[action]
    reach_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in reach | set(starts)
                  if repo.symbols[s].kind in FUNCTIONS}

    out = []
    for path, name in gold_keys:
        entry = {"iid": iid, "path": path, "name": name}
        if (path, name) not in admitted_keys:
            entry["stage"] = "L1_not_admitted"
            entry["file_in_top3"] = path in top
            entry["file_in_window"] = path in window
            entry["file_in_scoped"] = path in scoped
            if path not in window:
                entry["why"] = "file_outside_window" if not (path in scoped) else "file_truncated"
            else:
                # 文件在窗口内但函数没准入：查 admit() 的两个条件
                sids = [s for s in repo.by_file.get(path, [])
                        if repo.symbols[s].kind in FUNCTIONS
                        and repo.symbols[s].name == name]
                if not sids:
                    entry["why"] = "symbol_not_in_graph"
                else:
                    entry["why"] = ("admit_rule_excluded"
                                    if not any(repo.file_imports[path] & top
                                               or repo.connected(s).__and__(top)
                                               for s in sids)
                                    else "admit_rule_but_sid_filtered")
                    entry["file_imports_top"] = bool(repo.file_imports[path] & top)
                    entry["connected_top"] = any(bool(repo.connected(s) & top) for s in sids)
        elif (path, name) not in ordered_keys:
            entry["stage"] = "L2_not_ordered"
            entry["is_start"] = (path, name) in {
                (repo.symbols[s].path, repo.symbols[s].name) for s in starts}
            entry["one_hop_reachable"] = (path, name) in reach_keys
            if entry["is_start"]:
                entry["why"] = "start_but_dropped"   # 逻辑上不可能，防御用
            elif entry["one_hop_reachable"]:
                entry["why"] = "reachable_but_budget_exhausted"
            else:
                entry["why"] = "not_reachable_from_any_start"
        else:
            entry["stage"] = "L4_reaches_prompt"
            entry["rank_in_ordered"] = ordered_keys_order(ordered_keys, repo, ordered, path, name)
        entry["n_starts"] = len(starts)
        entry["n_admitted"] = len(admitted)
        entry["n_ordered"] = len(ordered)
        out.append(entry)
    return out


def ordered_keys_order(_keys, repo, ordered, path, name):
    for position, sid in enumerate(ordered, 1):
        if repo.symbols[sid].path == path and repo.symbols[sid].name == name:
            return position
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    plans = {row["iid"]: row for row in rows(SOURCE / "requests.jsonl")
             if row.get("stage") == "plan" and row.get("status") == "ok"
             and row["iid"] in baseline}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in plans and iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    done = {json.loads(line)["iid"] for line in (out / "rows.jsonl").open(encoding="utf-8")} \
        if (out / "rows.jsonl").exists() else set()
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    memguard.watch(RSS_LIMIT)
    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                scoped = baseline[iid].get("scoped_files") or []
                admitted = repo.admit(scoped)
                route = json_object(plans[iid]["text"])
                records = analyse(repo, iid, scoped, route, admitted, gold[iid].key_set())
            finally:
                del repo
                gc.collect()
            for record in records:
                append(out / "rows.jsonl", record)
            if number % 20 == 0 or number == len(pending):
                elapsed = time.time() - started
                print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                      f"rss {memguard.rss_mb():.0f}MB", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [json.loads(line) for line in (out / "rows.jsonl").open(encoding="utf-8")]
    total = len(records)
    stage = Counter(r["stage"] for r in records)
    why = defaultdict(Counter)
    for r in records:
        why[r["stage"]][r.get("why", "-")] += 1
    summary = {"gold_total": total, "stage": dict(stage),
               "why": {k: dict(v) for k, v in why.items()},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    save(out / "summary.json", summary)

    print()
    print(f"=== {total} 个 gold 函数的分层 ===")
    for name in ("L1_not_admitted", "L2_not_ordered", "L4_reaches_prompt"):
        print(f"  {name:20s} {stage[name]:4d}  {stage[name] / total:6.1%}")
        for reason, count in why[name].most_common():
            print(f"       {reason:34s} {count:4d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
