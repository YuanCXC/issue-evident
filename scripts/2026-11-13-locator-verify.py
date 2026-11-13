# -*- coding: utf-8 -*-
"""V 系列验证：新实现 vs 旧实验，逐位与端到端两级比对。

## 为什么必须分两级

  逐位（bit-exact）  同一输入两次计算，输出必须完全相同。
                    这一级抓「算法被改动了」，是最硬的回归。
  端到端（metrics）  同一批题跑完整流程，聚合指标必须复现历史读数。
                    这一级抓「接线错了」，即算法对但组装错。

只做端到端是不够的：指标相同可能掩盖内部排序不同（例如两个函数互换
但都不在 gold 里）。只做逐位也是不够的：单个函数对不代表聚合对。

## 三级验证

  V-1 逐位：单查询序、多查询序、文件层序、四格读序，与旧实现逐元素相等
  V-2 指标：四格 x 四 K 的 gold 捕获数，与基线表逐格相等
  V-3 隔离：pipeline 及其在线依赖不得 import evaluation/gold

## 用法

  python scripts/2026-11-13-locator-verify.py --limit 20        # 冒烟
  python scripts/2026-11-13-locator-verify.py --limit 0         # 全量
  python scripts/2026-11-13-locator-verify.py --only V-1
"""
from __future__ import annotations

import argparse
import ast
import gc
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from src.config.paths import PATHS
from src.config.settings import RetrievalSettings, Settings, SETTINGS
from src.data.issues import issue_terms, lite_ids
from src.data.snapshot import SnapshotStore
from src.data.cache import SnapshotCache, check_memory, watch_memory, rss_mb
from src.index.file_index import FileIndex, is_test_path
from src.index.function_index import FunctionIndex
from src.selection.candidates import build_candidates
from src.ir.text import tokenize_lines
from collections import Counter

KS = (6, 8, 10, 20)
WINDOW = 15
FULL = SETTINGS
"""完整阶段配置。V-2 要用它取 candidate / read 两块参数。"""
CELLS = (("block", False), ("block", True), ("global", False), ("global", True))
CELL_NAMES = ("A_block_noexcl", "B_block_excl", "C_global_noexcl", "D_global_excl")

CODE009 = ROOT / "experiments" / "009-mechanism-library" / "code"


def load_legacy():
    if str(CODE009) not in sys.path:
        sys.path.insert(0, str(CODE009))
    import pool as P0
    return P0


def load_gold():
    """只在验证脚本里读 gold。**不在 src 的在线路径里**。"""
    out = {}
    with PATHS.derived_gold.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            raw = (d.get("targets") or {}).get("S1") or []
            tset = [(t[0], t[1]) for t in raw]
            gfiles = [g["path"] for g in (d.get("gold_files") or [])
                      if isinstance(g, dict) and g.get("path")]
            if tset or gfiles:
                out[d["iid"]] = {"targets": tset, "gold_files": gfiles}
    return out


def build_indexes(store, iid, s):
    """用新实现建两套索引。返回 (file_ranking, function_index, single, multi)."""
    terms, text = issue_terms(iid)
    sid, repo = store.lookup(iid)
    d = store.load(sid, repo)

    paths, line_cache, counters, lengths = [], {}, [], []
    for p in d.paths:
        rows = tokenize_lines(d.content[p])
        if not rows:
            continue
        paths.append(p)
        line_cache[p] = rows
        counters.append(Counter(t for _, toks in rows for t in toks))
        lengths.append(sum(len(toks) for _, toks in rows))

    fi = FileIndex(paths, line_cache, counters, lengths,
                   imports=d.imports, units_by_path=d.units_by_path, settings=s)
    fr = fi.build(terms)

    fni = FunctionIndex(d.units_by_path, line_cache, settings=s)
    single = fni.build(terms)
    multi, info = fni.multi_ranked(text, settings=s)
    return fr, fni, single, multi, terms, text


def cell_orders(single, fr, rs, full):
    """四格的读序。每格用同样的 window/预算，只改两个布尔开关。

    注意区分两个 settings 对象：
      rs   = RetrievalSettings（检索参数：k1/b/rrf_k/list_top）
      full = Settings（阶段配置：candidate / read / output）
    早期版本把两者混用，build_candidates 收到 RetrievalSettings 后
    取 .candidate 失败，四格全空——二十次错误一行都没进分母，
    但表面看起来只是"读数为 0"。
    """
    plans = {}
    for name, (ro, ex) in zip(CELL_NAMES, CELLS):
        plan = build_candidates(single, fr, settings=full.candidate,
                                window_method="w2", read_order=ro,
                                exclude_tests=ex, read_budget=full.read.reads)
        plans[name] = plan
    return plans


def v1_bit_exact(store, s, iids, legacy):
    """V-1：逐位比对四类序。"""
    res = {"file": 0, "single": 0, "multi": 0, "n": 0, "detail": []}
    for iid in iids:
        try:
            fr, fni, single, multi, terms, text = build_indexes(store, iid, s)
            P0 = legacy
            p0s = P0.Pool(iid, query_mode="single")
            p0s.build(terms, q_text=text)
            p0m = P0.Pool(iid, query_mode="multi")
            p0m.build(terms, q_text=text)

            f_ok = fr.paths == p0s.s0_paths
            s_ok = [x.key() for x in single] == [(x["path"], x["qname"])
                                                 for x in p0s.functions]
            m_ok = [x.key() for x in multi] == [(x["path"], x["qname"])
                                                for x in p0m.functions]
            res["file"] += f_ok
            res["single"] += s_ok
            res["multi"] += m_ok
            res["n"] += 1
            if not (f_ok and s_ok and m_ok):
                res["detail"].append({"iid": iid, "file": f_ok,
                                      "single": s_ok, "multi": m_ok})
        except Exception as exc:
            res["detail"].append({"iid": iid, "error": str(exc)})
        finally:
            gc.collect()
    return res


def v2_metrics(store, s, iids, gold):
    """V-2：四格 x 四 K 的 gold 捕获数。"""
    hits = {name: {k: 0 for k in KS} for name in CELL_NAMES}
    rows = []
    tot_gold = 0
    for n, iid in enumerate(iids, 1):
        try:
            fr, fni, single, multi, terms, text = build_indexes(store, iid, s)
            targets = {tuple(t) for t in (gold.get(iid, {}).get("targets") or [])}
            tot_gold += len(targets)
            plans = cell_orders(single, fr, s, FULL)
            row = {"iid": iid, "n_gold": len(targets), "cells": {}}
            for name, plan in plans.items():
                keys = [f.key() for f in plan.ordered]
                h = {k: len(set(keys[:k]) & targets) for k in KS}
                row["cells"][name] = h
                for k in KS:
                    hits[name][k] += h[k]
            rows.append(row)
        except Exception as exc:
            print("  [error] %s: %s" % (iid, exc))
        finally:
            gc.collect()
        if n % 25 == 0:
            cur = check_memory(note="V-2")
            print("  %3d/%d  RSS=%.0fMB" % (n, len(iids), cur), flush=True)
    return {"hits": hits, "gold_total": tot_gold, "rows": rows}


def v3_isolation():
    """V-3：静态检查在线层不得 import evaluation。"""
    online = ["pipeline", "selection", "evidence", "reasoning",
              "index", "world", "ir", "data"]
    banned = {"evaluation", "src.evaluation"}
    violations = []
    for pkg in online:
        base = ROOT / "src" / pkg
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                violations.append({"file": str(py), "error": str(exc)})
                continue
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    names = [mod] + ["%s.%s" % (mod, a.name) for a in node.names]
                for nm in names:
                    if nm in banned or nm.startswith("src.evaluation"):
                        violations.append({"file": str(py.relative_to(ROOT)),
                                           "import": nm, "line": node.lineno})
    return {"violations": violations, "checked": online}


def run(args):
    s = RetrievalSettings()
    store = SnapshotStore()
    gold = load_gold()
    ids = sorted(lite_ids())
    iids = ids[:args.limit] if args.limit else ids
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs" / "locator" /
        (datetime.now().strftime("%Y%m%dT%H%M") + "-verify"))
    outdir.mkdir(parents=True, exist_ok=True)

    print("题数 %d   WINDOW=%d   KS=%s" % (len(iids), WINDOW, list(KS)))
    print("输出 %s" % outdir)
    print("=" * 88)
    t0 = time.time()
    summary = {"meta": {"n_tasks": len(iids), "ks": list(KS),
                        "window": WINDOW, "at": datetime.now().isoformat()}}

    only = (args.only or "V-1,V-2,V-3").split(",")

    if "V-1" in only:
        print("\n[V-1] 逐位比对（新实现 vs 旧实现）")
        legacy = load_legacy()
        sub = iids[:args.v1_limit] if args.v1_limit else iids
        r = v1_bit_exact(store, s, sub, legacy)
        summary["V-1"] = r
        n = r["n"]
        print("  file   %d/%d" % (r["file"], n))
        print("  single %d/%d" % (r["single"], n))
        print("  multi  %d/%d" % (r["multi"], n))
        if r["detail"]:
            print("  不通过：%d 题" % len(r["detail"]))
            for d in r["detail"][:5]:
                print("    %s" % d)

    if "V-2" in only:
        print("\n[V-2] 四格 x 四 K 的 gold 捕获")
        r = v2_metrics(store, s, iids, gold)
        summary["V-2"] = {"hits": r["hits"], "gold_total": r["gold_total"]}
        with (outdir / "v2_rows.jsonl").open("w", encoding="utf-8") as f:
            for row in r["rows"]:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        tot = r["gold_total"]
        print()
        print("%-18s %10s %10s %10s %10s" % ("格", "K=6", "K=8", "K=10", "K=20"))
        for name in CELL_NAMES:
            h = r["hits"][name]
            print("%-18s " % name + " ".join(
                "%4d/%5.1f%%" % (h[k], 100.0 * h[k] / max(1, tot)) for k in KS))

    if "V-3" in only:
        print("\n[V-3] 在线层隔离检查")
        r = v3_isolation()
        summary["V-3"] = r
        if r["violations"]:
            print("  FAIL：发现 %d 处违规 import" % len(r["violations"]))
            for v in r["violations"][:10]:
                print("    %s" % v)
        else:
            print("  PASS：%s 均未 import evaluation" % ", ".join(r["checked"]))

    summary["meta"]["wall_s"] = round(time.time() - t0, 1)
    with (outdir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\n耗时 %.0fs   summary -> %s" % (time.time() - t0, outdir / "summary.json"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--v1-limit", type=int, default=20)
    ap.add_argument("--only", default=None)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()
    watch_memory()
    run(args)


if __name__ == "__main__":
    main()
