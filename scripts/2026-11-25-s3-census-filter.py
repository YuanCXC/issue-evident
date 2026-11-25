"""123b 非目标函数提前排除的效果（零模型调用，全 299 题）。

用户 2026-11-25 问「非目标函数能不能提前排除掉」。123 只统计了每类规则的命中量与
误伤量，本轮把规则真正套上去、重算名次，看函数定位前 K 命中怎么变。

每臂 = 从窗内非测试函数里删掉所有满足该规则条件的函数（**包括 gold**，被删的 gold
即算丢失），再按剩余函数的原 BM25 名次重新编号，取前 K 个。

  F0  不删（116 control，应复现 153/372）
  F1  zero_overlap      索引 token 与 issue 词项零重合
  F2  dunder            裸名 __x__
  F3  one_line          起止行跨度 ≤ 1
  F4  private           裸名 _x（非 dunder）
  F5  pure_forward      115 判据：只剩一条裸调用，实参即形参
  F6  no_call_edge      在 CuraLoc 图里既无出边也无入边
  F7  no_single_bind    lookup 里不是唯一绑定
  Fu  union_safe        F1 ∪ F3 ∪ F5 ∪ F7
  Fa  union_all         七条全并

逐题配对：各臂对 F0 的命中数之差，双侧精确检验；并记「被删函数个数」与
「被删的 gold 个数」。

用法：
  python scripts/2026-11-25-s3-census-filter.py --limit 5 --outdir scratch/p123b
  python scripts/2026-11-25-s3-census-filter.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import Counter
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

cov004_spec = importlib.util.spec_from_file_location(
    "cov004_123b", ROOT / "experiments/004-full-coverage-necessity/code/coverage004.py")
coverage004 = importlib.util.module_from_spec(cov004_spec)
cov004_spec.loader.exec_module(coverage004)

dedup_spec = importlib.util.spec_from_file_location(
    "d123b", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(dedup_spec)
dedup_spec.loader.exec_module(D)

eval_spec = importlib.util.spec_from_file_location(
    "eval123b", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/123-gold-census/20261125-filters"
KS = (6, 8, 10, 20)
RULES = ("zero_overlap", "dunder", "one_line", "private",
         "pure_forward", "no_call_edge", "no_single_bind")
ARMS = ("F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "Fu", "Fa")
UNION_SAFE = ("zero_overlap", "one_line", "pure_forward", "no_single_bind")
tokenize_text = coverage004.tokenize_text
slice_tokens = coverage004.slice_tokens


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def ast_index(repo):
    out = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            ok, _k, _w = D.forward_probe(node)
            out[(path, node.lineno)] = bool(ok)
    return out


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--iids")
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
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [i for i in iids if i in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} arms={list(ARMS)} ks={list(KS)}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                qset = set(terms)

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                p0 = w._p0
                meta = p0.fn_index[0]
                line_cache = p0.line_cache
                snapshot = w.snapshot_id
                scores = p0.fn_index[2].score_query(terms)
                order_all = sorted(range(len(meta)),
                                   key=lambda i: (-scores[i], meta[i]["path"], meta[i]["qname"]))

                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                asts = ast_index(repo)
                calls = {sid: set(repo.calls.get(sid) or ()) for sid in repo.symbols}
                called_by = {sid: set(repo.called_by.get(sid) or ()) for sid in repo.symbols}
                start_of = {sid: repo.symbols[sid].start for sid in repo.symbols}
                lookup = {k: list(v) for k, v in repo.lookup.items()}
                repo = None
                gc.collect()

                fset = set(files)
                window = []
                for i in order_all:
                    m = meta[i]
                    if m["path"] not in fset or P0._is_test_path(m["path"]):
                        continue
                    key = (m["path"], m["qname"])
                    toks = set(tokenize_text(m["qname"]) * 2
                               + slice_tokens(line_cache.get(m["path"]) or [],
                                              m["start"], m["end"]))
                    bare = m["qname"].split(".")[-1]
                    sids = lookup.get(key) or []
                    sid = sids[0] if len(sids) == 1 else None
                    forward = bool(asts.get((m["path"], start_of[sid]))) if sid else False
                    edges = (len(calls.get(sid) or ()) + len(called_by.get(sid) or ())
                             if sid else 0)
                    window.append({
                        "key": key,
                        "flags": {
                            "zero_overlap": not (toks & qset),
                            "dunder": bare.startswith("__") and bare.endswith("__"),
                            "one_line": (m["end"] - m["start"] + 1) <= 1,
                            "private": bare.startswith("_") and not bare.startswith("__"),
                            "pure_forward": forward,
                            "no_call_edge": edges == 0,
                            "no_single_bind": sid is None,
                        },
                    })

                arm_hits, removed, removed_gold = {}, {}, {}
                for arm in ARMS:
                    if arm == "F0":
                        keep = window
                    else:
                        if arm == "Fu":
                            names = UNION_SAFE
                        elif arm == "Fa":
                            names = RULES
                        else:
                            names = (RULES[int(arm[1]) - 1],)
                        keep = [x for x in window
                                if not any(x["flags"][r] for r in names)]
                        removed[arm] = len(window) - len(keep)
                        removed_gold[arm] = sum(1 for x in window
                                                 if x["key"] in targets
                                                 and any(x["flags"][r] for r in names))
                    picks = [x["key"] for x in keep]
                    arm_hits[arm] = {str(k): len(set(picks[:k]) & targets) for k in KS}

                row = {"iid": iid, "n_gold": len(targets), "n_window": len(window),
                       "hits": arm_hits, "removed": removed, "removed_gold": removed_gold}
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
    analyse(outdir)


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    out = {"tasks": len(rows), "gold": sum(r["n_gold"] for r in rows),
           "window_total": sum(r["n_window"] for r in rows),
           "arms": {}, "paired_vs_F0": {}}
    for arm in ARMS:
        out["arms"][arm] = {
            "hits": {str(k): sum(r["hits"][arm][str(k)] for r in rows) for k in KS},
            "removed": sum((r["removed"].get(arm) or 0) for r in rows),
            "removed_gold": sum((r["removed_gold"].get(arm) or 0) for r in rows),
            "tasks_any": {str(k): sum(1 for r in rows if r["hits"][arm][str(k)] > 0)
                          for k in KS},
        }
        d = {k: [r["hits"][arm][str(k)] - r["hits"]["F0"][str(k)] for r in rows] for k in KS}
        out["paired_vs_F0"][arm] = {
            str(k): {"up": sum(1 for v in d[k] if v > 0),
                     "down": sum(1 for v in d[k] if v < 0),
                     "same": sum(1 for v in d[k] if v == 0),
                     "delta": sum(d[k]),
                     "p": round(exact_p(sum(1 for v in d[k] if v > 0),
                                        sum(1 for v in d[k] if v < 0)), 6)}
            for k in KS}
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
