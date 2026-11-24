"""117 调用支持的背景校准（零模型调用）。

用户 2026-11-24 给定的执行定义：测量一个函数收到的 issue 相关调用支持，扣除同类调用者
通常会给出的支持后，能否改善函数定位。

三臂
  A  文本基线：复现 116 的 order_global（`tokenize_text(qname) × 2 + body`），@10 应为 153/372
  B  原始调用支持：A 的文本序与原始调用支持序做等权 RRF，k = 60
  C  校准调用支持：同一套 RRF，但把原始支持换成（实际支持 − 背景期望）的正差值

支持分规则（冻结）
  调用者        取自 S1 前 10 个文件
  被调函数      限于 15 文件窗口内、非测试、能映射到唯一函数定义的有向调用边
  计次          同一调用者到同一被调函数计一次
  权重          调用者现有的非负 BM25 分数（即 A 臂排序所用的 score）
  背景分组      相同源码目录 × 相同调用出度档（1 / 2–3 / 4–7 / 8+）
  背景期望      组内调用者权重的均值
  B 得分        累加调用者实际权重
  C 得分        累加（实际权重 − 组均值），最后把负分截为 0
  单成员分组    两臂的调用证据中都排除
  零支持函数    只保留文本榜贡献

主比较 C 对 B；同步报告 C 对 A 与 B 对 A。

用法：
  python scripts/2026-11-24-s3-call-support.py --limit 5 --outdir scratch/pilot-117
  python scripts/2026-11-24-s3-call-support.py
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import random
import sqlite3
import statistics
import sys
import time
import warnings
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
import pool as P0
import p1_access as P1
from curaloc import Repository

import importlib.util  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval117", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/117-call-support-calibration/20261124-call-support"
KS = (6, 8, 10, 20)
SEEDS = 10
RRF_K = 60

control_spec = importlib.util.spec_from_file_location(
    "ctl117", ROOT / "scripts/2026-11-24-s3-bm25-field-arms.py")
C = importlib.util.module_from_spec(control_spec)
control_spec.loader.exec_module(C)


def order_window(allf, files):
    """A 臂读序：order_global，按 (s0_rank, path, qname) 排，剔测试路径。

    与 112 的 `order_global`、116 的 control 臂同一实现：`allf` 已是按
    `tokenize_text(qname) × 2 + body` 的 BM25 序，`s0_rank` 就是它的名次。
    """
    fset = set(files)
    out = [f for f in allf
           if f["path"] in fset and not P0._is_test_path(f["path"])]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


# ------------------------------------------------------------------ 静态调用边
def symbol_sid_map(repo):
    """(path, start_line) -> sid，只建一次。"""
    return {(s.path, s.start): sid for sid, s in repo.symbols.items()}


def degree_bucket(deg):
    if deg <= 1:
        return "1"
    if deg <= 3:
        return "2-3"
    if deg <= 7:
        return "4-7"
    return "8+"


def call_evidence(repo, sids, window_set, seeds_set, weight_of):
    """按冻结规则产出 B / C 的调用支持分。

    sids: {(path, qname) -> sid}，只含窗口内非测试函数
    返回 (b_support, c_support, stats)
    """
    # 调用者：函数路径在 S1 前 10 个文件内的窗口函数
    callers = {}
    for (path, qname), sid in sids.items():
        if path in seeds_set:
            callers[sid] = (path, qname)

    # 原始边：调用者 -> 被调函数，被调须在窗口内
    edges = defaultdict(set)          # caller_sid -> {callee_sid}
    for caller_sid in callers:
        for callee_sid in repo.calls[caller_sid]:
            sym = repo.symbols[callee_sid]
            if sym.path not in window_set:
                continue
            if P0._is_test_path(sym.path):
                continue
            if (sym.path, sym.name) not in sids:
                continue
            edges[caller_sid].add(callee_sid)

    # 权重与分组
    groups = defaultdict(list)        # (dir, bucket) -> [caller_weight]
    caller_weight = {}
    for caller_sid, (path, qname) in callers.items():
        w = weight_of.get((path, qname))
        if w is None or w < 0:
            continue
        caller_weight[caller_sid] = w
        deg = len(repo.calls[caller_sid])
        groups[(os.path.dirname(path), degree_bucket(deg))].append(w)

    singleton_dirs = {k for k, v in groups.items() if len(v) < 2}
    group_mean = {k: sum(v) / len(v) for k, v in groups.items() if len(v) >= 2}
    excluded_callers = {cid for cid, (path, qname) in callers.items()
                        if (os.path.dirname(path),
                            degree_bucket(len(repo.calls[cid]))) in singleton_dirs}

    b_support = defaultdict(float)
    c_support = defaultdict(float)
    used_edges = 0
    for caller_sid, callees in edges.items():
        if caller_sid in excluded_callers or caller_sid not in caller_weight:
            continue
        w = caller_weight[caller_sid]
        path = repo.symbols[caller_sid].path
        key = (os.path.dirname(path), degree_bucket(len(repo.calls[caller_sid])))
        mean = group_mean[key]
        for callee_sid in callees:
            b_support[callee_sid] += w
            c_support[callee_sid] += w - mean
            used_edges += 1

    c_support = {k: max(0.0, v) for k, v in c_support.items()}
    stats = {
        "callers_total": len(callers),
        "callers_used": len([c for c in callers if c not in excluded_callers]),
        "excluded_singleton_callers": len(excluded_callers),
        "groups_total": len(groups),
        "groups_singleton": len(singleton_dirs),
        "edges_used": used_edges,
        "callees_with_b": len(b_support),
        "callees_with_c_positive": sum(1 for v in c_support.values() if v > 0),
    }
    return b_support, c_support, stats


def rrf_two(text_order_keys, support_order_keys, k=RRF_K):
    """等权 RRF。support 榜只含支持 > 0 的函数。"""
    agg = defaultdict(float)
    for pos, key in enumerate(text_order_keys):
        agg[key] += 1.0 / (k + pos + 1)
    for pos, key in enumerate(support_order_keys):
        agg[key] += 1.0 / (k + pos + 1)
    return sorted(agg, key=lambda key: (-agg[key], key[0], key[1]))


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--boot", type=int, default=2000)
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    outdir = Path(args.outdir) if args.outdir else OUT_DEFAULT
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(prior)
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} ks={list(KS)} rrf_k={RRF_K}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                seeds = list(r0["s1_10"])
                files = seeds + list(r0["extra"])
                window_set = set(files)
                seeds_set = set(seeds)
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}

                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snapshot = w.snapshot_id

                # ---- A 臂：现有文本序（order_global），并留 score 作调用者权重
                a_order = order_window(allf, files)
                a_keys = [(f["path"], f["qname"]) for f in a_order]
                weight_of = {(f["path"], f["qname"]): f["score"] for f in a_order}

                repo = Repository(conn, snapshot, *C.identity(conn, snapshot))
                sid_of = {}
                for (path, qname) in weight_of:
                    cands = repo.lookup.get((path, qname), [])
                    if len(cands) == 1:
                        sid_of[(path, qname)] = cands[0]

                b_sup, c_sup, cstats = call_evidence(
                    repo, sid_of, window_set, seeds_set, weight_of)

                sid_key = {sid: key for key, sid in sid_of.items()}
                b_list = sorted(((sid_key[sid], v) for sid, v in b_sup.items()
                                 if sid in sid_key and v > 0),
                                key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
                c_list = sorted(((sid_key[sid], v) for sid, v in c_sup.items()
                                 if sid in sid_key and v > 0),
                                key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
                b_keys = [k for k, _ in b_list]
                c_keys = [k for k, _ in c_list]

                b_order = rrf_two(a_keys, b_keys)
                c_order = rrf_two(a_keys, c_keys)

                row = {
                    "iid": iid,
                    "n_gold": len(targets),
                    "n_files": len(files),
                    "n_window_funcs": len(a_keys),
                    "stats": cstats,
                    "a_hits": {str(k): len(set(a_keys[:k]) & targets) for k in KS},
                    "b_hits": {str(k): len(set(b_order[:k]) & targets) for k in KS},
                    "c_hits": {str(k): len(set(c_order[:k]) & targets) for k in KS},
                    "a_top10": [list(k) for k in a_keys[:10]],
                    "b_top10": [list(k) for k in b_order[:10]],
                    "c_top10": [list(k) for k in c_order[:10]],
                }
                # 诊断用：窗内目标函数逐个记录
                in_window_targets = [t for t in targets if t[0] in window_set]
                row["targets_in_window"] = [list(t) for t in in_window_targets]
                row["target_detail"] = []
                b_sup_key = {k: v for k, v in b_list}
                c_sup_key = {k: v for k, v in c_list}
                b_top, c_top = set(b_order[:10]), set(c_order[:10])
                for t in in_window_targets:
                    row["target_detail"].append({
                        "key": list(t),
                        "sid_found": t in sid_of,
                        "has_edge": t in b_sup_key or t in c_sup_key,
                        "b_support": round(b_sup_key.get(t, 0.0), 6),
                        "c_support": round(c_sup_key.get(t, 0.0), 6),
                        "in_a_top10": t in set(a_keys[:10]),
                        "in_b_top10": t in b_top,
                        "in_c_top10": t in c_top,
                    })
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if repo is not None:
                    del repo
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 10 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    print(f"done {outdir} errors={errors}")
    analyse(outdir, args.boot)


def analyse(outdir, n_boot=2000):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    denom = sum(r["n_gold"] for r in rows)
    arms = ("a", "b", "c")
    summary = {"tasks": len(rows), "gold_functions": denom, "cells": {}}
    for arm in arms:
        hits = {str(k): sum(r[f"{arm}_hits"][str(k)] for r in rows) for k in KS}
        summary["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, denom), 4) for k, v in hits.items()},
            "tasks_with_any_hit": {
                str(k): sum(1 for r in rows if r[f"{arm}_hits"][str(k)] > 0) for k in KS},
        }

    # 逐题配对 + 按题重采样 95% 区间
    rng = random.Random(20261124)
    k = "10"
    paired = {}
    for name, x, y in (("C_vs_B", "c", "b"), ("C_vs_A", "c", "a"), ("B_vs_A", "b", "a")):
        diffs = [r[f"{x}_hits"][k] - r[f"{y}_hits"][k] for r in rows]
        up = sum(1 for d in diffs if d > 0)
        down = sum(1 for d in diffs if d < 0)
        same = sum(1 for d in diffs if d == 0)
        boot = []
        for _ in range(n_boot):
            sample = [diffs[rng.randrange(len(diffs))] for _ in diffs]
            boot.append(sum(sample))
        boot.sort()
        paired[name] = {
            "up": up, "down": down, "same": same,
            "delta": sum(diffs),
            "p": round(exact_p(up, down), 6),
            "boot_ci95": [boot[int(0.025 * len(boot))], boot[int(0.975 * len(boot)) - 1]],
        }
    summary["paired_k10"] = paired

    # 诊断分组：A 前 10 全空的题 / 部分命中但有遗留的题
    full_miss = [r for r in rows if r["targets_in_window"] and r["a_hits"]["10"] == 0]
    partial = [r for r in rows if r["a_hits"]["10"] > 0
               and sum(1 for t in r["target_detail"] if not t["in_a_top10"]) > 0]

    def group_report(group, label):
        funcs = [t for r in group for t in r["target_detail"] if not t["in_a_top10"]]
        return {
            "label": label,
            "tasks": len(group),
            "targets_missing_from_a": len(funcs),
            "has_edge": sum(1 for t in funcs if t["has_edge"]),
            "c_positive": sum(1 for t in funcs if t["c_support"] > 0),
            "recovered_by_c": sum(1 for t in funcs if t["in_c_top10"]),
            "recovered_by_b": sum(1 for t in funcs if t["in_b_top10"]),
            "tasks_zero_to_positive_c": sum(
                1 for r in group if r["a_hits"]["10"] == 0 and r["c_hits"]["10"] > 0),
            "tasks_zero_to_positive_b": sum(
                1 for r in group if r["a_hits"]["10"] == 0 and r["b_hits"]["10"] > 0),
        }

    summary["diagnostic"] = {
        "full_miss": group_report(full_miss, "A 前 10 全空的题"),
        "partial": group_report(partial, "部分命中但有遗留的题"),
    }

    # 全体 299 题：原有命中被挤出的数量
    evicted = {}
    for arm in ("b", "c"):
        lost = gained = 0
        for r in rows:
            a_set = set(map(tuple, r["a_top10"]))
            x_set = set(map(tuple, r[f"{arm}_top10"]))
            tgt = {tuple(t) for t in r["targets_in_window"]}
            lost += len((a_set & tgt) - (x_set & tgt))
            gained += len((x_set & tgt) - (a_set & tgt))
        evicted[arm] = {"existing_hits_evicted": lost, "new_hits_added": gained,
                        "net": gained - lost}
    summary["eviction_all299"] = evicted

    agg = defaultdict(float)
    for r in rows:
        for key in ("callers_total", "callers_used", "excluded_singleton_callers",
                    "groups_total", "groups_singleton", "edges_used",
                    "callees_with_b", "callees_with_c_positive"):
            agg[key] += r["stats"][key]
    summary["support_stats_total"] = {k: int(v) for k, v in agg.items()}

    (outdir / "summary.json").write_bytes(
        (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
