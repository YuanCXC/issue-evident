"""132 计分：从已落盘的 `rows.jsonl` 重算全部读数（不调用模型）。

主报：
  · 逐题配对的 Recall@10、补回与挤出（B 对 A）
  · 与同题 127 原始源码臂「自由选 10」（无配额）逐题配对
  · 配额挡掉的目标：预检 `beyond_quota` 在 24 题上的计数
  · 成本：总 prompt token、调用次数、延迟

用法：
  python scripts/2026-11-28-s3-file-groups-score.py --arms <dir>
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]

import importlib.util  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("s132run", "scripts/2026-11-28-s3-file-groups-run.py")
PRE = ROOT / "runs/s3-function-locator/132-file-groups/20261128T0910-precheck"


def paired(rows, left, right):
    """left / right 都是取每题的命中数函数。返回 right 相对 left 的配对读数。"""
    up = [r["iid"] for r in rows if right(r) > left(r)]
    down = [r["iid"] for r in rows if right(r) < left(r)]
    d = [right(r) - left(r) for r in rows]
    return {"up": len(up), "down": len(down),
            "same": len(rows) - len(up) - len(down),
            "delta": sum(d), "p": round(R.exact_p(len(up), len(down)), 6),
            "ci95": R.bootstrap_ci(d), "up_iids": up, "down_iids": down}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", required=True)
    args = ap.parse_args()
    arms = Path(args.arms)
    rows = [json.loads(l) for l in (arms / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    pre = {json.loads(l)["iid"]: json.loads(l)
           for l in (PRE / "rows.jsonl").open(encoding="utf-8") if l.strip()}
    tasks = [json.loads(l) for l in (PRE / "tasks.jsonl").open(encoding="utf-8")
             if l.strip()]
    sample = {t["iid"] for t in tasks}

    req = [json.loads(l) for l in (arms / "requests.jsonl").open(encoding="utf-8")
           if l.strip()] if (arms / "requests.jsonl").exists() else []
    ok = [e for e in req if e.get("status") == "ok"]

    a = lambda r: r["arms"]["A"]["recall10"]  # noqa: E731
    b = lambda r: r["arms"]["B"]["recall10"]  # noqa: E731
    f = lambda r: r["free10_127"]["hits"]     # noqa: E731

    out = {"experiment": "132-file-groups", "stage": "score", "tasks": len(rows),
           "recall10": {"A": sum(a(r) for r in rows), "B": sum(b(r) for r in rows),
                        "free10_127": sum(f(r) for r in rows) if all("free10_127" in r
                                                                     for r in rows) else None},
           "tasks_any_hit": {"A": sum(1 for r in rows if a(r) > 0),
                             "B": sum(1 for r in rows if b(r) > 0),
                             "free10_127": sum(1 for r in rows if f(r) > 0)
                             if all("free10_127" in r for r in rows) else None},
           "paired": {"B_vs_A": paired(rows, a, b)},
           "promoted_total": sum(len(r["promoted"]) for r in rows),
           "evicted_total": sum(len(r["evicted"]) for r in rows),
           "promoted": [{"iid": r["iid"], "key": k} for r in rows for k in r["promoted"]],
           "evicted": [{"iid": r["iid"], "key": k} for r in rows for k in r["evicted"]],
           "delivered": {},
           "quota": {},
           "cost": {},
           "per_task": []}

    if all("free10_127" in r for r in rows):
        out["paired"]["A_vs_127free10"] = paired(rows, f, a)
        out["paired"]["B_vs_127free10"] = paired(rows, f, b)

    for arm in ("A", "B"):
        out["delivered"][arm] = {
            "total": sum(r["arms"][arm]["n_delivered"] for r in rows),
            "p50": statistics.median(r["arms"][arm]["n_delivered"] for r in rows),
            "invalid": sum(r["arms"][arm]["invalid"] for r in rows),
            "dropped_over_quota": sum(sum(r["arms"][arm]["dropped_over_quota"].values())
                                      for r in rows),
        }

    if sample <= set(pre):
        tgts = [t for iid in sample for t in pre[iid]["targets"]]
        out["quota"] = {
            "sample_targets_window": len(tgts),
            "beyond_quota": sum(1 for t in tgts if t["beyond_quota"]),
            "within_quota": sum(1 for t in tgts if not t["beyond_quota"]),
            "tasks_all_targets_beyond": sum(
                1 for iid in sample for _ in [0]
                if pre[iid]["targets"] and all(t["beyond_quota"] for t in pre[iid]["targets"])),
        }

    by_stage = {}
    for stage in ("A", "B1", "B2", "B3"):
        sel = [e for e in ok if e["stage"] == stage]
        by_stage[stage] = {
            "n": len(sel),
            "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in sel),
            "prompt_p50": statistics.median(e.get("prompt_tokens") or 0 for e in sel)
            if sel else None}
    lats = sorted(e.get("latency_s") or 0 for e in ok)
    out["cost"] = {
        "attempts": len(req), "ok": len(ok),
        "rate_limited": sum(1 for e in req if e.get("status") == "rate_limited"),
        "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in ok),
        "completion_tokens": sum(e.get("completion_tokens") or 0 for e in ok),
        "by_stage": by_stage,
        "latency_p50": round(statistics.median(lats), 2) if lats else None,
        "latency_max": round(max(lats), 2) if lats else None,
    }

    for r in rows:
        rec = {"iid": r["iid"], "n_func": r["n_func"],
               "A": a(r), "B": b(r), "free10_127": r.get("free10_127", {}).get("hits"),
               "A_delivered": r["arms"]["A"]["n_delivered"],
               "B_delivered": r["arms"]["B"]["n_delivered"],
               "promoted": r["promoted"], "evicted": r["evicted"]}
        if r["iid"] in pre:
            rec["targets"] = [{"key": t["key"], "group": t["group"],
                               "rank_in_group": t["rank_in_group"], "quota": t["quota"],
                               "beyond_quota": t["beyond_quota"]}
                              for t in pre[r["iid"]]["targets"]]
            rec["groups"] = [{"group": g["group"], "quota": g["quota"],
                              "n_func": g["n_func"], "n_files": g["n_files"]}
                             for g in pre[r["iid"]]["groups"]]
        out["per_task"].append(rec)

    (arms / "score.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("per_task", "promoted",
                                                                "evicted")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
