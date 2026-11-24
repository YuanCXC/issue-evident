"""115 S3：纯转发函数按证据出处去重（零模型调用）。

用户 2026-11-24 给定的判据（原话）：

  相关函数很多时，区分它们各自贡献的证据。**按证据出处去重。** 如果几个纯转发函数的
  支持全部来自同一条下游语句，就少占几个名额。包装层如果自己改了参数或分支，保留独立
  竞争资格。

落地定义（跑前冻结，见 §判据）：

  纯转发  body 去掉 docstring 后只剩一条 `return X(...)` 或 `X(...)`；X 解析得出名字；
          实参只允许是形参名，且个数、次序与形参一致（不增、不删、不换序、不做变换）
  改参数  实参里出现常量、表达式、切片、关键字实参、或多于/少于形参
  有分支  body 多于一条语句，或含 if/for/while/try/with/match
  证据出处  (被调名, 实参名元组)。两个纯转发函数出处相同，即「支持来自同一条下游语句」
  去重    同一出处组内只保留候选序中最靠前的一个，其余整体下沉到序尾（少占名额）
  保留     非纯转发函数一律不动；纯转发但出处唯一的不动

被测对象：functions Recall@10，候选文件集固定为 S1 前 10 ＋ S2 `dir_import` 5 个
（112 的 `s1_10_plus` 臂），读序固定为 order_global（s0_rank, path, qname，剔测试路径）。

对照臂：
  base      112 的 s1_10_plus 原序
  dedup     上述去重后
  only      只把「出处重复」的函数下沉，不因纯转发本身扣分（dedup 的定义即此）

用法：
  python scripts/2026-11-24-s3-forwarder-dedup.py --limit 20 --outdir scratch/pilot-115
  python scripts/2026-11-24-s3-forwarder-dedup.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import sys
import time
import warnings
from collections import defaultdict
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
import pool as P0
import p1_access as P1
from curaloc import Repository, dotted

eval_spec = importlib.util.spec_from_file_location(
    "eval115", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/115-evidence-dedup/20261124-forwarder-dedup"
KS = (6, 8, 10, 20)


# ------------------------------------------------------------------ 判据实现
def body_without_docstring(node):
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def formal_params(node):
    a = node.args
    names = [x.arg for x in a.posonlyargs] + [x.arg for x in a.args]
    return names, [x.arg for x in a.kwonlyargs], a.vararg is not None, a.kwarg is not None


def forward_probe(node):
    """返回 (是否纯转发, 出处键 or None, 原因)。

    出处键 = (被调名, 实参名元组)。纯转发但被调名解析不出时返回 (False, None, ...)：
    解析不出就无法确认「同一条下游语句」，保守不动。
    """
    params, kwonly, has_var, has_kw = formal_params(node)
    if has_var or has_kw:
        return False, None, "variadic"
    body = body_without_docstring(node)
    if len(body) != 1:
        return False, None, f"{len(body)} statements"
    stmt = body[0]
    if isinstance(stmt, ast.Return):
        expr = stmt.value
    elif isinstance(stmt, ast.Expr):
        expr = stmt.value
    else:
        return False, None, type(stmt).__name__
    if not isinstance(expr, ast.Call):
        return False, None, "not a bare call"
    if expr.keywords:
        return False, None, "keyword args"
    callee = dotted(expr.func)
    if not callee:
        return False, None, "callee unresolvable"
    names = []
    for a in expr.args:
        if isinstance(a, ast.Starred):
            return False, None, "starred arg"
        if not isinstance(a, ast.Name):
            return False, None, "transformed arg"
        names.append(a.id)
    # 实参必须是形参本身，不增不删不换序
    if names != params[:len(names)] or len(names) != len(params):
        return False, None, "args differ from formals"
    return True, (callee, tuple(names)), "pure forward"


def symbol_nodes(repo, paths):
    """(path, start_line) -> FunctionDef/AsyncFunctionDef 节点，只解析窗口内文件。"""
    out = {}
    for path in paths:
        text = repo.source.get(path)
        if text is None:
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[(path, node.lineno)] = node
    return out


def order_global(allf, files):
    fset = set(files)
    out = [f for f in allf
           if f["path"] in fset and not P0._is_test_path(f["path"])]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def dedup(order, nodes):
    """纯转发且出处重复的，除组内最靠前的一个外，全部下沉到序尾。"""
    group = defaultdict(list)
    probe = {}
    for i, f in enumerate(order):
        node = nodes.get((f["path"], f["start"]))
        if node is None:
            probe[i] = (False, None, "no node")
            continue
        probe[i] = forward_probe(node)
        if probe[i][0]:
            group[probe[i][1]].append(i)
    demoted = set()
    groups_fired = []
    for key, members in group.items():
        if len(members) < 2:
            continue
        members.sort()
        groups_fired.append({"key": list(key[0]), "args": list(key[1]),
                             "members": [(order[i]["path"], order[i]["qname"]) for i in members],
                             "kept": (order[members[0]]["path"], order[members[0]]["qname"])})
        demoted.update(members[1:])
    new = [f for i, f in enumerate(order) if i not in demoted] + \
          [f for i, f in enumerate(order) if i in demoted]
    stats = {
        "candidates": len(order),
        "pure_forwarders": sum(1 for v in probe.values() if v[0]),
        "demoted": len(demoted),
        "groups_fired": groups_fired,
    }
    return new, stats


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
    ap.add_argument("--all", action="store_true",
                    help="全部 299 题；默认只跑 S1 前 10 未含 gold 文件的题")
    args = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning,
                            message=".*'ast.Num'.*")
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

    if args.all:
        iids = sorted(prior)
    else:
        iids = sorted(i for i, r in prior.items() if not r["gold_file_in_s1_10"])
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} ks={list(KS)} mode={'all' if args.all else 'missed'}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            P0.sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snapshot = w.snapshot_id
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}

                base = order_global(allf, files)
                row = {"iid": iid, "n_gold": len(targets), "n_files": len(files)}
                base_keys = [(f["path"], f["qname"]) for f in base]
                row["base_hits"] = {str(k): len(set(base_keys[:k]) & targets) for k in KS}

                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                nodes = symbol_nodes(repo, files)
                deduped, stats = dedup(base, nodes)
                row["stats"] = stats
                dd_keys = [(f["path"], f["qname"]) for f in deduped]
                row["dedup_hits"] = {str(k): len(set(dd_keys[:k]) & targets) for k in KS}
                # 去重后仍在窗内的 gold 是否移位
                row["gold_rank_base"] = {f"{p}::{q}": i + 1
                                         for i, (p, q) in enumerate(base_keys) if (p, q) in targets}
                row["gold_rank_dedup"] = {f"{p}::{q}": i + 1
                                          for i, (p, q) in enumerate(dd_keys) if (p, q) in targets}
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
    summary = {"tasks": len(rows), "cells": {}}
    for arm in ("base", "dedup"):
        hits = {str(k): sum(r[f"{arm}_hits"][str(k)] for r in rows) for k in KS}
        summary["cells"][arm] = {
            "hits": hits,
            "tasks_with_any_hit": {str(k): sum(1 for r in rows if r[f"{arm}_hits"][str(k)] > 0)
                                   for k in KS},
        }
    k = "10"
    up = sum(1 for r in rows if r["dedup_hits"][k] > r["base_hits"][k])
    down = sum(1 for r in rows if r["dedup_hits"][k] < r["base_hits"][k])
    summary["paired_k10"] = {
        "base": sum(r["base_hits"][k] for r in rows),
        "dedup": sum(r["dedup_hits"][k] for r in rows),
        "delta": sum(r["dedup_hits"][k] - r["base_hits"][k] for r in rows),
        "up": up, "down": down, "p": round(exact_p(up, down), 6),
    }
    fired = [r for r in rows if r["stats"]["demoted"] > 0]
    summary["rule_firing"] = {
        "tasks_with_demotion": len(fired),
        "tasks_total": len(rows),
        "pure_forwarders_total": sum(r["stats"]["pure_forwarders"] for r in rows),
        "demoted_total": sum(r["stats"]["demoted"] for r in rows),
        "candidates_total": sum(r["stats"]["candidates"] for r in rows),
        "examples": [{"iid": r["iid"], "groups": r["stats"]["groups_fired"][:2]}
                     for r in fired[:5]],
    }
    (outdir / "summary.json").write_bytes(
        (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
