"""128 正式比较：四臂 × 299 题，只新发 C1 / C2。

`A` / `B` 的提示与 127 实跑逐题 sha256 相同（预检 299/299），直接复用 127 的回复，
不重发请求。本轮新增 **598** 次调用（`C1` / `C2` × 299 题）。

用法：
  python scripts/2026-11-27-s3-binding-run.py --limit 6
  python scripts/2026-11-27-s3-binding-run.py
  python scripts/2026-11-27-s3-binding-run.py --iids a,b      # 续跑指定题
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import statistics
import sys
import time
import warnings
from datetime import datetime
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402

import importlib

_spec127 = importlib.util.spec_from_file_location(
    "base127", ROOT / "scripts/2026-11-26-s3-conditional-outcome.py")
s127 = importlib.util.module_from_spec(_spec127)
_spec127.loader.exec_module(s127)

_spec128 = importlib.util.spec_from_file_location(
    "base128", ROOT / "scripts/2026-11-27-s3-binding-ablation.py")
s128 = importlib.util.module_from_spec(_spec128)
_spec128.loader.exec_module(s128)

PREV = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts"
RUNS = ROOT / "runs/s3-function-locator/128-conditional-binding-ablation"
ARMS = ("A", "B", "C1", "C2")
K_LIST = s127.K_LIST
N_OUT = s127.N_OUT
RSS_LIMIT = s127.RSS_LIMIT


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def load_prev():
    """127 的 A / B 回复：{(iid, stage): (prompt_sha256, parsed)} 取最后一条 ok。"""
    out = {}
    path = PREV / "20261126-arms/requests.jsonl"
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("status") != "ok":
            continue
        text = ev.get("text") or ""
        parsed = None
        try:
            parsed = s127.json_object(text)
        except Exception:
            ids = [int(x) for x in __import__("re").findall(r'"id"\s*:\s*(\d+)', text)]
            if ids:
                parsed = {"functions": [{"id": i} for i in ids]}
        if parsed is None:
            continue
        out[(ev["iid"], ev["stage"])] = (ev["prompt_sha256"], parsed)
    return out


def run(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in s127.SOURCE.open(encoding="utf-8") if l.strip()}
    gold = s127.E.load_gold(P0.lite_ids())
    prev = load_prev()
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [x for x in iids if x in want]
    if args.limit:
        iids = iids[: args.limit]
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-arms"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [i for i in iids if i not in done]

    print(f"stage=run tasks={len(todo)} arms={list(ARMS)} "
          f"reuse_127={sum(1 for i in todo for a in ('A', 'B') if (i, a) in prev)} "
          f"new_requests={2 * len(todo)} model={s127.MODEL}", flush=True)
    client = s127.Client(outdir)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    with rows_path.open("a", encoding="utf-8") as stream:
        for n, iid in enumerate(todo, 1):
            w = None
            try:
                r0 = prior[iid]
                fset = set(list(r0["s1_10"]) + list(r0["extra"]))
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                qset = set(terms)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                rank = {k: p for p, k in enumerate(keys, 1)}
                plan = s127.plan_budgets(meta, win, w, text)
                budget = plan["per_func_tok"]
                row = {"iid": iid, "n_gold": len(targets), "n_func": len(win),
                       "per_func_tok": budget, "arms": {}}
                for arm in ARMS:
                    blocks, st = s128.render(meta, win, w, qset, budget, arm,
                                             plan["heads"])
                    prompt = s127.build_prompt(text, blocks)
                    digest = sha256(prompt.encode("utf-8")).hexdigest()
                    reused = False
                    cached = prev.get((iid, arm))
                    if cached and cached[0] == digest:
                        parsed = cached[1]
                        reused = True
                    else:
                        if cached:
                            print(f"  {iid}:{arm} prompt differs from 127, resending",
                                  flush=True)
                        assert s127.m.estimate(prompt) <= s127.INPUT_CAP, \
                            (iid, arm, s127.m.estimate(prompt))
                        parsed = client.request(iid, arm, prompt)
                    picked, invalid = s127.decode(parsed, len(win))
                    hit_keys = [keys[c - 1] for c in picked]
                    hit = {k for k in hit_keys if k in targets}
                    row["arms"][arm] = {
                        "picks": picked, "invalid": invalid, "n_picks": len(picked),
                        "reused_127": reused,
                        "hits": {str(k): sum(1 for x in hit_keys[:k] if x in targets)
                                 for k in K_LIST},
                        "hit_keys": [list(k) for k in hit],
                        "hit_ranks": sorted(rank[k] for k in hit),
                        "src_tok": st["src_tok"], "facts": st["facts"],
                        "kept": st["kept"], "raw": st["raw"],
                        "head_only": st["head_only"],
                        "else_vis": st["else_vis"], "return_vis": st["return_vis"],
                    }
                for x, y in (("C1", "A"), ("C2", "B"), ("C1", "B"), ("C2", "A")):
                    xs = {tuple(k) for k in row["arms"][x]["hit_keys"]}
                    ys = {tuple(k) for k in row["arms"][y]["hit_keys"]}
                    row[f"{x}_vs_{y}_promoted"] = [list(k) for k in (xs - ys)]
                    row[f"{x}_vs_{y}_evicted"] = [list(k) for k in (ys - xs)]
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            peak = max(peak, memguard.rss_mb())
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 10 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB peak={peak:.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)
    client.close()
    print(f"done {outdir} errors={errors} peak_rss={peak:.0f}MiB "
          f"{time.monotonic()-started:.0f}s")
    analyse(outdir, peak, time.monotonic() - started)


def analyse(outdir, peak=None, elapsed=None):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8")
            if l.strip()]
    req = [json.loads(l) for l in (outdir / "requests.jsonl").open(encoding="utf-8")
           if l.strip()] if (outdir / "requests.jsonl").exists() else []
    cells = {}
    for arm in ARMS:
        cells[arm] = {
            "hits": {str(k): sum(r["arms"][arm]["hits"][str(k)] for r in rows)
                     for k in K_LIST},
            "tasks_any10": sum(1 for r in rows if r["arms"][arm]["hits"]["10"]),
            "invalid": sum(r["arms"][arm]["invalid"] for r in rows),
            "n_picks": sum(r["arms"][arm]["n_picks"] for r in rows),
            "src_tok": sum(r["arms"][arm]["src_tok"] for r in rows),
            "facts": sum(r["arms"][arm]["facts"] for r in rows),
            "kept": sum(r["arms"][arm]["kept"] for r in rows),
            "raw": sum(r["arms"][arm]["raw"] for r in rows),
            "head_only": sum(r["arms"][arm]["head_only"] for r in rows),
            "else_vis": sum(r["arms"][arm]["else_vis"] for r in rows),
            "return_vis": sum(r["arms"][arm]["return_vis"] for r in rows),
            "micro10": round(sum(r["arms"][arm]["hits"]["10"] for r in rows) / s127.ANC_WINDOW, 4),
        }

    def paired(x, y, k):
        up = down = same = 0
        diffs = []
        for r in rows:
            a = r["arms"][x]["hits"][str(k)]
            b = r["arms"][y]["hits"][str(k)]
            if a > b:
                up += 1
            elif a < b:
                down += 1
            else:
                same += 1
            diffs.append(a - b)
        return {"up": up, "down": down, "same": same, "delta": sum(diffs),
                "p": round(s127.exact_p(up, down), 6),
                "ci95": s127.bootstrap_ci(diffs)}

    pairs = [("C1", "A"), ("C2", "B"), ("C1", "B"), ("C2", "A"), ("B", "A")]
    out = {"experiment": "128-conditional-binding-ablation", "tasks": len(rows),
           "gold": sum(r["n_gold"] for r in rows), "window_ceiling": s127.ANC_WINDOW,
           "cells": cells,
           "paired": {f"{x}_vs_{y}": {str(k): paired(x, y, k) for k in K_LIST}
                      for x, y in pairs},
           "swap": {f"{x}_vs_{y}": {
               "promoted": sum(len(r[f"{x}_vs_{y}_promoted"]) for r in rows),
               "evicted": sum(len(r[f"{x}_vs_{y}_evicted"]) for r in rows)}
               for x, y in pairs if f"{x}_vs_{y}_promoted" in rows[0]},
           "requests": {"total": len(req),
                        "ok": sum(1 for e in req if e.get("status") == "ok"),
                        "reused_127": sum(1 for r in rows for a in ("A", "B")
                                          if r["arms"][a]["reused_127"])},
           "peak_rss_mb": round(peak, 1) if peak else None,
           "elapsed_s": round(elapsed, 1) if elapsed else None}
    (outdir / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iids", default="")
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
