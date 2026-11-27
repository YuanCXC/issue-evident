"""131 三臂计分（从已落盘的 rows / requests 重算，不发新请求）。

修正一处计分口径：C 臂的候选是**整窗函数**（编号 1..n_func），目标的正确定位是目标在窗口内的
BM25 名次 `target_rank`，不是 5 候选里的 `target_pos`。A / B 臂候选为 5 个，仍按 `target_pos`。

用法：
  python scripts/2026-11-27-s3-three-arm-score.py --dir <run dir>
"""
from __future__ import annotations

import argparse
import json
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRECHECK = ROOT / "runs/s3-function-locator/131-evidence-vs-window/20261127T2240-precheck"
ARMS = ("A", "B", "C")


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def bootstrap_ci(values, draws=2000, seed=20261127):
    import random
    rng = random.Random(seed)
    n = len(values)
    if not n:
        return [0, 0]
    means = [sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(draws)]
    means.sort()
    return [round(means[int(0.025 * draws)], 4), round(means[int(0.975 * draws)], 4)]


def decode_one(parsed, limit):
    values = parsed.get("functions") if isinstance(parsed, dict) else None
    if not isinstance(values, list):
        return None
    for value in values:
        cid = None
        if isinstance(value, dict):
            for name in ("id", "idx", "index"):
                v = value.get(name)
                if isinstance(v, int) and not isinstance(v, bool):
                    cid = v
                    break
        elif isinstance(value, int) and not isinstance(value, bool):
            cid = value
        if isinstance(cid, int) and 1 <= cid <= limit:
            return cid
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()
    outdir = Path(args.dir)
    if not outdir.is_absolute():
        outdir = ROOT / outdir

    tasks = {}
    for line in (PRECHECK / "tasks.jsonl").open(encoding="utf-8"):
        if line.strip():
            t = json.loads(line)
            tasks[t["iid"]] = t
    req = {}
    for line in (outdir / "requests.jsonl").open(encoding="utf-8"):
        if not line.strip():
            continue
        e = json.loads(line)
        if e["status"] == "ok":
            req[(e["iid"], e["stage"])] = e
    verdicts = {}
    for i in (1, 2, 3):
        p = PRECHECK / "checker" / f"verdict{i}.json"
        if p.exists():
            for v in json.loads(p.read_text(encoding="utf-8")):
                verdicts[v["iid"]] = v

    rows = []
    for iid in sorted(tasks):
        t = tasks[iid]
        row = {"iid": iid, "tier": t["tier"], "target_pos": t["target_pos"],
               "target_rank": t["target_rank"], "n_func": t["n_func"], "arms": {}}
        for arm in ARMS:
            e = req.get((iid, arm))
            limit = t["n_func"] if arm == "C" else 5
            pick = None if e is None else decode_one(json.loads(e["text"]), limit)
            if arm == "C":
                correct = pick == t["target_rank"]
            else:
                correct = pick == t["target_pos"]
            row["arms"][arm] = {"pick": pick, "correct": bool(correct),
                                "raw": None if e is None else e["text"][:120],
                                "prompt_tokens": None if e is None else e.get("prompt_tokens")}
        row["checker"] = {"pick": verdicts.get(iid, {}).get("id"),
                          "correct": verdicts.get(iid, {}).get("id") == t["target_pos"],
                          "confidence": verdicts.get(iid, {}).get("confidence")}
        rows.append(row)

    out = {"experiment": "131-evidence-vs-window", "stage": "arms", "tasks": len(rows),
           "arms": {}, "flips": {}, "checker": {}, "requests": {}}
    for arm in ARMS:
        out["arms"][arm] = {
            "correct": sum(1 for r in rows if r["arms"][arm]["correct"]),
            "n": len(rows),
            "missing": sum(1 for r in rows if r["arms"][arm]["pick"] is None),
            "correct_miss": sum(1 for r in rows if r["tier"] == "miss"
                                and r["arms"][arm]["correct"]),
            "correct_hit": sum(1 for r in rows if r["tier"] == "hit"
                               and r["arms"][arm]["correct"]),
        }
    for x, y in (("A", "B"), ("B", "C"), ("A", "C")):
        up = [r["iid"] for r in rows
              if r["arms"][y]["correct"] and not r["arms"][x]["correct"]]
        down = [r["iid"] for r in rows
                if r["arms"][x]["correct"] and not r["arms"][y]["correct"]]
        d = [int(r["arms"][y]["correct"]) - int(r["arms"][x]["correct"]) for r in rows]
        out["flips"][f"{y}_vs_{x}"] = {
            "up": len(up), "down": len(down), "same": len(rows) - len(up) - len(down),
            "delta": len(up) - len(down), "p": round(exact_p(len(up), len(down)), 6),
            "ci95": bootstrap_ci(d), "up_iids": up, "down_iids": down,
        }
    out["checker"] = {
        "n": len([r for r in rows if r["checker"]["pick"] is not None]),
        "correct": sum(1 for r in rows if r["checker"]["correct"]),
        "correct_miss": sum(1 for r in rows if r["tier"] == "miss"
                            and r["checker"]["correct"]),
        "correct_hit": sum(1 for r in rows if r["tier"] == "hit"
                           and r["checker"]["correct"]),
        "cannot_tell": [r["iid"] for r in rows if r["checker"]["pick"] is None],
        "model_B_wrong_but_checker_right": [r["iid"] for r in rows
                                            if r["checker"]["correct"]
                                            and not r["arms"]["B"]["correct"]],
        "A_wrong_B_right": [r["iid"] for r in rows
                            if not r["arms"]["A"]["correct"] and r["arms"]["B"]["correct"]],
        "B_right_C_wrong": [r["iid"] for r in rows
                            if r["arms"]["B"]["correct"] and not r["arms"]["C"]["correct"]],
        "agreement_B": sum(1 for r in rows
                           if r["checker"]["correct"] and r["arms"]["B"]["correct"]),
    }
    ok = list(req.values())
    by_arm = {}
    for arm in ARMS:
        sel = [e for e in ok if e["stage"] == arm]
        vals = sorted(e.get("prompt_tokens") or 0 for e in sel)
        by_arm[arm] = {"n": len(sel),
                       "prompt_tokens": sum(vals),
                       "prompt_median": vals[len(vals) // 2] if vals else None}
    out["requests"] = {
        "ok": len(ok),
        "by_arm": by_arm,
        "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in ok),
    }

    (outdir / "score.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    (outdir / "rows_scored.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
