"""S3 入口读数：对象与范围、基线、上限，全部零调用。

S3 由用户 2026-11-24 定义：S1 与 S2 已给出候选文件，结合 issue 判断其中哪些函数最可能
需要修改，并给出排序。度量是函数 Recall@10，候选文件名单与预算固定。

任何 S3 规则要能计分，先得在同一批题、同一份候选文件名单上有三个数：

  baseline  当前窗内函数序，即 order_global（s0_rank, path, qname，剔测试路径）；
            对应 112 的两臂 s1_10（只有 S1 前 10）与 s1_10_plus（S1 前 10 + S2 五文件）
  ceiling   候选文件集里实际含多少个 gold 函数；任何排序规则在 K=10 都不可能超过这个数
  gap       ceiling − baseline，即「文件已到位但函数没排进前 10」的个数

三个数都从已落盘的 112 rows.jsonl 与冻结 gold 读出，不重建快照，不调用模型。

分母用全部 299 道有效题，不用 42 道 S1 漏选题：42 道上 s1_10 臂按构造必然为 0，
只比 42 题看不到「新规则是否挤掉本来已排对的函数」。42 题子集另列，供与 S2 阶段
读数对接。

用法：
  python scripts/2026-11-24-s3-stage-baseline.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0

eval_spec = importlib.util.spec_from_file_location(
    "eval115", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT = ROOT / "runs/s3-function-locator/_stage-baseline/20261124-stage-baseline"
KS = (6, 8, 10, 20)
ARMS = ("s1_10", "s1_10_plus")


def fileset(arm, row):
    return set(row["s1_10"]) if arm == "s1_10" else set(row["s1_10"]) | set(row["extra"])


def block(rows, gold, label):
    out = {"label": label, "tasks": len(rows),
           "n_gold_functions": sum(r["n_gold"] for r in rows), "arms": {}}
    for arm in ARMS:
        hits = {str(k): sum(r["cells"][arm]["hits"][str(k)] for r in rows) for k in KS}
        in_file = capped = 0
        per_k = {str(k): 0 for k in KS}
        for r in rows:
            targets = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
            fset = fileset(arm, r)
            inside = [t for t in targets if t[0] in fset]
            in_file += len(inside)
            for k in KS:
                per_k[str(k)] += min(k, len(inside))
        unrealized_tasks = []
        for r in rows:
            targets = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
            fset = fileset(arm, r)
            gap = len({t for t in targets if t[0] in fset}) - r["cells"][arm]["hits"]["10"]
            if gap > 0:
                unrealized_tasks.append({"iid": r["iid"], "unrealized": gap})
        out["arms"][arm] = {
            "hits": hits,
            "recall_rate": {str(k): round(hits[str(k)] / max(1, out["n_gold_functions"]), 4)
                            for k in KS},
            "tasks_with_any_hit": {str(k): sum(1 for r in rows
                                               if r["cells"][arm]["hits"][str(k)] > 0)
                                   for k in KS},
            "n_cand_median": sorted(r["cells"][arm]["n_cand"] for r in rows)[len(rows) // 2],
            "gold_functions_in_files": in_file,
            "ceiling_perfect_rank": per_k,
            "gap_at_10": per_k["10"] - hits["10"],
            "tasks_with_gap_at_10": len(unrealized_tasks),
            "unrealized_tasks": unrealized_tasks,
        }
    return out


def main():
    rows = [json.loads(l) for l in SOURCE.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(P0.lite_ids())

    missed = [r for r in rows if not r["gold_file_in_s1_10"] and r["n_gold"] > 0]
    unresolved = sorted(r["iid"] for r in rows if r["n_gold"] == 0)

    summary = {
        "source": str(SOURCE.relative_to(ROOT)).replace("\\", "/"),
        "tasks_total": len(rows),
        "excluded_unresolved_targets": unresolved,
        "all299": block(rows, gold, "全部 299 道有效题"),
        "missed": block(missed, gold, "S1 前 10 未含 gold 文件且有目标函数的题"),
    }

    detail = []
    for r in sorted(rows, key=lambda r: r["iid"]):
        targets = {tuple(t) for t in (gold[r["iid"]].get("targets") or [])}
        row = {"iid": r["iid"], "n_gold": r["n_gold"],
               "gold_file_in_s1_10": r["gold_file_in_s1_10"],
               "n_extra_files": len(r["extra"]),
               "hit10": {arm: r["cells"][arm]["hits"]["10"] for arm in ARMS},
               "in_file": {}, "unrealized": {}}
        for arm in ARMS:
            fset = fileset(arm, r)
            inside = {t for t in targets if t[0] in fset}
            row["in_file"][arm] = len(inside)
            row["unrealized"][arm] = len(inside) - r["cells"][arm]["hits"]["10"]
        detail.append(row)
    summary["detail_note"] = "unrealized = 该文件集内 gold 函数个数 − 前 10 命中数"

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_bytes(
        (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    (OUT / "per_task.jsonl").write_bytes(
        "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in detail).encode("utf-8"))

    for name in ("all299", "missed"):
        b = summary[name]
        print(f"\n[{b['label']}] {b['tasks']} 题，{b['n_gold_functions']} 个 gold 函数")
        for arm in ARMS:
            v = b["arms"][arm]
            print(f"  {arm:12s} hits@K {v['hits']}")
            print(f"  {'':12s} in-file {v['gold_functions_in_files']} "
                  f"ceiling@10 {v['ceiling_perfect_rank']['10']} "
                  f"gap@10 {v['gap_at_10']} cand_med {v['n_cand_median']}")
    if unresolved:
        print(f"\n排除（目标函数未解出）：{len(unresolved)} 道 {unresolved}")
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
