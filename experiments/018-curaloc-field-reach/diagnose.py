"""018 诊断：`self_field` 调用点为什么定不出类型，以及 D 的评估池为何几乎没有 gold。

两个必须查清的问题
------------------
1. **`untyped` 的构成。** 主读数是 171/180 落 `untyped`，`gap`/`conflict` 均为 0。
   这种整齐分布有两种相反的成因：
     (a) 字段在类链里根本没有赋值语句（属性来自外部注入、`setattr`、基类在别的文件）；
     (b) 字段有赋值但右侧无法定型（`self.x = kwargs.pop()`、工厂调用）。
   二者对「字段推断是否值得做」的含义完全不同，必须先分类再判定。
2. **D 的评估池。** 40 题里 `pool_gold` 合计只有 1，若原因是「最宽一跳可达吞掉了几乎全部准入集」，
   则 D=0 是口径造成的空洞读数，不得当作「没有定位收益」的证据。

零模型调用，只读 018 已落盘的起点与 012 的准入集。
"""
from __future__ import annotations

import argparse
import ast
import json
import sqlite3
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/018-curaloc-field-reach"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

import prereq
from curaloc import Repository, json_object
from flowgraph import _dotted, iter_calls
from src.config.paths import PATHS
from src.evaluation.gold import load_gold


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def reason_of(entries):
    """把一个未接受字段的证据清单压成可统计的成因标签。

    关键区分：字段**根本没有赋值**，与字段**有赋值但右侧定不出型**，
    对「字段推断是否值得做」的含义完全相反，不得混算。
    """
    if not entries:
        return "no_assignment"
    kinds = {kind for kind, *_ in entries}
    details = {rest[0] for kind, *rest in entries if kind == "other" and rest}
    if "type" in kinds:
        return "typed_but_rejected"      # 有可解析类型，但被 gap / conflict 拒
    if not details:
        return "only_none"
    if "type" in kinds:
        return "typed_but_rejected"      # 有可解析类型，但被 gap / conflict 拒
    if details <= {"call_factory"}:
        return "call_unresolved"         # self.x = make()，make 不是可解析的类
    if details <= {"alias_or_param"}:
        return "alias_or_param"          # self.x = arg / self.x = self.y，注入或别名
    if details <= {"literal", "subscript", "operator"}:
        return "literal_or_expr"         # 字面量、下标、运算
    if details <= {"annotation"}:
        return "annotation_unresolved"
    return "mixed_other"


def analyse(connection, iid, snapshot, issue, targets, row, plan_text, samples=4):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        view = prereq.Analysis(repo)
        admitted = repo.admit(list(row.get("scoped_files") or []))
        route = json_object(plan_text)
        allowed = set(admitted)
        starts = list(dict.fromkeys(
            entry["sid"] for entry in (route.get("starts") or [])
            if isinstance(entry, dict) and type(entry.get("sid")) is int
            and entry["sid"] in allowed))
        ordered, _, _ = prereq.evidence_order(repo, route, admitted)
        in_evidence = set(ordered)
        reach = prereq.old_reach(repo, starts)

        reasons = Counter()
        untyped_samples = []
        for sid, sym in repo.symbols.items():
            if sym.kind not in prereq.FUNC_KINDS or sid not in in_evidence:
                continue
            node = view.fnodes.get((sym.path, sym.start))
            if node is None:
                continue
            receiver = prereq.method_receiver(node) if sym.kind == "method" else None
            for call in iter_calls(node.body):
                name = _dotted(call.func)
                if name is not None and repo.resolve(sym, name) is not None:
                    continue
                kind, field = prereq.classify_call(call, receiver)
                if kind != "self_field" or sym.kind != "method":
                    continue
                status, type_sid, _ = view.field_status(sym.owner, field)
                if status in prereq.ACCEPTED:
                    reasons["accepted"] += 1
                    continue
                # 重新取一遍证据清单，区分「没赋值」与「赋值了但定不出型」
                chain_entries = []
                seen, pending = set(), deque([sym.owner])
                while pending:
                    current = pending.popleft()
                    if current in seen:
                        continue
                    seen.add(current)
                    local = view.field_entries(current)
                    if field in local:
                        chain_entries = local[field]
                        break
                    pending.extend(sorted(repo.bases[current]))
                label = reason_of(chain_entries)
                reasons[label] += 1
                if len(untyped_samples) < samples and label != "no_assignment":
                    untyped_samples.append({
                        "iid": iid, "caller": sym.name,
                        "call": view.segments.segment(sym.path, call)[:120],
                        "field": field, "reason": label,
                        "evidence": [list(x) for x in chain_entries][:4],
                    })

        # 评估池：gold 在「准入 → 一跳可达 → 池」三个集合上的分布
        gold_keys = targets
        admitted_funcs = {sid for sid in allowed if repo.symbols[sid].kind in prereq.FUNC_KINDS}
        pool = admitted_funcs - reach
        in_admitted = {sid for sid in admitted_funcs
                       if (repo.symbols[sid].path, repo.symbols[sid].name) in gold_keys}
        in_reach = {sid for sid in reach
                    if sid in repo.symbols
                    and (repo.symbols[sid].path, repo.symbols[sid].name) in gold_keys}
        in_pool = {sid for sid in pool
                   if (repo.symbols[sid].path, repo.symbols[sid].name) in gold_keys}
        gold_key_set = {(repo.symbols[s].path, repo.symbols[s].name) for s in repo.symbols
                        if repo.symbols[s].kind in prereq.FUNC_KINDS}
        return {
            "iid": iid,
            "reasons": dict(reasons),
            "untyped_samples": untyped_samples,
            "admitted": len(admitted_funcs), "reach": len(reach), "pool": len(pool),
            "gold_total_in_repo": len(gold_keys & gold_key_set),
            "gold_in_admitted": len(in_admitted),
            "gold_in_reach": len(in_reach),
            "gold_in_pool": len(in_pool),
        }
    finally:
        del repo


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source-run", default="20261116-field-reach40")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()

    source = ROOT / "baselines/curaloc/runs" / prereq.SOURCE
    baseline = {row["iid"]: row for row in rows(source / "rows.jsonl")
                if row.get("outcome") == "ok"}
    plans = {event["iid"]: event["text"] for event in rows(source / "requests.jsonl")
             if event.get("stage") == "plan" and event.get("status") == "ok"}
    recorded = {row["iid"] for row in rows(ROOT / "runs/s0-preprocess/018-curaloc-field-reach" / args.source_run
                                           / "rows.jsonl")}
    iids = [iid for iid in baseline if iid in plans and iid in recorded][:args.limit]

    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}
    gold = load_gold(iids)
    out = ROOT / "runs/s0-preprocess/018-curaloc-field-reach" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    results = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for index, iid in enumerate(iids, 1):
            target = gold.get(iid)
            row = analyse(connection, iid, snapshots[iid], issues[iid],
                          set(target.targets) if target else set(),
                          baseline[iid], plans[iid])
            results.append(row)
            print(f"[{index}/{len(iids)}] {iid} reasons={row['reasons']} "
                  f"gold adm={row['gold_in_admitted']} reach={row['gold_in_reach']} "
                  f"pool={row['gold_in_pool']}", flush=True)

    reasons = Counter()
    for row in results:
        reasons.update(row["reasons"])
    summary = {
        "tasks": len(results),
        "reasons": dict(reasons),
        "gold_total_in_repo": sum(r["gold_total_in_repo"] for r in results),
        "gold_in_admitted": sum(r["gold_in_admitted"] for r in results),
        "gold_in_reach": sum(r["gold_in_reach"] for r in results),
        "gold_in_pool": sum(r["gold_in_pool"] for r in results),
        "admitted": sum(r["admitted"] for r in results),
        "reach": sum(r["reach"] for r in results),
        "pool": sum(r["pool"] for r in results),
        "untyped_samples": [s for r in results for s in r["untyped_samples"]][:60],
        "rows": results,
    }
    (out / "diagnose.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("rows", "untyped_samples")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
