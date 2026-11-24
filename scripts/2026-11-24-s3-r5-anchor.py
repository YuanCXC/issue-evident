"""120 用 R5 理由提供新的函数起点（零新增调用）。

用户 2026-11-24 指定：复用已保存的千问回复，固定 15 个文件和候选名额。
  A 臂：只用 issue 提取锚点
  B 臂：在 A 的锚点之外，增加 R5 理由里 **issue 未给出、且能在提名文件源码中唯一绑定**
        的符号
两臂用同一套提名规则。主报 **原第 20 名之后新增几个目标、挤掉几个原有目标**。

提名规则与 119 相同（跑前冻结）：
  锚点      issue 词项 ∩ 窗口标识符，按窗口内 df 升序取最具体的至多 8 个（A 臂）
  R5 追加   R5 理由里出现、issue 全文未出现、且在该文件源码中只被一个函数包含的标识符
  种子      正文含至少一个锚点、且 BM25 名次前 30 的窗口函数
  路径      从种子沿 repo.calls 前向走，限窗口内，最多 2 跳
  改写      锚点被重新赋值 / 锚点出现在 BoolOp、IfExp 判定 / 锚点出现在 return 复合表达式
  提名      改写函数按（跳数, BM25 名次），其余按 A 文本序补齐
  宽度      50（K 的最大值）

用法：
  python scripts/2026-11-24-s3-r5-anchor.py --limit 3 --outdir scratch/p120
  python scripts/2026-11-24-s3-r5-anchor.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import json
import re
import sqlite3
import sys
import time
import warnings
from collections import Counter, deque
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
    "eval120", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

dedup_spec = importlib.util.spec_from_file_location(
    "d120", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(dedup_spec)
dedup_spec.loader.exec_module(D)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
R5_REQ = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/requests.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/120-r5-anchor/20261124-anchors"
KS = (10, 20, 50)
SEED_TOP = 30
MAX_HOPS = 2
MAX_ANCHORS = 8
WIDTH = 50
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


# ------------------------------------------------------------------ 窗口解析
def parse_window(repo, files):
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
    if not anchors:
        return "neutral", ()
    ok, _k, _w = D.forward_probe(node)
    if ok:
        return "forward", ("forward",)
    pats = set()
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
            pool = [child.test] if isinstance(child, ast.IfExp) else child.values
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
    return ("rewrite", tuple(sorted(pats))) if pats else ("neutral", ())


def build_path(repo, seeds_sids, window_sids):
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


def load_r5():
    """{iid: [(path, reason_text)]}"""
    out = {}
    for line in R5_REQ.open(encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("status") != "ok":
            continue
        try:
            payload = json.loads(r["text"])
        except (json.JSONDecodeError, KeyError):
            continue
        items = []
        for f in payload.get("files") or []:
            if isinstance(f, dict) and f.get("path"):
                items.append((f["path"], f.get("reason") or ""))
        out[r["iid"]] = items
    return out


def r5_symbols(items, window, issue_text, file_ident_sets):
    """R5 理由里、issue 未给出、且在该文件里只被一个函数包含的标识符。

    返回 {path: [symbol, ...]}，只保留路径在 15 文件窗内的条目。
    """
    chosen = {}
    issue_lower = issue_text.lower()
    for path, reason in items:
        if path not in window or not reason:
            continue
        idents = {m.group(0) for m in IDENT.finditer(reason)}
        sets = file_ident_sets.get(path) or []
        keep = []
        for sym in sorted(idents):
            if sym.lower() in issue_lower:
                continue
            holders = [i for i, s in enumerate(sets) if sym in s]
            if len(holders) == 1:
                keep.append(sym)
        if keep:
            chosen[path] = keep
    return chosen


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def nominate(keys, rank, nodes, anchors, seeds, repo, window_sids, sid_of, sid_key):
    """给定锚点，返回 (候选键序列, 改写函数键列表)。"""
    seed_keys = [k for k in keys if k in nodes
                 and rank[k] <= SEED_TOP
                 and any(t in function_identifiers(nodes[k]) for t in anchors)]
    seeds_sids = [sid_of[k] for k in seed_keys if k in sid_of]
    path = build_path(repo, seeds_sids, window_sids) if seeds_sids else {}
    path_keys = [(sid_key[s], d) for s, d in path.items() if s in sid_key]
    path_keys.sort(key=lambda x: (x[1], rank[x[0]]))
    rewrites = []
    for key, d in path_keys:
        node = nodes.get(key)
        if node is None:
            continue
        kind, _p = classify(node, set(anchors))
        if kind == "rewrite":
            rewrites.append(key)
    rewrites.sort(key=lambda k: (dict(path_keys)[k], rank[k]))
    cand = list(rewrites)
    cand += [k for k in keys if k not in cand]
    return cand[:WIDTH], rewrites, path_keys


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
    r5 = load_r5()
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [i for i in iids if i in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} r5_tasks={len(r5)} width={WIDTH} hops={MAX_HOPS}",
          flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                window = set(files)
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snap = w.snapshot_id
                ordered = [f for f in allf
                           if f["path"] in window and not P0._is_test_path(f["path"])]
                ordered.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                keys = [(f["path"], f["qname"]) for f in ordered]
                rank = {k: i + 1 for i, k in enumerate(keys)}

                repo = Repository(conn, snap, *identity(conn, snap))
                raw = parse_window(repo, files)
                sid_of, nodes = {}, {}
                for key in keys:
                    cands = repo.lookup.get(key, [])
                    if len(cands) == 1:
                        sid_of[key] = cands[0]
                        sym = repo.symbols[cands[0]]
                        node = raw.get((key[0], sym.start))
                        if node is not None:
                            nodes[key] = node
                sid_key = {v: k for k, v in sid_of.items()}
                window_sids = set(sid_of.values())

                # ---- A 臂锚点：issue 词项 ∩ 窗口标识符
                idents = {}
                for key, node in nodes.items():
                    ident = function_identifiers(node)
                    for t in terms:
                        if t in ident:
                            idents.setdefault(t, set()).add(key)
                anchors_a = sorted(idents, key=lambda t: (len(idents[t]), t))[:MAX_ANCHORS]

                # ---- B 臂锚点：A + R5 唯一绑定符号
                file_sets = {}
                for key, node in nodes.items():
                    file_sets.setdefault(key[0], []).append(function_identifiers(node))
                r5_syms = r5_symbols(r5.get(iid, []), window, text, file_sets)
                extra = []
                for path, syms in r5_syms.items():
                    for s in syms:
                        if s not in anchors_a and s not in extra:
                            extra.append(s)
                anchors_b = anchors_a + extra[:MAX_ANCHORS]
                anchors_b = anchors_b[: 2 * MAX_ANCHORS]

                cand_a, rw_a, path_a = nominate(
                    keys, rank, nodes, anchors_a, None, repo, window_sids, sid_of, sid_key)
                cand_b, rw_b, path_b = nominate(
                    keys, rank, nodes, anchors_b, None, repo, window_sids, sid_of, sid_key)

                row = {
                    "iid": iid, "n_gold": len(targets), "n_window": len(keys),
                    "anchors_a": anchors_a,
                    "r5_extra": extra[:12],
                    "n_r5_extra": len(extra),
                    "n_path_a": len(path_a), "n_path_b": len(path_b),
                    "n_rewrite_a": len(rw_a), "n_rewrite_b": len(rw_b),
                    "a": [list(k) for k in cand_a],
                    "b": [list(k) for k in cand_b],
                }
                for arm in ("a", "b"):
                    kk = [tuple(x) for x in row[arm]]
                    row[f"{arm}_hits"] = {str(k): len(set(kk[:k]) & targets) for k in KS}
                # 深位账：原 BM25 名次 > 20 的目标
                deep_targets = {t for t in targets if rank.get(t, 10 ** 9) > 20}
                a_set, b_set = {tuple(v) for v in row["a"]}, {tuple(v) for v in row["b"]}
                row["deep_new"] = [list(t) for t in sorted((b_set - a_set) & deep_targets)]
                row["deep_lost"] = [list(t) for t in sorted((a_set - b_set) & deep_targets)]
                row["any_new"] = [list(t) for t in sorted((b_set - a_set) & targets)]
                row["any_lost"] = [list(t) for t in sorted((a_set - b_set) & targets)]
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
    denom = sum(r["n_gold"] for r in rows)
    out = {"tasks": len(rows), "gold": denom, "cells": {}}
    for arm in ("a", "b"):
        hits = {str(k): sum(r[f"{arm}_hits"][str(k)] for r in rows) for k in KS}
        out["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, denom), 4) for k, v in hits.items()},
            "tasks_any": {str(k): sum(1 for r in rows if r[f"{arm}_hits"][str(k)] > 0)
                          for k in KS}}
    out["applicable"] = {
        "tasks_with_r5": sum(1 for r in rows if r["n_r5_extra"] > 0),
        "r5_extra_total": sum(r["n_r5_extra"] for r in rows),
        "r5_extra_median": sorted(r["n_r5_extra"] for r in rows)[len(rows) // 2],
        "path_a_median": sorted(r["n_path_a"] for r in rows)[len(rows) // 2],
        "path_b_median": sorted(r["n_path_b"] for r in rows)[len(rows) // 2],
        "rewrite_a_median": sorted(r["n_rewrite_a"] for r in rows)[len(rows) // 2],
        "rewrite_b_median": sorted(r["n_rewrite_b"] for r in rows)[len(rows) // 2],
    }
    # 主报：深位新增与挤出
    out["deep_ledger"] = {
        "tasks_with_deep_new": sum(1 for r in rows if r["deep_new"]),
        "deep_new_total": sum(len(r["deep_new"]) for r in rows),
        "tasks_with_deep_lost": sum(1 for r in rows if r["deep_lost"]),
        "deep_lost_total": sum(len(r["deep_lost"]) for r in rows),
        "tasks_with_any_new": sum(1 for r in rows if r["any_new"]),
        "any_new_total": sum(len(r["any_new"]) for r in rows),
        "tasks_with_any_lost": sum(1 for r in rows if r["any_lost"]),
        "any_lost_total": sum(len(r["any_lost"]) for r in rows),
    }
    # 逐题配对
    from math import comb

    def exact_p(a, b):
        n = a + b
        if n == 0:
            return 1.0
        lo = min(a, b)
        return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))

    out["B_vs_A"] = {}
    for k in KS:
        d = [r["b_hits"][str(k)] - r["a_hits"][str(k)] for r in rows]
        up = sum(1 for v in d if v > 0)
        dn = sum(1 for v in d if v < 0)
        out["B_vs_A"][str(k)] = {"up": up, "down": dn,
                                 "same": len(d) - up - dn, "delta": sum(d),
                                 "p": round(exact_p(up, dn), 6)}
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
