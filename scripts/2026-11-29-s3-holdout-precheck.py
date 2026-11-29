"""140 冻结 138，用留出题验证整套 S3：零调用预检。

用户 2026-11-29 拟定协议（原文见 experiments/140-holdout-s3/README.md）：

  139 在可展示源码口径下只覆盖 11 个目标、低于 138 的 14 个，原来补回的 9 个也只保住 6 个；
  继续在原 48 题上调换块规则已难判断新增命中能否复现。138 的开发读数是 **35 / 59，未达
  原定的 37 / 59**。140 单独回答一个此前没测过的问题：**固定前 7 个、用作用域补 3 个，
  相比全窗自由选 10，换一批题还能不能带来净增益？**

  题目   从原 299 题中固定随机抽 48 道未用于 131–139 付费试验的题；抽样与规则先冻结
  A 臂   全窗自由选 10
  B 臂   共享 A 的回复，保留前 7 个，按 138 原规则选块并补 3 个
  调用   复用同一全窗请求，每题最多 3 次，共最多 144 次
  计分   主报逐题配对 Recall@10、补回与挤出、多花多少 token 换回多少函数；
         用同一批题的 124、125 缓存同步算历史参照

本脚本只抽样、建窗、建块、组装三份提示、做预算与门核对，**不调用任何模型**。

用法：
  python scripts/2026-11-29-s3-holdout-precheck.py --limit 2
  python scripts/2026-11-29-s3-holdout-precheck.py
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import statistics
import sys
import time
import warnings
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S138 = _load("s140_138", "scripts/2026-11-29-s3-scope-block-fill.py")
S137 = S138.S137
S136 = S138.S136
S135 = S138.S135
S134 = S135.S134
S127 = S135.S127
m = S137.m
E = S134.E

EXPERIMENT = "140-holdout-s3"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
SAMPLE = ROOT / "experiments/140-holdout-s3/sample.json"
SOURCE = S134.SOURCE
PRE127 = S134.PRE127

# ---- 冻结参数（沿用 134 / 135 / 137 / 138）
KEEP = S136.KEEP
FILL = S136.FILL
N_OUT = S135.N_OUT
BLOCK_CAP = S135.BLOCK_CAP
PICK_BLOCKS = S135.PICK_BLOCKS
N_BASE_BLOCKS = S138.N_BASE_BLOCKS
INPUT_CAP = S135.INPUT_CAP
SIG_CHARS = S135.SIG_CHARS
RSS_LIMIT = S135.RSS_LIMIT
TEXT_A = S134.TEXT_A


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def load_sample():
    s = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return s["iids"], s


def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    iids, sample = load_sample()
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [i for i in iids if i not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} sample={len(iids)} keep={KEEP} "
          f"fill={FILL} pick={PICK_BLOCKS} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []

    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(todo, 1):
            w = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                targets = [tuple(t) for t in (gold[iid].get("targets") or [])]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                content = w.content
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                fset = set(files)
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                budget = pre127[iid]["per_func_tok"]

                # ---- A 臂：全窗扁平列表（127 原始片段）
                heads, src = [], []
                for pos, i in enumerate(win, 1):
                    k = keys[pos - 1]
                    mm = meta[i]
                    body, _used, _cut = S127._raw_lines(meta, i, w, budget)
                    first = (w.read_lines(k[0], mm["start"], mm["start"]) or "").strip()
                    heads.append(f"[{pos}] {k[0]}:{mm['start']}-{mm['end']} {k[1]} :: "
                                 f"{clip(first, SIG_CHARS)}")
                    src.append(body)
                flat = ["\n".join([heads[p - 1]] + src[p - 1])
                        for p in range(1, len(win) + 1)]
                prompt_a = TEXT_A + json.dumps({"issue": text, "functions": flat},
                                               ensure_ascii=False)

                # ---- 块清单（135 原规则，无已选标记）
                funcs = [{"id": pos, "path": keys[pos - 1][0],
                          "qname": keys[pos - 1][1],
                          "start": meta[i]["start"], "end": meta[i]["end"]}
                         for pos, i in enumerate(win, 1)]
                blocks, id_to_block, scopes = S135.build_blocks(files, content, funcs)
                assert len(id_to_block) == len(funcs), (iid, len(id_to_block), len(funcs))
                for b in blocks:
                    b["start_ids"] = [x["id"] for x in b["members"]]
                    b["spans"] = [[b["path"], x["start"], x["end"]] for x in b["members"]]
                nav_prompt = S135.build_nav_prompt(text, blocks)

                tgt = {keys.index(t) + 1 for t in targets if t in keys}
                tgt_rows = [{"key": list(keys[p - 1]), "win_rank": p,
                             "block": id_to_block.get(p),
                             "block_size": len(blocks[id_to_block[p] - 1]["members"])
                             if id_to_block.get(p) else None}
                            for p in sorted(tgt)]

                row = {
                    "iid": iid, "n_func": len(win), "n_files": len(fset),
                    "n_blocks": len(blocks), "n_scopes": len(scopes),
                    "per_func_tok": budget,
                    "n_targets_window": len(tgt_rows),
                    "est_a": m.estimate(prompt_a),
                    "est_nav": m.estimate(nav_prompt),
                    "est_a_over_cap": m.estimate(prompt_a) > INPUT_CAP,
                    "est_nav_over_cap": m.estimate(nav_prompt) > INPUT_CAP,
                    "targets": tgt_rows,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid, "n_func": len(win), "per_func_tok": budget,
                    "keys": [list(k) for k in keys],
                    "targets": [list(t) for t in targets],
                    "targets_window": tgt_rows,
                    "blocks": blocks,
                    "id_to_block": {str(k): v for k, v in id_to_block.items()},
                    "prompts": {"A": prompt_a, "nav": nav_prompt},
                    "est": {"A": m.estimate(prompt_a), "nav": m.estimate(nav_prompt)},
                })
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 8 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    built_ids = {t["iid"] for t in built}
    if (outdir / "tasks.jsonl").exists():
        for line in (outdir / "tasks.jsonl").open(encoding="utf-8"):
            if line.strip():
                t = json.loads(line)
                if t["iid"] not in built_ids:
                    built.append(t)
    pos = {iid: i for i, iid in enumerate(iids)}
    built.sort(key=lambda t: pos.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in built) + "\n",
        encoding="utf-8")

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, built, sample, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, sample, errors, elapsed):
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    R = ROOT / "runs/s3-function-locator"
    r124 = {json.loads(l)["iid"]: json.loads(l) for l in
            (R / "124-multiquery-window/20261126-arms/rows.jsonl").open(encoding="utf-8")
            if l.strip()}
    r125 = {json.loads(l)["iid"]: json.loads(l) for l in
            (R / "125-multiquery-rerank/20261126-arms/rows.jsonl").open(encoding="utf-8")
            if l.strip()}
    ids = [r["iid"] for r in rows]
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "keep": KEEP, "fill": FILL, "n_out": N_OUT,
        "block_cap": BLOCK_CAP, "pick_blocks": PICK_BLOCKS,
        "base_blocks": N_BASE_BLOCKS, "errors": errors,
        "sample": sample,
        "n_func": {"p50": p50(r["n_func"] for r in rows),
                   "min": min((r["n_func"] for r in rows), default=None),
                   "max": max((r["n_func"] for r in rows), default=None)},
        "n_blocks": {"p50": p50(r["n_blocks"] for r in rows),
                     "total": sum(r["n_blocks"] for r in rows)},
        "targets_window": sum(r["n_targets_window"] for r in rows),
        "targets_block_known": sum(1 for r in rows for t in r["targets"]
                                   if t["block"] is not None),
        "estimate": {
            "a_p50": p50(r["est_a"] for r in rows),
            "a_max": max((r["est_a"] for r in rows), default=None),
            "a_total": sum(r["est_a"] for r in rows),
            "nav_p50": p50(r["est_nav"] for r in rows),
            "nav_max": max((r["est_nav"] for r in rows), default=None),
            "nav_total": sum(r["est_nav"] for r in rows),
            "over_cap": sum(1 for r in rows
                            if r["est_a_over_cap"] or r["est_nav_over_cap"]),
        },
        "planned_calls": 3 * len(tasks),
        "history": {
            "124_A10": sum(r124[i]["hits"]["A"]["10"] for i in ids),
            "124_B10": sum(r124[i]["hits"]["B"]["10"] for i in ids),
            "125_A10": sum(r125[i]["arms"]["A"]["hits10"] for i in ids),
            "125_B10": sum(r125[i]["arms"]["B"]["hits10"] for i in ids),
            "125_base10": sum(r125[i]["arms"]["A"]["base10"] for i in ids),
        },
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "sample"},
                     ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck",))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    stage_precheck(args)


if __name__ == "__main__":
    main()
