"""021 归因：020 的 106 个准入集外 gold，在 S1 文件排序里落在第几名。

为什么单独做这一步
------------------
020 的结论写成「瓶颈在 S1」，用户 2026-11-17 指出这个措辞过强。理由是
CuraLoc 从 S1 到准入之间有**三道不同机关**：

  ① 推荐列表  模型给 6–10 个/视角，合并排序后取前 15   → 文件检索与排序
  ② 文件窗口  只有前 `F=10` 个进 `admit()`             → 窗口截断
  ③ 函数准入  前 `T=3` 全符号纳入；第 4–10 另有结构条件 → 函数准入规则

真实函数没进准入集，可能是三者中任何一个的后果。把它们混成「S1 定位失败」会指错方向。

故本轮只做一件事：**给出这 106 个 gold 的文件位置分布**，不提出任何新的 S1 算法。
零模型调用、零 embedding、不改任何图。
"""
from __future__ import annotations

import argparse
import gc
import gzip
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/020-curaloc-graph-retrieval")]

import memguard
from curaloc import Repository, F as FILE_LIMIT, T as TOP_LIMIT
from pool import _is_test_path
from probe import FUNC_KINDS
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = "20261116T003720-siliconflow-lite300"
SOURCE_RUN = "20261117-lite300"
"""020 的主读数批次，用于取 `unadmitted_gold > 0` 的题单与总数 106。"""
RSS_LIMIT = 1800
REQUIRED_FIELDS = {"iid", "positions", "buckets", "unadmitted_gold", "a_fail"}
"""断点续跑的行 schema 校验集。字段名必须与实际落盘的键完全一致——
020 在这里写成反的（`s2_starts` vs `starts_s2`），导致 300 行全判 stale、全量重跑。"""

BUCKETS = ("A", "B", "C", "D1", "D2")
"""A 1–3 名 / B 4–10 名 / C 11–15 名 / D1 提名过但被截断 / D2 未被提名。"""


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


def nominated(path):
    """从落盘的 S1 回复里取「模型提名过的文件集」（三视角合并，不排序、不截断）。

    这是区分 D1（被截断）与 D2（没被提名）的唯一依据。解析失败返回 None，
    调用方据此把该题标为 skip，**不得**把 None 当成空集——那会把 D1 全算成 D2。
    """
    text = path.strip()
    for attempt in (text, text.split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if not isinstance(value, dict):
            return None
        picked = set()
        for perspective in ("ownership", "execution", "enforcement"):
            votes = value.get(perspective)
            if not isinstance(votes, list):
                continue
            for vote in votes:
                if isinstance(vote, dict) and isinstance(vote.get("path"), str):
                    picked.add(vote["path"])
        return picked or None
    return None


def classify(path, scoped, picked):
    """按 README §2.3 的顺序判定档位，返回 (bucket, position)。

    **顺序不可换。** 先看是否在 `scoped_files` 里（拿到确定的 1-based 名次），
    再区分「模型提名过但被 [:15] 截断」与「模型根本没提」。
    """
    if path in scoped:
        position = scoped.index(path) + 1
        if position <= TOP_LIMIT:
            return "A", position
        if position <= FILE_LIMIT:
            return "B", position
        return "C", position
    if picked and path in picked:
        return "D1", None
    return "D2", None


def analyse(connection, iid, snapshot, issue, targets, row, plan_files):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        index = defaultdict(list)
        universe_keys = set()
        for sid, sym in repo.symbols.items():
            if sym.kind in FUNC_KINDS:
                index[(sym.path, sym.name)].append(sid)
                if not _is_test_path(sym.path):
                    universe_keys.add((sym.path, sym.name))
        # gold 的嵌套函数口径与 020 完全一致（唯一后缀补齐），不得另起一套
        by_suffix = defaultdict(list)
        for key in universe_keys:
            parts = key[1].split(".")
            for cut in range(1, len(parts)):
                by_suffix[(key[0], ".".join(parts[cut:]))].append(key)

        def resolve(key):
            if key in index:
                return key
            candidates = by_suffix.get(key, [])
            return candidates[0] if len(candidates) == 1 else None

        gold_keys = {v for v in map(resolve, targets) if v is not None}
        scoped = list(row.get("scoped_files") or [])
        admitted = set(repo.admit(scoped))
        unadmitted_keys = {key for key in gold_keys
                           if not any(sid in admitted for sid in index[key])}

        picked = nominated(plan_files) if plan_files else None
        pool_keys = set()
        with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz",
                       "rt", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                record = json.loads(line)
                if record["iid"] == iid:
                    pool_keys = {(e["path"], e["qname"]) for e in record["pool"]}
                    break

        entries, buckets = [], Counter()
        for key in sorted(unadmitted_keys):
            bucket, position = classify(key[0], scoped, picked)
            buckets[bucket] += 1
            sids = index[key]
            entries.append({
                "path": key[0], "name": key[1],
                "bucket": bucket, "position": position,
                "in_scoped": key[0] in scoped,
                "nominated": bool(picked and key[0] in picked),
                "in_pool": key in pool_keys,
                "in_pool_file": any(k[0] == key[0] for k in pool_keys),
                # 档 B 的额外证据：文件在前 10，但函数为何没被准入
                "file_imports_top": bool(picked) and bool(
                    repo.file_imports[key[0]] & set(scoped[:TOP_LIMIT])),
                "connected_to_top": any(
                    repo.symbols[near].path in set(scoped[:TOP_LIMIT])
                    for sid in sids for near in repo.connected(sid)),
            })

        a_fail = {}
        # A1：档 A 必须为 0。`admit()` 对 paths[:T] 无条件全符号纳入，
        # 故「准入集外的 gold 落在第 1–3 名」在构造上不可能，出现即实现缺陷。
        if buckets["A"]:
            a_fail["a1"] = [e for e in entries if e["bucket"] == "A"][:5]
        # A4：档 B 的文件必须在前 10 内，且该函数确实不在准入集
        bad_b = [e for e in entries if e["bucket"] == "B"
                 and not (e["position"] and e["position"] <= FILE_LIMIT)]
        if bad_b:
            a_fail["a4"] = bad_b[:5]
        # A5：四档之和必须等于该题 unadmitted_gold（分档完备）
        if sum(buckets.values()) != len(unadmitted_keys):
            a_fail["a5"] = [sum(buckets.values()), len(unadmitted_keys)]
        # 提名集解析失败：不得静默当作空集，否则 D1 全被算成 D2
        if plan_files and picked is None:
            a_fail["a6"] = "unparsed S1 reply"

        return {
            "iid": iid,
            "unadmitted_gold": len(unadmitted_keys),
            "scoped_files": len(scoped),
            "nominated_files": len(picked) if picked else 0,
            "nominated_over_15": bool(picked and len(picked) > 15),
            "buckets": dict(buckets),
            "positions": entries,
            "a_fail": a_fail,
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=90)
    parser.add_argument("--iids", nargs="+")
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    # 题单来自 020，保证与「106」同源
    source_rows = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / SOURCE_RUN / "rows.jsonl"
    previous = [r for r in rows(source_rows) if r.get("unadmitted_gold")]
    expected_total = sum(r["unadmitted_gold"] for r in previous)
    iids = args.iids or [r["iid"] for r in previous][:args.limit]
    print(f"020 gave {len(previous)} tasks / {expected_total} unadmitted gold; "
          f"analysing {len(iids)}", flush=True)

    baseline_dir = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {r["iid"]: r for r in rows(baseline_dir / "rows.jsonl")
                if r.get("outcome") == "ok"}
    s1_replies = {e["iid"]: e["text"] for e in rows(baseline_dir / "requests.jsonl")
                  if e.get("stage") == "files" and e.get("status") == "ok"
                  and isinstance(e.get("text"), str)}

    out = ROOT / "runs/s1-file-selection/021-curaloc-s1-position" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "021-curaloc-s1-position", "source": SOURCE,
                "source_run": SOURCE_RUN, "model_calls": 0, "embedding_calls": 0,
                "iids": iids, "expected_unadmitted": expected_total,
                "rss_limit_mb": RSS_LIMIT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(limit_mb=RSS_LIMIT)
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}
    gold = load_gold(iids)

    done, stale = {}, []
    for row in rows(out / "rows.jsonl"):
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows: {stale[:5]}", flush=True)

    tasks = [iid for iid in iids if iid not in done]
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(tasks, 1):
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(), baseline[iid],
                             s1_replies.get(iid))
            append(out / "rows.jsonl", result)
            done[iid] = result
            print(f"[{position}/{len(tasks)}] {iid} unadm={result['unadmitted_gold']} "
                  f"buckets={result['buckets']} nominated={result['nominated_files']}",
                  flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    if len(records) != len(iids):
        print(f"Awaiting {len(iids) - len(records)} tasks", flush=True)
        return 1

    buckets = Counter()
    pool_by_bucket = Counter()
    for record in records:
        buckets.update(record["buckets"])
        for entry in record["positions"]:
            if entry["in_pool"]:
                pool_by_bucket[entry["bucket"]] += 1
    total = sum(buckets.values())
    complete = len(records) == len(previous)
    summary = {
        "tasks": len(records),
        "tasks_expected_from_020": len(previous),
        "unadmitted_gold": total,
        "expected_from_020": expected_total,
        # A2 只在题单完整时才有意义：部分样本的合计当然不等于 106。
        # 第一版在 --limit 5 的冒烟上就报 a2_matches_020=false，那是把
        # 「样本不全」当成了「口径不一致」——断言必须自带适用范围。
        "a2_applicable": complete,
        "a2_matches_020": complete and total == expected_total,
        "buckets": {key: buckets[key] for key in BUCKETS},
        "shares": {key: round(buckets[key] / total, 4) if total else None for key in BUCKETS},
        "covered_by_pool": {key: pool_by_bucket[key] for key in BUCKETS},
        "tasks_with_over15_nominated": sum(1 for r in records if r["nominated_over_15"]),
        "tasks_whose_scoped_beyond_10": sum(1 for r in records if r["scoped_files"] > FILE_LIMIT),
        "assertion_failures": {k: sum(1 for r in records if k in r["a_fail"])
                               for k in {k for r in records for k in r["a_fail"]}},
        "b_detail": [{"iid": r["iid"], **e} for r in records for e in r["positions"]
                     if e["bucket"] == "B"][:40],
        "rows": records,
    }
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("rows", "b_detail")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
