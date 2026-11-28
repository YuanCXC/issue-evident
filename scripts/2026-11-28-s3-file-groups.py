"""132 按文件分组的组内定位：零调用预检。

用户 2026-11-28 拟定协议（原文见 experiments/132-file-groups/README.md）：

  沿用每题 15 个文件与 127 的原始源码片段。以**完整文件**为单位，按源码 token 确定性地
  分成 3 组、尽量均衡；每个函数只属于一组；组按组内最靠前的 S1 文件名次排序，固定分配
  **4 / 3 / 3** 个输出名额。

    A  全窗联合：一次看到 3 组，提示中明确各组名额，一次调用分别交付 4 / 3 / 3
    B  分组独立：每次只看其中 1 组与同一份 issue，三次调用，按组拼成最多 10 个函数

两臂共用同一函数 ID、源码片段、组内顺序与名额。分组与配额在查看 gold 前固定。

本脚本只做选题、分组、四份提示组装与预算核对，**不调用任何模型**。
正式运行由 `2026-11-28-s3-file-groups-run.py` 执行。

用法：
  python scripts/2026-11-28-s3-file-groups.py --stage precheck --limit 3
  python scripts/2026-11-28-s3-file-groups.py --stage precheck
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


S127 = _load("s132_127", "scripts/2026-11-26-s3-conditional-outcome.py")
m = S127.m
E = S127.E

EXPERIMENT = "132-file-groups"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
RUN127 = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts/20261126-arms/rows.jsonl"
PRE127 = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts/20261126-precheck/precheck.jsonl"
PRE131 = ROOT / "runs/s3-function-locator/131-evidence-vs-window/20261127T2240-precheck/summary.json"

# ---- 冻结参数
N_TASK = 24
N_GROUP = 3
QUOTAS = (4, 3, 3)
N_OUT = 10
SEED = 20261128
INPUT_CAP = S127.INPUT_CAP
SIG_CHARS = S127.SIG_CHARS
RSS_LIMIT = S127.RSS_LIMIT

TEXT_A = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the functions available in the selected files. The functions are split into "
    "{n} groups; each group lists the files it covers, and every function belongs to exactly "
    "one group. Every function carries an id, its repository path, its line span, its "
    "qualified name, its signature, and an excerpt of its source. The listing order carries no "
    "meaning. Each group carries a quota: choose exactly that many functions from that group, "
    "and choose no function twice. Read the issue and the functions, then choose the functions "
    "most likely to require edits for this issue, respecting every group's quota. Choose only "
    "by id. Return one JSON object {{\"functions\":[{{\"id\":1}}]}}.\n"
)

TEXT_B = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the functions available in the selected files. Those functions are split into "
    "{n} groups in a larger listing; this request shows exactly ONE of those groups and the "
    "files it covers. Every function carries an id, its repository path, its line span, its "
    "qualified name, its signature, and an excerpt of its source. The listing order carries no "
    "meaning. The group carries a quota: choose exactly that many functions from this group. "
    "Read the issue and the functions, then choose the functions most likely to require edits "
    "for this issue, respecting the quota. Choose only by id. Return one JSON object "
    "{{\"functions\":[{{\"id\":1}}]}}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def tok(text):
    return m.estimate(text) - 128


# ------------------------------------------------------------------ 选题
def pick_tasks(pre127, rows127):
    """原题池（127 记 ≥1 个目标在窗内的 263 题）减去 131 的 24 道诊断题后固定抽 24 题。"""
    forbid = set()
    if PRE131.exists():
        s = json.loads(PRE131.read_text(encoding="utf-8"))
        forbid = set(s["chosen"]["miss"]) | set(s["chosen"]["hit"])
    pool = [iid for iid in sorted(pre127) if pre127[iid]["gold_in_window"] > 0]
    elig = [iid for iid in pool if iid not in forbid]
    rng = random.Random(SEED)
    chosen = sorted(rng.sample(sorted(elig), N_TASK))
    hit = [i for i in chosen if rows127[i]["arms"]["A"]["hits"]["10"] > 0]
    return chosen, {"pool_gold_in_window": len(pool), "forbidden_131": len(forbid),
                    "pool_after_forbid": len(elig),
                    "pool_targets": sum(pre127[i]["gold_in_window"] for i in elig),
                    "sample_targets": sum(pre127[i]["gold_in_window"] for i in chosen),
                    "sample_127_hit": len(hit),
                    "sample_127_miss": len(chosen) - len(hit)}


# ------------------------------------------------------------------ 分组
def group_files(file_tok, s1_pos):
    """按源码 token 把完整文件确定性地分成 3 组（LPT 贪心，冻结）。

    ① 文件按其窗口内源码 token 求和；
    ② 文件按 (−token, S1 名次, path) 排序，逐个投给当前 token 和最小的组，
       同 token 和时投给函数数更少的组，再同则投给编号更小的组；
    ③ 组按组内最靠前的 S1 文件名次排序，依序分配 4 / 3 / 3 个名额。
    """
    order = sorted(file_tok, key=lambda p: (-file_tok[p], s1_pos[p], p))
    groups = [[] for _ in range(N_GROUP)]
    tot = [0] * N_GROUP
    cnt = [0] * N_GROUP
    for p in order:
        g = min(range(N_GROUP), key=lambda k: (tot[k], cnt[k], k))
        groups[g].append(p)
        tot[g] += file_tok[p]
        cnt[g] += 1
    infos = [{"files": sorted(groups[k], key=lambda p: (s1_pos[p], p)),
              "file_tok": tot[k], "n_files": cnt[k],
              "first_pos": min(s1_pos[p] for p in groups[k])}
             for k in range(N_GROUP)]
    infos.sort(key=lambda d: (d["first_pos"], d["files"][0]))
    for i, (d, q) in enumerate(zip(infos, QUOTAS), 1):
        d["group"] = i
        d["quota"] = q
    return infos


# ------------------------------------------------------------------ 提示
def build_a(text, groups, blocks_by_group):
    payload = {"issue": text, "group_count": N_GROUP,
               "groups": [{"group": g["group"], "quota": g["quota"], "files": g["files"],
                           "functions": blocks_by_group[g["group"]]} for g in groups]}
    return TEXT_A.format(n=N_GROUP) + json.dumps(payload, ensure_ascii=False)


def build_b(text, g, blocks):
    payload = {"issue": text, "group_count": N_GROUP, "group": g["group"],
               "quota": g["quota"], "files": g["files"], "functions": blocks}
    return TEXT_B.format(n=N_GROUP) + json.dumps(payload, ensure_ascii=False)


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
    chosen, sel = pick_tasks(pre127, rows127)
    chosen_set = set(chosen)

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    if args.scope == "sample":
        iids = [i for i in chosen if i not in done]
    else:
        iids = [i for i in sorted(prior) if i not in done]
    if args.limit:
        iids = iids[: args.limit]

    print(f"stage=precheck tasks={len(iids)} groups={N_GROUP} quotas={list(QUOTAS)} "
          f"model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    tasks = []                     # 24 题：含四份提示原文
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
                budget = rows127[iid]["per_func_tok"]

                # 127 原始源码片段：同一函数、同一 per_func_tok、同一取行规则
                heads, src, allowance = [], [], {}
                file_tok = {}
                for pos, i in enumerate(win, 1):
                    k = keys[pos - 1]
                    mm = meta[i]
                    body, used, _cut = S127._raw_lines(meta, i, w, budget)
                    first = (w.read_lines(k[0], mm["start"], mm["start"]) or "").strip()
                    heads.append(f"[{pos}] {k[0]}:{mm['start']}-{mm['end']} {k[1]} :: "
                                 f"{clip(first, SIG_CHARS)}")
                    src.append(body)
                    allowance[k] = used
                    file_tok[k[0]] = file_tok.get(k[0], 0) + used

                groups = group_files(file_tok, s1_pos)
                file_of = {k[0] for k in keys}
                gid_of_file = {p: g["group"] for g in groups for p in g["files"]}
                # 校验：窗口内每个文件都且只属于一组
                missing = sorted(file_of - set(gid_of_file))
                assert not missing, (iid, missing)

                blocks_by_group, ids_by_group = {}, {}
                for g in groups:
                    gset = set(g["files"])
                    bids, bblocks = [], []
                    for pos, i in enumerate(win, 1):
                        if keys[pos - 1][0] in gset:
                            bids.append(pos)
                            bblocks.append("\n".join([heads[pos - 1]] + src[pos - 1]))
                    ids_by_group[g["group"]] = bids
                    blocks_by_group[g["group"]] = bblocks
                    g["n_func"] = len(bids)
                    g["func_tok"] = sum(tok("\n".join(b)) for b in bblocks)

                # 校验：三组合起来恰好覆盖窗口内全部函数（无遗漏、无重复）
                flat = [i for g in groups for i in ids_by_group[g["group"]]]
                assert sorted(flat) == list(range(1, len(win) + 1)), iid

                prompt_a = build_a(text, groups, blocks_by_group)
                prompts_b = {g["group"]: build_b(text, g, blocks_by_group[g["group"]])
                             for g in groups}
                est_a = m.estimate(prompt_a)
                est_b = [m.estimate(prompts_b[g["group"]]) for g in groups]

                # 配额覆盖：目标所属组、组内名次、该组名额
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
                    tgt_rows.append({"key": list(t), "win_rank": pos,
                                     "group": gg, "rank_in_group": rr, "quota": qq,
                                     # 组内 BM25 名次超过该组名额。模型在组内可自由选，
                                     # 故这不是硬约束，只作「目标在组内有多深」的计数字段。
                                     "beyond_quota": rr > qq})
                tgt_per_group = {g["group"]: sum(1 for x in tgt_rows if x["group"] == g["group"])
                                 for g in groups}
                quota_lt_targets = sum(1 for g in groups
                                       if tgt_per_group[g["group"]] > g["quota"])
                hard_ceiling = min(N_OUT, sum(min(g["quota"], tgt_per_group[g["group"]])
                                              for g in groups))

                row = {
                    "iid": iid, "n_func": len(win), "n_files": len(file_of),
                    "per_func_tok": budget,
                    "n_targets_window": len(tgt_rows),
                    "groups": [{"group": g["group"], "quota": g["quota"],
                                "n_files": g["n_files"], "n_func": g["n_func"],
                                "file_tok": g["file_tok"],
                                "derived_func_tok": g["func_tok"],
                                "first_pos": g["first_pos"],
                                "n_targets": tgt_per_group[g["group"]],
                                "targets_beyond_quota":
                                    sum(1 for x in tgt_rows if x["group"] == g["group"]
                                        and x["beyond_quota"])}
                               for g in groups],
                    "max_group_func": max(g["n_func"] for g in groups),
                    "max_group_func_share": round(max(g["n_func"] for g in groups)
                                                  / max(1, len(win)), 4),
                    "tok_imbalance": round(max(g["file_tok"] for g in groups)
                                           / max(1.0, min(g["file_tok"] for g in groups)), 3),
                    "est_a": est_a, "est_b": est_b, "est_b_total": sum(est_b),
                    "est_b_max": max(est_b),
                    "over_cap": max([est_a] + est_b) > INPUT_CAP,
                    "targets": tgt_rows,
                    "targets_beyond_quota": sum(1 for x in tgt_rows
                                                if x["beyond_quota"]),
                    "groups_quota_lt_targets": quota_lt_targets,
                    "ceiling_cover": min(len(tgt_rows), N_OUT),
                    "quota_ceiling": hard_ceiling,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()

                if iid in chosen_set:
                    tasks.append({
                        "iid": iid, "n_func": len(win), "per_func_tok": budget,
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
            if n == 1 or n % 20 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in tasks) + "\n", encoding="utf-8")
    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, tasks, sel, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, sel, errors, elapsed):
    ok = [r for r in rows if r["n_func"] > 0]
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731

    def over(x):
        return x.get("beyond_quota", x.get("rank_over_quota", False))

    for r in ok:
        r["_over"] = sum(1 for x in r["targets"] if over(x))
        r["quota_ceiling"] = min(N_OUT, sum(
            min(g["quota"], sum(1 for x in r["targets"] if x["group"] == g["group"]))
            for g in r["groups"]))
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks_total": len(rows), "sample": len(tasks), "seed": SEED,
        "n_group": N_GROUP, "quotas": list(QUOTAS), "errors": errors,
        "sample_pool": sel,
        "n_func": {"p50": p50(r["n_func"] for r in ok), "min": min(r["n_func"] for r in ok),
                   "max": max(r["n_func"] for r in ok)},
        "max_group_func": {"p50": p50(r["max_group_func"] for r in ok),
                           "max": max(r["max_group_func"] for r in ok),
                           "min": min(r["max_group_func"] for r in ok)},
        "max_group_func_share": {"p50": p50(r["max_group_func_share"] for r in ok),
                                 "max": max(r["max_group_func_share"] for r in ok)},
        "group_func_share_of_quota": {
            "max_group_func_le_quota_tasks": sum(
                1 for r in ok if r["max_group_func"] <= max(QUOTAS))},
        "tok_imbalance": {"p50": p50(r["tok_imbalance"] for r in ok),
                          "max": max(r["tok_imbalance"] for r in ok)},
        "est": {"A": {"p50": p50(r["est_a"] for r in ok), "max": max(r["est_a"] for r in ok)},
                "B_single": {"p50": p50(r["est_b_max"] for r in ok),
                             "max": max(r["est_b_max"] for r in ok)},
                "B_total": {"p50": p50(r["est_b_total"] for r in ok),
                            "max": max(r["est_b_total"] for r in ok)}},
        "over_cap": sum(1 for r in ok if r["over_cap"]),
        "targets_window_total": sum(r["n_targets_window"] for r in ok),
        "targets_beyond_quota_total": sum(r["_over"] for r in ok),
        "tasks_with_target_beyond_quota": sum(1 for r in ok if r["_over"]),
        "tasks_quota_lt_targets": sum(1 for r in ok if r["groups_quota_lt_targets"]),
        "ceiling_cover_total": sum(r["ceiling_cover"] for r in ok),
        "quota_ceiling_total": sum(r["quota_ceiling"] for r in ok),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def stage_summarise(args):
    """只从已落盘的 `rows.jsonl` 重算 `summary.json`（不重新建快照、不调用模型）。"""
    outdir = Path(args.outdir)
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8")
            if l.strip()]
    tasks = [json.loads(l) for l in (outdir / "tasks.jsonl").open(encoding="utf-8")
             if l.strip()]
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    rows127 = {json.loads(l)["iid"]: json.loads(l)
               for l in RUN127.open(encoding="utf-8") if l.strip()}
    _chosen, sel = pick_tasks(pre127, rows127)
    prev = {}
    if (outdir / "summary.json").exists():
        prev = json.loads((outdir / "summary.json").read_text(encoding="utf-8"))
    elapsed = args.elapsed if args.elapsed else prev.get("elapsed_s", 0.0) or 0.0
    summarise(outdir, rows, tasks, sel, prev.get("errors", 0), elapsed)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck", "summarise"))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--scope", default="all", choices=("all", "sample"))
    ap.add_argument("--elapsed", type=float, default=0.0)
    args = ap.parse_args()
    if args.stage == "precheck":
        stage_precheck(args)
    else:
        stage_summarise(args)


if __name__ == "__main__":
    main()
