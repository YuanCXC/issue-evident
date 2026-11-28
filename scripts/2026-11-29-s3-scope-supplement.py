"""136 保留全窗判断的前 7 个函数，用作用域查阅补最后 3 个：零调用预检。

用户 2026-11-29 拟定协议（原文见 experiments/136-scope-supplement/README.md）：

  135 单独承担函数提名时上限 34。把它用作**补漏**时上限不同：134 全窗臂的 26 个命中
  都落在前 7 个里；135 选中的作用域另外覆盖 14 个全窗漏掉的目标。逐题计入剩余 3 个
  名额后，这条路线的上限是 **40 / 59**。

  136 的做法：

    前 7 个    复用 134 全窗臂的前 7 个，保持原顺序
    最后 3 个  复用 135 已选作用域的源码，排除已保留的 7 个 ID；千问只从剩余函数中
               直接选最多 3 个，追加到结果末尾
    调用       原 48 题，最多 48 次新增请求；复用前两步的输入与回复

  计分：主报 14 个漏选目标里实际补回多少、最终 Recall@10 与新增 token；
  同时报 134 全窗原始末 3 位的命中。

本脚本只组装候选清单与提示、算机械上限与预算，**不调用任何模型**。

用法：
  python scripts/2026-11-29-s3-scope-supplement.py --stage precheck --limit 2
  python scripts/2026-11-29-s3-scope-supplement.py --stage precheck
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import random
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


S135 = _load("s136_135", "scripts/2026-11-28-s3-scope-nav.py")
S127 = S135.S127
m = S135.m

EXPERIMENT = "136-scope-supplement"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
PRE134 = S135.PRE134
PRE135 = ROOT / "runs/s3-function-locator/135-scope-nav/20261128T2237-precheck/tasks.jsonl"
RUN134 = ROOT / "runs/s3-function-locator/134-frozen-groups/20261128T1838-arms/rows.jsonl"
RUN135 = ROOT / "runs/s3-function-locator/135-scope-nav/20261128T2245-nav/rows.jsonl"

# ---- 冻结参数
N_TASK = 48
SEED = 20261128
KEEP = 7
"""全窗臂保留的前几个函数（用户指定）。"""
FILL = 3
"""作用域补漏的名额（用户指定）。"""
N_OUT = S135.N_OUT
INPUT_CAP = S135.INPUT_CAP
SIG_CHARS = S135.SIG_CHARS
RSS_LIMIT = S135.RSS_LIMIT

TEXT_SUPP = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and a set of candidate functions: the functions that live in the code blocks a "
    "previous step judged relevant, excluding functions already chosen. Every function carries "
    "an id, its repository path, its line span, its qualified name, its signature, and an "
    "excerpt of its source. The listing order carries no meaning. Read the issue and the "
    "functions, then choose at most {fill} functions that are most likely to require edits for "
    "this issue, most likely first. Choose only by id. Return one JSON object "
    "{{\"functions\":[{{\"id\":1}},{{\"id\":2}}]}}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


# ------------------------------------------------------------------ 输入
def load_prior():
    r134 = [json.loads(l) for l in RUN134.open(encoding="utf-8") if l.strip()]
    r135 = [json.loads(l) for l in RUN135.open(encoding="utf-8") if l.strip()]
    tasks = [json.loads(l) for l in PRE135.open(encoding="utf-8") if l.strip()]
    assert [r["iid"] for r in r134] == [r["iid"] for r in r135] == [t["iid"] for t in tasks]
    return ({r["iid"]: r for r in r134}, {r["iid"]: r for r in r135},
            {t["iid"]: t for t in tasks}, [t["iid"] for t in tasks])


def kept_and_pool(task, arm_a, nav):
    """返回 (保留的窗口 ID 列表, 候选池窗口 ID 列表)。候选池 = 135 所选块内函数 − 保留。

    两个 ID 序列都按原有顺序：保留按 134 全窗臂回复顺序，候选池按块 ID → 块内顺序。
    """
    kept = []
    for vid in arm_a["picks"][:KEEP]:
        if vid not in kept:
            kept.append(vid)
    kset = set(kept)
    pool = []
    for bid in nav["picked_blocks"]:
        for vid in task["blocks"][bid - 1]["start_ids"]:
            if vid not in kset and vid not in pool:
                pool.append(vid)
    return kept, pool


# ------------------------------------------------------------------ 主流程
def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    r134, r135, tasks, order = load_prior()
    pre134 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE134.open(encoding="utf-8") if l.strip()}

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [iid for iid in order if iid not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} keep={KEEP} fill={FILL} model_calls=0",
          flush=True)
    started = time.monotonic()
    errors = 0
    built = []

    # ---- 机械核算（不读源码）：14 个漏选目标、上限 40、随机与 oracle
    gain_rows = []
    for iid in order:
        t, a, nav = tasks[iid], r134[iid]["arms"]["A"], r135[iid]
        tgt = {x["win_rank"] for x in t["targets_window"]}
        kept, _pool = kept_and_pool(t, a, nav)
        base_hit = tgt & set(kept)
        extra = (tgt & set(nav["covered_ids"])) - set(kept)
        gain_rows.append({"iid": iid, "n_targets": len(tgt),
                          "kept_hit": len(base_hit), "extra": len(extra),
                          "bound": len(base_hit) + min(FILL, len(extra))})
    mech = {
        "targets_window": sum(r["n_targets"] for r in gain_rows),
        "kept7_hits": sum(r["kept_hit"] for r in gain_rows),
        "extras": sum(r["extra"] for r in gain_rows),
        "tasks_with_extra": sum(1 for r in gain_rows if r["extra"]),
        "bound_total": sum(r["bound"] for r in gain_rows),
    }
    print(f"  mechanical {json.dumps(mech, ensure_ascii=False)}", flush=True)

    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(todo, 1):
            w = None
            try:
                t, a, nav = tasks[iid], r134[iid]["arms"]["A"], r135[iid]
                kept, pool = kept_and_pool(t, a, nav)
                tgt = {x["win_rank"] for x in t["targets_window"]}
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                win_order = sorted(range(len(meta)),
                                   key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                paths = []
                for k in pre134[iid]["keys"]:
                    if k[0] not in paths:
                        paths.append(k[0])
                fset = set(paths)
                win = [i for i in win_order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                assert [tuple(k) for k in pre134[iid]["keys"]] == keys, iid
                budget = pre134[iid]["per_func_tok"]
                idx_of = {pos: i for pos, i in enumerate(win, 1)}

                blocks, src_tok_of = [], {}
                for local, vid in enumerate(pool, 1):
                    i = idx_of[vid]
                    mm = meta[i]
                    body, used, _cut = S127._raw_lines(meta, i, w, budget)
                    first = (w.read_lines(mm["path"], mm["start"], mm["start"]) or "").strip()
                    head = (f"[{local}] {mm['path']}:{mm['start']}-{mm['end']} "
                            f"{mm['qname']} :: {clip(first, SIG_CHARS)}")
                    blocks.append({"local": local, "win": vid,
                                   "qname": mm["qname"], "path": mm["path"],
                                   "start": mm["start"], "end": mm["end"]})
                    src_tok_of[vid] = used
                    blocks[local - 1]["text"] = "\n".join([head] + body)

                prompt = TEXT_SUPP.format(fill=FILL) + json.dumps(
                    {"issue": text, "functions": [b["text"] for b in blocks]},
                    ensure_ascii=False)

                pool_tgt = sorted(v for v in pool if v in tgt)
                rng = random.Random(SEED + n)
                rand_hits = []
                for _ in range(500):
                    take = rng.sample(pool, min(FILL, len(pool)))
                    rand_hits.append(len([v for v in take if v in tgt]))
                row = {
                    "iid": iid,
                    "n_func": len(win),
                    "kept": kept, "n_kept": len(kept),
                    "pool": pool, "n_pool": len(pool),
                    "n_targets_window": len(tgt),
                    "kept_hit": len(tgt & set(kept)),
                    "extra_targets": sorted(set(nav["covered_ids"]) - set(kept)),
                    "n_extra": len((tgt & set(nav["covered_ids"])) - set(kept)),
                    "pool_targets": pool_tgt,
                    "n_pool_targets": len(pool_tgt),
                    "oracle_fill": min(FILL, len(pool_tgt)),
                    "random_fill_mean": round(statistics.mean(rand_hits), 3),
                    "n_blocks_135": len(nav["picked_blocks"]),
                    "src_tok": sum(src_tok_of[v] for v in pool),
                    "src_tok_p50": statistics.median([src_tok_of[v] for v in pool])
                    if pool else 0,
                    "estimate": m.estimate(prompt),
                    "chars": len(prompt),
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid,
                    "n_func": len(win),
                    "per_func_tok": budget,
                    "keys": [list(k) for k in keys],
                    "targets": pre134[iid]["targets"],
                    "targets_window": t["targets_window"],
                    "kept": kept,
                    "pool": pool,
                    "pool_meta": [{kk: b[kk] for kk in
                                   ("local", "win", "qname", "path", "start", "end")}
                                  for b in blocks],
                    "prompts": {"supp": prompt},
                    "est": {"supp": m.estimate(prompt)},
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
    pos = {iid: i for i, iid in enumerate(order)}
    built.sort(key=lambda t: pos.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in built) + "\n",
        encoding="utf-8")

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, built, mech, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, mech, errors, elapsed):
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "keep": KEEP, "fill": FILL, "n_out": N_OUT,
        "errors": errors,
        "mechanical": mech,
        "n_kept": {"p50": p50(r["n_kept"] for r in rows),
                   "min": min((r["n_kept"] for r in rows), default=None),
                   "max": max((r["n_kept"] for r in rows), default=None),
                   "lt_keep": sum(1 for r in rows if r["n_kept"] < KEEP)},
        "n_pool": {"p50": p50(r["n_pool"] for r in rows),
                   "min": min((r["n_pool"] for r in rows), default=None),
                   "max": max((r["n_pool"] for r in rows), default=None),
                   "lt_fill": sum(1 for r in rows if r["n_pool"] < FILL)},
        "pool_targets": sum(r["n_pool_targets"] for r in rows),
        "oracle_fill_total": sum(r["oracle_fill"] for r in rows),
        "oracle_final_recall": mech["kept7_hits"] + sum(r["oracle_fill"] for r in rows),
        "random_fill_mean_total": round(sum(r["random_fill_mean"] for r in rows), 3),
        "src_tok": {"p50": p50(r["src_tok"] for r in rows),
                    "total": sum(r["src_tok"] for r in rows)},
        "estimate": {"p50": p50(r["estimate"] for r in rows),
                     "max": max((r["estimate"] for r in rows), default=None),
                     "over_cap": sum(1 for r in rows if r["estimate"] > INPUT_CAP)},
        "planned_calls": len(tasks),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck",))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    stage_precheck(args)


if __name__ == "__main__":
    main()
