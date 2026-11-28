"""134 冻结分组方案，用新抽的题比较完整流程：零调用预检。

用户 2026-11-28 拟定协议（原文见 experiments/134-frozen-groups/README.md）：

  133 之后把**交付格式**这一变量固定回「实际使用的两种流程」：

    A  全窗直接定位：一次看完同样的 15 个文件，扁平一份列表，**自由选 10 个函数**
    B  分组直接定位：同样的函数与源码，按 132 冻结的规则分三组，各自选 4 / 3 / 3，直接拼接

  从原题池固定抽 **48 道未用于 131–133 付费试验的题**，两臂同批运行，共 **192 次请求**。
  先由零调用预检报实际 token 预算。主报逐题配对 Recall@10、补回与挤出，同时记录有效
  交付数、错组数与成本。分组、配额与调用次数共同构成 B 这一流程。

  134 的两套流程同时留作后续大模型对照的接口定义，8B 的方向不论正负都保留同样定义。

本脚本只做抽样、分组、四份提示组装与预算核对，**不调用任何模型**。
正式运行由 `2026-11-28-s3-frozen-groups-run.py` 执行。

用法：
  python scripts/2026-11-28-s3-frozen-groups.py --stage precheck --limit 2
  python scripts/2026-11-28-s3-frozen-groups.py --stage precheck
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


S132 = _load("s134_132", "scripts/2026-11-28-s3-file-groups.py")
S127 = S132.S127
m = S127.m
E = S127.E

EXPERIMENT = "134-frozen-groups"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
SOURCE = S132.SOURCE
RUN127 = S132.RUN127
PRE127 = S132.PRE127
PRE131 = S132.PRE131
PRE132 = ROOT / "runs/s3-function-locator/132-file-groups/20261128T0910-precheck/summary.json"
PRE133 = ROOT / "runs/s3-function-locator/133-group-schema/20261128T1530-precheck/summary.json"

# ---- 冻结参数
N_GROUP = S132.N_GROUP
QUOTAS = S132.QUOTAS
N_OUT = S132.N_OUT
N_TASK = 48
SEED = 20261128
INPUT_CAP = S132.INPUT_CAP
SIG_CHARS = S132.SIG_CHARS
RSS_LIMIT = S132.RSS_LIMIT

TEXT_A = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the complete list of functions available in the selected files. Every function "
    "carries an id, its repository path, its line span, its qualified name, its signature, and "
    "an excerpt of its source. The listing order carries no meaning. Read the issue and the "
    "functions, then choose the TEN functions most likely to require edits for this issue, most "
    "likely first. Choose only by id. Return one JSON object "
    "{\"functions\":[{\"id\":1},{\"id\":2}]}.\n"
)

TEXT_B = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the functions available in the selected files. Those functions are split into "
    "{n} groups in a larger listing; this request shows exactly ONE of those groups and the "
    "files it covers. Every function carries an id, its repository path, its line span, its "
    "qualified name, its signature, and an excerpt of its source. The listing order carries no "
    "meaning. The group carries a quota. Read the issue and the functions, then choose from "
    "this group exactly the number of functions given by its quota, most likely first. Return "
    "one JSON object with one array named \"group_{k}\" holding exactly "
    "{quota} ids chosen from this group, in order; do not leave it short. Return only ids, "
    "for example {{\"group_{k}\":[1,2]}}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def tok(text):
    return m.estimate(text) - 128


# ------------------------------------------------------------------ 抽样
def pick_tasks():
    """263 题池减去 131 / 132 / 133 已付费的题，再用固定种子抽 48 题。

    131：`summary.json` 的 `chosen.miss + chosen.hit`（24 题）。
    132：133 预检 `selection.reused132`（132 的 24 题，133 正式段原样复用）。
    133：133 预检 `selection.pilot`（6 题试跑）。
    """
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    pool = [iid for iid in sorted(pre127) if pre127[iid]["gold_in_window"] > 0]
    forbid131, forbid132, forbid133 = set(), set(), set()
    if PRE131.exists():
        s = json.loads(PRE131.read_text(encoding="utf-8"))
        forbid131 = set(s["chosen"]["miss"]) | set(s["chosen"]["hit"])
    if PRE133.exists():
        s = json.loads(PRE133.read_text(encoding="utf-8"))
        forbid132 = set(s["selection"]["reused132"])
        forbid133 = set(s["selection"]["pilot"])
    forbid = forbid131 | forbid132 | forbid133
    elig = [iid for iid in pool if iid not in forbid]
    rng = random.Random(SEED)
    chosen = sorted(rng.sample(sorted(elig), N_TASK))
    return chosen, {
        "seed": SEED, "pool_gold_in_window": len(pool),
        "forbidden": {"131": len(forbid131), "132": len(forbid132),
                      "133": len(forbid133), "union": len(forbid)},
        "pool_after_forbid": len(elig),
        "pool_targets": sum(pre127[i]["gold_in_window"] for i in elig),
        "sample_targets": sum(pre127[i]["gold_in_window"] for i in chosen),
    }


# ------------------------------------------------------------------ 提示
def build_a(text, blocks):
    return TEXT_A + json.dumps({"issue": text, "functions": blocks},
                               ensure_ascii=False)


def build_b(text, g, blocks):
    payload = {"issue": text, "group": g["group"], "quota": g["quota"],
               "files": g["files"], "functions": blocks}
    return TEXT_B.format(n=N_GROUP, k=g["group"], quota=g["quota"]) + \
        json.dumps(payload, ensure_ascii=False)


# ------------------------------------------------------------------ 主流程
def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    rows127 = {json.loads(l)["iid"]: json.loads(l)
               for l in RUN127.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    chosen, sel = pick_tasks()

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    iids = [i for i in chosen if i not in done]
    if args.limit:
        iids = iids[: args.limit]

    print(f"stage=precheck tasks={len(iids)} sample={len(chosen)} groups={N_GROUP} "
          f"quotas={list(QUOTAS)} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                s1_pos = {p: i for i, p in enumerate(files, 1)}
                targets = [tuple(t) for t in (gold[iid].get("targets") or [])]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                fset = set(files)
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                budget = pre127[iid]["per_func_tok"]

                # 127 原始源码片段：同一函数、同一 per_func_tok、同一取行规则
                heads, src, file_tok = [], [], {}
                for pos, i in enumerate(win, 1):
                    k = keys[pos - 1]
                    mm = meta[i]
                    body, used, _cut = S127._raw_lines(meta, i, w, budget)
                    first = (w.read_lines(k[0], mm["start"], mm["start"]) or "").strip()
                    heads.append(f"[{pos}] {k[0]}:{mm['start']}-{mm['end']} {k[1]} :: "
                                 f"{clip(first, SIG_CHARS)}")
                    src.append(body)
                    file_tok[k[0]] = file_tok.get(k[0], 0) + used

                flat_blocks = ["\n".join([heads[p - 1]] + src[p - 1])
                               for p in range(1, len(win) + 1)]
                prompt_a = build_a(text, flat_blocks)

                groups = S132.group_files(file_tok, s1_pos)
                file_of = {k[0] for k in keys}
                gid_of_file = {p: g["group"] for g in groups for p in g["files"]}
                missing = sorted(file_of - set(gid_of_file))
                assert not missing, (iid, missing)

                blocks_by_group, ids_by_group = {}, {}
                for g in groups:
                    gset = set(g["files"])
                    bids, bblocks = [], []
                    for pos in range(1, len(win) + 1):
                        if keys[pos - 1][0] in gset:
                            bids.append(pos)
                            bblocks.append(flat_blocks[pos - 1])
                    ids_by_group[g["group"]] = bids
                    blocks_by_group[g["group"]] = bblocks
                    g["n_func"] = len(bids)
                flat = [i for g in groups for i in ids_by_group[g["group"]]]
                assert sorted(flat) == list(range(1, len(win) + 1)), iid

                prompts_b = {g["group"]: build_b(text, g, blocks_by_group[g["group"]])
                             for g in groups}
                est_a = m.estimate(prompt_a)
                est_b = [m.estimate(prompts_b[g["group"]]) for g in groups]

                rank_in_group = {}
                for g in groups:
                    for r, pos in enumerate(ids_by_group[g["group"]], 1):
                        rank_in_group[pos] = (g["group"], r, g["quota"])
                tgt_rows = []
                for t in targets:
                    if t not in keys:
                        continue
                    pos = keys.index(t) + 1
                    gg, rr, qq = rank_in_group[pos]
                    tgt_rows.append({"key": list(t), "win_rank": pos, "group": gg,
                                     "rank_in_group": rr, "quota": qq,
                                     "beyond_quota": rr > qq})

                row = {
                    "iid": iid, "role": "formal",
                    "n_func": len(win), "n_files": len(file_of),
                    "per_func_tok": budget, "n_targets_window": len(tgt_rows),
                    "groups": [{"group": g["group"], "quota": g["quota"],
                                "n_files": g["n_files"], "n_func": g["n_func"],
                                "file_tok": g["file_tok"]} for g in groups],
                    "est_a": est_a, "est_b": est_b, "est_b_total": sum(est_b),
                    "over_cap": max([est_a] + est_b) > INPUT_CAP,
                    "targets": tgt_rows,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()

                built.append({
                    "iid": iid, "role": "formal",
                    "n_func": len(win), "n_files": len(file_of),
                    "per_func_tok": budget,
                    "targets": [list(t) for t in targets],
                    "keys": [list(k) for k in keys],
                    "targets_window": tgt_rows,
                    "groups": [{"group": g["group"], "quota": g["quota"],
                                "files": g["files"], "n_func": g["n_func"]}
                               for g in groups],
                    "ids_by_group": {str(g["group"]): ids_by_group[g["group"]]
                                     for g in groups},
                    "prompts": {"A": prompt_a,
                                "B": {str(g["group"]): prompts_b[g["group"]]
                                      for g in groups}},
                    "est": {"A": est_a,
                            "B": {str(g["group"]): est_b[g["group"] - 1]
                                  for g in groups}},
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
            if n == 1 or n % 8 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    # 续跑时把上一轮已落盘的题补回
    built_ids = {t["iid"] for t in built}
    if (outdir / "tasks.jsonl").exists():
        for line in (outdir / "tasks.jsonl").open(encoding="utf-8"):
            if not line.strip():
                continue
            t = json.loads(line)
            if t["iid"] not in built_ids:
                built.append(t)
    order = {iid: i for i, iid in enumerate(chosen)}
    built.sort(key=lambda t: order.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in built) + "\n",
        encoding="utf-8")

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, built, sel, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, sel, errors, elapsed):
    ok = [r for r in rows if r["n_func"] > 0]
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks_total": len(rows), "sample": len(tasks), "seed": SEED,
        "n_group": N_GROUP, "quotas": list(QUOTAS), "n_out": N_OUT,
        "task_selection": sel, "errors": errors,
        "n_func": {"p50": p50(r["n_func"] for r in ok),
                   "min": min(r["n_func"] for r in ok),
                   "max": max(r["n_func"] for r in ok)},
        "n_files": {"p50": p50(r["n_files"] for r in ok)},
        "group_func": {f"g{g}": {"p50": p50(r["groups"][g - 1]["n_func"] for r in ok),
                                 "max": max(r["groups"][g - 1]["n_func"] for r in ok)}
                       for g in (1, 2, 3)},
        "est": {"A": {"p50": p50(r["est_a"] for r in ok),
                      "max": max(r["est_a"] for r in ok)},
                "B_single": {"p50": p50(max(r["est_b"]) for r in ok),
                             "max": max(max(r["est_b"]) for r in ok)},
                "B_total": {"p50": p50(r["est_b_total"] for r in ok),
                            "max": max(r["est_b_total"] for r in ok)}},
        "over_cap": sum(1 for r in ok if r["over_cap"]),
        "planned_requests": 4 * len(tasks),
        "targets_window_total": sum(r["n_targets_window"] for r in ok),
        "targets_beyond_quota_total": sum(1 for r in ok for t in r["targets"]
                                          if t["beyond_quota"]),
        "tasks_with_target_beyond_quota": sum(1 for r in ok
                                              if any(t["beyond_quota"] for t in r["targets"])),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def stage_summarise(args):
    outdir = Path(args.outdir)
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8")
            if l.strip()]
    tasks = [json.loads(l) for l in (outdir / "tasks.jsonl").open(encoding="utf-8")
             if l.strip()]
    _chosen, sel = pick_tasks()
    prev = {}
    if (outdir / "summary.json").exists():
        prev = json.loads((outdir / "summary.json").read_text(encoding="utf-8"))
    summarise(outdir, rows, tasks, sel, prev.get("errors", 0),
              args.elapsed or prev.get("elapsed_s", 0.0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck", "summarise"))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--elapsed", type=float, default=0.0)
    args = ap.parse_args()
    if args.stage == "precheck":
        stage_precheck(args)
    else:
        stage_summarise(args)


if __name__ == "__main__":
    main()
