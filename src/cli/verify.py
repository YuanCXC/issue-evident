"""验证：逐位 / 指标 / 隔离三级。

## 三级各自抓什么

  V-1 逐位  file / single / multi 三条序与旧实现逐元素相等
            抓「算法被改动了」
  V-2 指标  四格 x 四 K 的 gold 捕获数与权威基线逐格相等
            抓「接线错了」——算法对但组装错
  V-3 隔离  在线层不得 import evaluation
            抓「gold 泄漏」

只做 V-2 不够：指标相同可能掩盖内部排序不同（两个函数互换但都不在 gold 里）。
只做 V-1 也不够：单个函数对不代表聚合对。

## 权威基线（runs/009-mechanism-library/20261113T2039-locator-2x2）

  格                K=6    K=8    K=10   K=20
  A block  不剔      86     92      97     117
  B block  剔       114    120     125     151
  C global 不剔     101    109     114     142
  D global 剔       122    134     144     170
  gold 总数 372，300 题
"""
from __future__ import annotations

import argparse
import ast
import gc
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from ..config.paths import PATHS
from ..config.settings import SETTINGS, Settings
from ..data.cache import SnapshotCache, check_memory, watch_memory
from ..data.issues import lite_ids
from ..data.snapshot import SnapshotStore
from ..index.file_index import FileIndex
from ..index.function_index import FunctionIndex
from ..ir.text import tokenize_lines
from ..selection.candidates import build_candidates
from .run import _manifest, _git_rev

KS = (6, 8, 10, 20)
CELLS = (("block", False, "A_block_noexcl"),
         ("block", True, "B_block_excl"),
         ("global", False, "C_global_noexcl"),
         ("global", True, "D_global_excl"))

BASELINE = {
    "A_block_noexcl": {6: 86, 8: 92, 10: 97, 20: 117},
    "B_block_excl": {6: 114, 8: 120, 10: 125, 20: 151},
    "C_global_noexcl": {6: 101, 8: 109, 10: 114, 20: 142},
    "D_global_excl": {6: 122, 8: 134, 10: 144, 20: 170},
}
BASELINE_GOLD = 372
BASELINE_TASKS = 300

CODE009 = PATHS.root / "experiments" / "009-mechanism-library" / "code"


# ---------------------------------------------------------------- V-1
def verify_bit_exact(iids: Sequence[str], settings: Settings = None,
                     store: SnapshotStore = None) -> Dict:
    """file / single / multi 三条序与旧实现逐元素比对。"""
    from .run import run_batch  # noqa: F401  (保持 import 图与在线一致)
    s = settings or SETTINGS
    store = store or SnapshotStore()
    cache = SnapshotCache(lambda sid: store.load(sid))

    if not CODE009.exists():
        return {"skipped": "experiments/009 已归档", "n": 0}
    if str(CODE009) not in sys.path:
        sys.path.insert(0, str(CODE009))
    import pool as P0

    from ..data.issues import issue_terms
    res = {"file": 0, "single": 0, "multi": 0, "n": 0, "detail": []}
    try:
        for iid in iids:
            try:
                terms, text = issue_terms(iid)
                sid, repo = store.lookup(iid)
                data = cache.get(sid)

                paths, line_cache, counters, lengths = [], {}, [], []
                for p in data.paths:
                    rows = tokenize_lines(data.content[p])
                    if not rows:
                        continue
                    paths.append(p)
                    line_cache[p] = rows
                    counters.append(Counter(t for _, tk in rows for t in tk))
                    lengths.append(sum(len(tk) for _, tk in rows))

                fr = FileIndex(paths, line_cache, counters, lengths,
                               imports=data.imports,
                               units_by_path=data.units_by_path,
                               settings=s.retrieval).build(terms)
                fni = FunctionIndex(data.units_by_path, line_cache,
                                    settings=s.retrieval)
                single = fni.build(terms)
                multi, _info = fni.multi_ranked(text, settings=s.retrieval)

                p0s = P0.Pool(iid, query_mode="single")
                p0s.build(terms, q_text=text)
                p0m = P0.Pool(iid, query_mode="multi")
                p0m.build(terms, q_text=text)

                f_ok = fr.paths == p0s.s0_paths
                s_ok = [x.key() for x in single] == [
                    (x["path"], x["qname"]) for x in p0s.functions]
                m_ok = [x.key() for x in multi] == [
                    (x["path"], x["qname"]) for x in p0m.functions]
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
    finally:
        cache.clear()
    return res


# ---------------------------------------------------------------- V-2
def verify_metrics(iids: Sequence[str], settings: Settings = None,
                   store: SnapshotStore = None,
                   gold: Dict = None) -> Dict:
    """四格 x 四 K 的 gold 捕获数。"""
    from ..data.issues import issue_terms
    from ..evaluation.gold import load_gold
    s = settings or SETTINGS
    store = store or SnapshotStore()
    cache = SnapshotCache(lambda sid: store.load(sid))
    gold = gold or load_gold()

    hits = {name: {k: 0 for k in KS} for _ro, _ex, name in CELLS}
    rows: List[Dict] = []
    tot_gold = 0
    try:
        for iid in iids:
            try:
                terms, text = issue_terms(iid)
                sid, repo = store.lookup(iid)
                data = cache.get(sid)

                paths, line_cache, counters, lengths = [], {}, [], []
                for p in data.paths:
                    rows_f = tokenize_lines(data.content[p])
                    if not rows_f:
                        continue
                    paths.append(p)
                    line_cache[p] = rows_f
                    counters.append(Counter(t for _, tk in rows_f for t in tk))
                    lengths.append(sum(len(tk) for _, tk in rows_f))

                fr = FileIndex(paths, line_cache, counters, lengths,
                               imports=data.imports,
                               units_by_path=data.units_by_path,
                               settings=s.retrieval).build(terms)
                fni = FunctionIndex(data.units_by_path, line_cache,
                                    settings=s.retrieval)
                single = fni.build(terms)

                gt = gold.get(iid)
                targets = set(gt.targets) if gt else set()
                tot_gold += len(targets)
                rec = {"iid": iid, "n_gold": len(targets), "cells": {}}
                for ro, ex, name in CELLS:
                    plan = build_candidates(single, fr, settings=s.candidate,
                                            window_method="w2", read_order=ro,
                                            exclude_tests=ex,
                                            read_budget=s.read.reads)
                    keys = [f.key() for f in plan.ordered]
                    h = {k: len(set(keys[:k]) & targets) for k in KS}
                    rec["cells"][name] = h
                    for k in KS:
                        hits[name][k] += h[k]
                rows.append(rec)
            except Exception as exc:
                print("  [error] %s: %s" % (iid, exc))
            finally:
                gc.collect()
    finally:
        cache.clear()
    return {"hits": hits, "gold_total": tot_gold, "rows": rows}


def compare_with_baseline(metrics: Dict,
                          baseline: Dict = None) -> Dict:
    """与权威基线逐格比对。任何一格不等即 FAIL。"""
    baseline = baseline or BASELINE
    out = {"gold_total": metrics["gold_total"],
           "baseline_gold_total": BASELINE_GOLD,
           "gold_match": metrics["gold_total"] == BASELINE_GOLD,
           "cells": {}, "all_match": True}
    for name, expect in baseline.items():
        got = metrics["hits"][name]
        d = {}
        for k in KS:
            ok = got[k] == expect[k]
            d["K%d" % k] = {"got": got[k], "expect": expect[k], "match": ok}
            if not ok:
                out["all_match"] = False
        out["cells"][name] = d
    out["all_match"] = out["all_match"] and out["gold_match"]
    return out


# ---------------------------------------------------------------- V-3
def verify_isolation() -> Dict:
    """在线层不得 import evaluation。静态检查 import 图。"""
    online = ("pipeline", "selection", "evidence", "reasoning",
              "index", "world", "ir", "data")
    banned_prefixes = ("evaluation", "src.evaluation")
    banned_modules = ("evaluation",)
    violations = []
    for pkg in online:
        base = PATHS.root / "src" / pkg
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                violations.append({"file": str(py), "error": str(exc)})
                continue
            for node in ast.walk(tree):
                names: List[str] = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    names = [mod] + ["%s.%s" % (mod, a.name) for a in node.names]
                for nm in names:
                    if nm in banned_modules or any(
                            nm.startswith(p) for p in banned_prefixes):
                        violations.append({
                            "file": str(py.relative_to(PATHS.root)),
                            "import": nm, "line": node.lineno})
    return {"violations": violations, "checked": list(online),
            "pass": not violations}


def main(argv: Optional[List[str]] = None):
    ap = argparse.ArgumentParser(prog="src.cli.verify")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--v1-limit", type=int, default=20)
    ap.add_argument("--only", default=None)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--mem-limit-mb", type=float, default=6000)
    args = ap.parse_args(argv)

    watch_memory(args.mem_limit_mb)
    s = SETTINGS
    ids = sorted(lite_ids())
    iids = ids[:args.limit] if args.limit else ids

    from datetime import datetime
    outdir = Path(args.outdir) if args.outdir else (
        PATHS.runs / "locator" /
        (datetime.now().strftime("%Y%m%dT%H%M") + "-verify"))
    outdir.mkdir(parents=True, exist_ok=True)

    only = (args.only or "V-1,V-2,V-3").split(",")
    summary = {"git_rev": _git_rev(), "n_tasks": len(iids), "ks": list(KS)}
    print("题数 %d  KS=%s" % (len(iids), list(KS)))
    print("输出 %s" % outdir)
    print("=" * 84)

    if "V-3" in only:
        r = verify_isolation()
        summary["V-3"] = r
        print("\n[V-3] 在线层隔离")
        print("  %s：%s" % ("PASS" if r["pass"] else "FAIL",
                            ", ".join(r["checked"])))
        for v in r["violations"][:10]:
            print("   ", v)

    if "V-1" in only:
        sub = iids[:args.v1_limit] if args.v1_limit else iids
        print("\n[V-1] 逐位比对（%d 题）" % len(sub))
        r = verify_bit_exact(sub, settings=s)
        summary["V-1"] = {k: v for k, v in r.items() if k != "detail"}
        n = r.get("n", 0)
        print("  file   %d/%d" % (r.get("file", 0), n))
        print("  single %d/%d" % (r.get("single", 0), n))
        print("  multi  %d/%d" % (r.get("multi", 0), n))
        for d in (r.get("detail") or [])[:5]:
            print("    %s" % d)

    if "V-2" in only:
        print("\n[V-2] 四格 x 四 K（%d 题）" % len(iids))
        r = verify_metrics(iids, settings=s)
        cmp_ = compare_with_baseline(r)
        summary["V-2"] = {"hits": r["hits"], "gold_total": r["gold_total"],
                          "compare": cmp_}
        with (outdir / "v2_rows.jsonl").open("w", encoding="utf-8") as f:
            for row in r["rows"]:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print("  gold 总数 %d（基线 %d）%s"
              % (r["gold_total"], BASELINE_GOLD,
                 "" if cmp_["gold_match"] else "  !! 不符"))
        print()
        print("  %-18s %10s %10s %10s %10s" % ("格", *["K=%d" % k for k in KS]))
        for _ro, _ex, name in CELLS:
            got = r["hits"][name]
            exp = BASELINE[name]
            cells = []
            for k in KS:
                mark = "" if got[k] == exp[k] else "!"
                cells.append("%d/%d%s" % (got[k], exp[k], mark))
            print("  %-18s %s" % (name, "  ".join("%10s" % c for c in cells)))
        print()
        print("  %s" % ("PASS：四格 x 四 K 全部与基线相同"
                        if cmp_["all_match"] else "FAIL：存在不等格（标 ! 处）"))

    with (outdir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\nsummary -> %s" % (outdir / "summary.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
