"""119 把行为证据归给改变结果的函数（零调用，候选层验证）。

用户 2026-11-24 指定方案 1 为首选：从 issue 中明确的返回值、字段或异常出发，逆向追踪实际
传到观察点的值。遇到只原样转发的函数继续追；遇到改写该值、选择其来源或决定是否返回它的
语句，就提名所在函数。

三臂（同宽候选，全部 299 题、逐题原 15 个文件）
  A · 文本序      116 control 的 BM25 序
  B · 同路径对照  相同的 issue 锚点、绑定与路径；路径上的函数按原 BM25 序进入候选，
                  其余名额按 A 的文本序补齐
  C · 按语句归属  从同一条路径里优先提名实际改变本题所涉值或分支的函数（按路径跳数、
                  再按 BM25 序），其余名额按 A 的文本序补齐

判据（跑前冻结）
  锚点        取自 issue 词项，且必须在窗口内某个函数的标识符里逐字出现；
              按窗口内 df 升序取最具体的至多 8 个
  种子        正文含至少一个锚点、且 BM25 名次在前 30 的窗口函数
  路径        从每个种子沿 repo.calls 前向走，限窗口内函数，最多 2 跳
  改写        以下任一：锚点被重新赋值；锚点出现在 BoolOp(Or/And) 或 IfExp 的判定里；
              锚点出现在 return 的复合表达式里（不是裸 return 锚点）
  转发        115 的判据：去 docstring 后只剩一条裸调用，实参即形参
  其余        中性
  提名        改写函数按 (跳数, BM25 名次) 排序；无改写则 C 退化为 A

报告顺序：先报适用面，再报候选层新增与挤出，重点单报原 BM25 名次 > 20 的新增。

用法：
  python scripts/2026-11-24-s3-behavior-attribution.py --limit 3 --outdir scratch/p119
  python scripts/2026-11-24-s3-behavior-attribution.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import json
import sqlite3
import sys
import time
import warnings
from collections import Counter, defaultdict, deque
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import importlib.util  # noqa: E402

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval119", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

dedup_spec = importlib.util.spec_from_file_location(
    "d119", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(dedup_spec)
dedup_spec.loader.exec_module(D)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/119-behavior-attribution/20261124-candidates"
KS = (10, 20, 50)
SEED_TOP = 30
MAX_HOPS = 2
MAX_ANCHORS = 8


# ------------------------------------------------------------------ 窗口解析
def parse_window(repo, files):
    """{(path, start): node}，只解析窗口内的 15 个文件，每个文件只解析一次。"""
    nodes = {}
    for path in files:
        text = repo.source.get(path)
        if text is None:
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nodes[(path, node.lineno)] = node
    return nodes


def function_identifiers(node):
    """函数体内出现的标识符（Name.id 与属性尾段）与形参名。"""
    out = set()
    a = node.args
    for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
        out.add(arg.arg)
    if a.vararg:
        out.add(a.vararg.arg)
    if a.kwarg:
        out.add(a.kwarg.arg)
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            out.add(child.id)
        elif isinstance(child, ast.Attribute):
            out.add(child.attr)
        elif isinstance(child, ast.arg):
            out.add(child.arg)
    return out


def classify(node, anchors):
    """返回 (kind, patterns)。kind ⊂ {rewrite, forward, neutral}。"""
    if not anchors:
        return "neutral", ()
    body = D.body_without_docstring(node)
    pats = set()

    # 转发（115 判据）
    ok, _key, _why = D.forward_probe(node)
    if ok:
        return "forward", ("forward",)

    for child in ast.walk(node):
        if isinstance(child, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = []
            if isinstance(child, ast.Assign):
                targets = child.targets
            elif isinstance(child, ast.AugAssign):
                targets = [child.target]
            elif child.target is not None:
                targets = [child.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id in anchors:
                    pats.add("rebind")
        elif isinstance(child, (ast.BoolOp, ast.IfExp)):
            test = child.test if isinstance(child, ast.IfExp) else None
            pool = [test] if test is not None else child.values
            for sub in pool:
                if sub is None:
                    continue
                for x in ast.walk(sub):
                    if isinstance(x, ast.Name) and x.id in anchors:
                        pats.add("fallback")
        elif isinstance(child, ast.Return) and child.value is not None:
            if isinstance(child.value, (ast.BinOp, ast.Call, ast.BoolOp,
                                        ast.Compare, ast.IfExp, ast.UnaryOp)):
                for x in ast.walk(child.value):
                    if isinstance(x, ast.Name) and x.id in anchors:
                        pats.add("transform_return")

    kind = "rewrite" if pats else "neutral"
    return kind, tuple(sorted(pats))


# ------------------------------------------------------------------ 路径
def build_path(repo, seeds_sids, window_sids):
    """从种子沿 calls 前向 BFS，限窗口内，最多 MAX_HOPS 跳。返回 {sid: distance}。"""
    dist = {}
    q = deque()
    for sid in seeds_sids:
        dist[sid] = 0
        q.append(sid)
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= MAX_HOPS:
            continue
        for nxt in repo.calls[cur]:
            if nxt not in window_sids or nxt in dist:
                continue
            dist[nxt] = d + 1
            q.append(nxt)
    return dist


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
    ap.add_argument("--iids", help="逗号分隔，只跑这些题")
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

    print(f"tasks={len(iids)} ks={list(KS)} seed_top={SEED_TOP} hops={MAX_HOPS}", flush=True)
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

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snap = w.snapshot_id
                fset = set(files)
                ordered = [f for f in allf
                           if f["path"] in fset and not P0._is_test_path(f["path"])]
                ordered.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                a_keys = [(f["path"], f["qname"]) for f in ordered]
                rank = {k: i + 1 for i, k in enumerate(a_keys)}
                a_list = a_keys[: max(KS)]

                repo = Repository(conn, snap, *identity(conn, snap))
                raw_nodes = parse_window(repo, files)
                sid_of = {}
                for key in a_keys:
                    cands = repo.lookup.get(key, [])
                    if len(cands) == 1:
                        sid_of[key] = cands[0]
                sid_key = {v: k for k, v in sid_of.items()}
                window_sids = set(sid_of.values())

                # 把 (path, start) 的节点改挂到 (path, qname) 上
                nodes = {}
                for key, sid in sid_of.items():
                    sym = repo.symbols[sid]
                    node = raw_nodes.get((key[0], sym.start))
                    if node is not None:
                        nodes[key] = node

                # ---- 锚点：issue 词项 ∩ 窗口标识符，按 df 升序取最具体的
                idents = {}
                for key, node in nodes.items():
                    ident = function_identifiers(node)
                    for t in terms:
                        if t in ident:
                            idents.setdefault(t, set()).add(key)
                anchors = sorted(idents, key=lambda t: (len(idents[t]), t))[:MAX_ANCHORS]

                # ---- 种子
                seed_keys = [k for k in a_keys if k in nodes
                             and rank[k] <= SEED_TOP
                             and any(t in function_identifiers(nodes[k]) for t in anchors)]
                seeds_sids = [sid_of[k] for k in seed_keys if k in sid_of]

                path = build_path(repo, seeds_sids, window_sids) if seeds_sids else {}
                path_keys = [(sid_key[s], d) for s, d in path.items() if s in sid_key]
                path_keys.sort(key=lambda x: (x[1], rank[x[0]]))

                # ---- 分类
                kinds = {}
                for key, d in path_keys:
                    node = nodes.get(key)
                    if node is None:
                        kinds[key] = ("neutral", (), d)
                        continue
                    kind, pats = classify(node, set(anchors))
                    kinds[key] = (kind, pats, d)
                rewrites = [k for k, (kind, _p, _d) in kinds.items() if kind == "rewrite"]
                rewrites.sort(key=lambda k: (kinds[k][2], rank[k]))

                # ---- 三臂候选表（同宽 = max(KS)）
                width = max(KS)
                a_list = a_keys[:width]
                b_list = [k for k, _d in path_keys][:width]
                b_list += [k for k in a_list if k not in b_list]
                c_list = list(rewrites)
                c_list += [k for k in a_list if k not in c_list]
                b_list, c_list = b_list[:width], c_list[:width]

                row = {
                    "iid": iid, "n_gold": len(targets), "n_window": len(a_keys),
                    "anchors": anchors[:8],
                    "n_seeds": len(seed_keys), "n_path": len(path_keys),
                    "n_rewrite": len(rewrites),
                    "path_kinds": dict(Counter(k for k, _p, _d in kinds.values())),
                    "rewrite_ranks": [rank[k] for k in rewrites[:10]],
                    "applicable": bool(rewrites),
                    "a": [list(k) for k in a_list],
                    "b": [list(k) for k in b_list],
                    "c": [list(k) for k in c_list],
                }
                for arm in ("a", "b", "c"):
                    keys = [tuple(x) for x in row[arm]]
                    row[f"{arm}_hits"] = {str(k): len(set(keys[:k]) & targets) for k in KS}
                # 深位新增：C 比 A 新带进的目标，其原 BM25 名次
                a_set = {tuple(x) for x in row["a"]}
                c_keys = [tuple(x) for x in row["c"]]
                row["c_extra_targets"] = [
                    {"key": list(t), "bm25_rank": rank[t]}
                    for t in targets if t in set(c_keys) and t not in a_set]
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


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    denom = sum(r["n_gold"] for r in rows)
    out = {"tasks": len(rows), "gold": denom, "cells": {}}
    for arm in ("a", "b", "c"):
        hits = {str(k): sum(r[f"{arm}_hits"][str(k)] for r in rows) for k in KS}
        out["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, denom), 4) for k, v in hits.items()},
            "tasks_any": {str(k): sum(1 for r in rows if r[f"{arm}_hits"][str(k)] > 0)
                          for k in KS},
        }
    out["applicable"] = {
        "tasks_with_rewrite": sum(1 for r in rows if r["applicable"]),
        "tasks_with_path": sum(1 for r in rows if r["n_path"] > 0),
        "tasks_with_seeds": sum(1 for r in rows if r["n_seeds"] > 0),
        "path_median": sorted(r["n_path"] for r in rows)[len(rows) // 2],
        "rewrite_median": sorted(r["n_rewrite"] for r in rows)[len(rows) // 2],
        "kind_totals": dict(Counter(k for r in rows
                                    for k, v in r["path_kinds"].items()
                                    for _ in range(v))),
    }
    for name, x, y in (("C_vs_B", "c", "b"), ("C_vs_A", "c", "a"), ("B_vs_A", "b", "a")):
        d = {k: [r[f"{x}_hits"][str(k)] - r[f"{y}_hits"][str(k)] for r in rows] for k in KS}
        out[name] = {str(k): {"up": sum(1 for v in d[k] if v > 0),
                              "down": sum(1 for v in d[k] if v < 0),
                              "same": sum(1 for v in d[k] if v == 0),
                              "delta": sum(d[k]),
                              "p": round(exact_p(sum(1 for v in d[k] if v > 0),
                                                 sum(1 for v in d[k] if v < 0)), 6)}
                      for k in KS}
    # C 比 A 新带进的目标，按原 BM25 名次分桶
    extra = [t for r in rows for t in r["c_extra_targets"]]
    out["c_extra"] = {
        "new_targets_total": len(extra),
        "bm25_rank_gt20": sum(1 for t in extra if t["bm25_rank"] > 20),
        "bm25_rank_gt100": sum(1 for t in extra if t["bm25_rank"] > 100),
        "bm25_rank_le10": sum(1 for t in extra if t["bm25_rank"] <= 10),
        "ranks": sorted(t["bm25_rank"] for t in extra),
    }
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
