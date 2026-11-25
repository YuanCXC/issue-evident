"""123 目标函数特征普查与非目标可排除性（零模型调用，全 299 题）。

用户 2026-11-25 问了三件事，本轮只产出对应读数，不作判断：

  1. 目标函数都有什么特点 —— 372 个 gold 函数按「形态 / 长度 / 文件内名次 /
     BM25 名次 / 是否在 S1 前 10 文件 / 是否在本窗」摊开。
  2. issue 只能找到一部分吗 —— 统计 gold 的函数裸名、类名、文件路径是否在
     issue 原文里出现，并按 BM25 名次分桶交叉。
  3. 非目标函数能不能提前排除掉 —— 窗内非测试、非 gold 的函数总数，与五类零
     调用规则的命中量及各自误伤 gold 数：与 issue 词项零重合（BM25 恒 0 分）、
     dunder、单行函数、纯转发（115 判据）、窗内既无出边也无入边。

对照臂沿用 116 的 `control`（`tokenize_text(qname) × 2 + body`），逐题核对
K=10 是否复现 153/372。

用法：
  python scripts/2026-11-25-s3-gold-census.py --limit 5 --outdir scratch/p123
  python scripts/2026-11-25-s3-gold-census.py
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
    "cov004_123", ROOT / "experiments/004-full-coverage-necessity/code/coverage004.py")
coverage004 = importlib.util.module_from_spec(cov004_spec)
cov004_spec.loader.exec_module(coverage004)

dedup_spec = importlib.util.spec_from_file_location(
    "d123", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(dedup_spec)
dedup_spec.loader.exec_module(D)

eval_spec = importlib.util.spec_from_file_location(
    "eval123", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/123-gold-census/20261125-census"
KS = (6, 8, 10, 20)
tokenize_text = coverage004.tokenize_text
slice_tokens = coverage004.slice_tokens


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def ast_index(repo):
    """{(path, start): {n_lines, n_stmts, call_only, is_dunder, is_private, forward}}。"""
    out = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = D.body_without_docstring(node)
            stmts = [s for s in body if not isinstance(s, ast.Pass)]
            ok, _key, _why = D.forward_probe(node)
            out[(path, node.lineno)] = {
                "n_lines": (node.end_lineno or node.lineno) - node.lineno + 1,
                "n_stmts": len(stmts),
                "call_only": (len(stmts) == 1 and isinstance(stmts[0], ast.Return)
                              and isinstance(stmts[0].value, ast.Call)),
                "is_dunder": node.name.startswith("__") and node.name.endswith("__"),
                "is_private": node.name.startswith("_") and not node.name.startswith("__"),
                "forward": bool(ok),
            }
    return out


def mention_features(text, qname, path):
    low = text.lower()
    parts = qname.split(".")
    bare = parts[-1]
    cls = parts[-2] if len(parts) >= 2 else ""
    toks = tokenize_text(qname)
    return {
        "bare_in_issue": bare.lower() in low,
        "cls_in_issue": bool(cls) and cls.lower() in low,
        "path_in_issue": path.lower() in low,
        "basename_in_issue": path.rsplit("/", 1)[-1].lower() in low,
        "all_name_tokens_in_issue": bool(toks) and all(t in low for t in toks),
        "any_name_token_in_issue": any(t in low for t in toks),
    }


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

    print(f"tasks={len(iids)} ks={list(KS)}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                s1 = set(r0["s1_10"])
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
                rank_all = {(meta[i]["path"], meta[i]["qname"]): pos
                            for pos, i in enumerate(order_all, 1)}

                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                asts = ast_index(repo)
                calls = {sid: set(repo.calls.get(sid) or ()) for sid in repo.symbols}
                called_by = {sid: set(repo.called_by.get(sid) or ()) for sid in repo.symbols}
                start_of = {sid: repo.symbols[sid].start for sid in repo.symbols}
                path_of = {sid: repo.symbols[sid].path for sid in repo.symbols}
                lookup = {k: list(v) for k, v in repo.lookup.items()}
                repo = None
                gc.collect()

                fset = set(files)
                window, per_file = [], Counter()
                for i in order_all:
                    m = meta[i]
                    if m["path"] not in fset or P0._is_test_path(m["path"]):
                        continue
                    per_file[m["path"]] += 1
                    key = (m["path"], m["qname"])
                    toks = Counter(tokenize_text(m["qname"]) * 2
                                   + slice_tokens(line_cache.get(m["path"]) or [],
                                                  m["start"], m["end"]))
                    window.append({"key": key, "rank": rank_all[key],
                                   "in_file_rank": per_file[m["path"]],
                                   "score": scores[i], "tokens": toks,
                                   "start": m["start"], "end": m["end"]})
                window_rank = {x["key"]: pos for pos, x in enumerate(window, 1)}
                hits = {str(k): sum(1 for key in targets
                                    if window_rank.get(key, 10 ** 9) <= k) for k in KS}

                # ---- gold 特征
                gold_rows = []
                for key in sorted(targets):
                    path, qname = key
                    item = window[window_rank[key] - 1] if key in window_rank else None
                    gold_rows.append({
                        "path": path, "qname": qname,
                        "in_window": item is not None,
                        "window_rank": window_rank.get(key),
                        "global_rank": rank_all.get(key),
                        "in_s1_10": path in s1,
                        "kind": "method" if len(qname.split(".")) >= 2 else "function",
                        "n_lines": (item["end"] - item["start"] + 1) if item else None,
                        "in_file_rank": item["in_file_rank"] if item else None,
                        "score": round(item["score"], 6) if item else None,
                        **mention_features(text, qname, path),
                    })

                # ---- 规则命中（窗内全部函数，含 gold，各自单独计误伤）
                rule, rule_gold = Counter(), Counter()
                for x in window:
                    is_gold = x["key"] in targets
                    bare = x["key"][1].split(".")[-1]
                    sids = lookup.get(x["key"]) or []
                    sid = sids[0] if len(sids) == 1 else None
                    info = asts.get((x["key"][0], start_of[sid])) if sid else None
                    edges = 0
                    if sid is not None:
                        edges = len(calls.get(sid) or ()) + len(called_by.get(sid) or ())
                    flags = {
                        "zero_overlap": not (set(x["tokens"]) & qset),
                        "dunder": bare.startswith("__") and bare.endswith("__"),
                        "one_line": (x["end"] - x["start"] + 1) <= 1,
                        "private": bare.startswith("_") and not bare.startswith("__"),
                        "pure_forward": bool(info and info["forward"]),
                        "no_call_edge": edges == 0,
                        "no_single_bind": sid is None,
                    }
                    for name, hit in flags.items():
                        if hit:
                            rule[name] += 1
                            rule_gold[name] += int(is_gold)

                row = {
                    "iid": iid, "n_gold": len(targets),
                    "n_window": len(window),
                    "n_non_target": len(window) - sum(
                        1 for k in targets if k in window_rank),
                    "hits": hits,
                    "gold_ranked": sum(1 for key in targets if key in window_rank),
                    "rule": dict(rule), "rule_gold": dict(rule_gold),
                    "gold": gold_rows,
                }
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


def bucket(rank):
    if rank is None:
        return "unreachable"
    if rank <= 10:
        return "1-10"
    if rank <= 20:
        return "11-20"
    if rank <= 50:
        return "21-50"
    if rank <= 100:
        return "51-100"
    return ">100"


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    g = [x for r in rows for x in r["gold"]]
    out = {"tasks": len(rows), "gold": len(g),
           "hits": {str(k): sum(r["hits"][str(k)] for r in rows) for k in KS}}
    out["hits_reproduce_153"] = out["hits"]["10"] == 153
    out["window_total"] = sum(r["n_window"] for r in rows)
    out["gold_in_window"] = sum(1 for x in g if x["in_window"])
    out["gold_not_in_window"] = sum(1 for x in g if not x["in_window"])
    out["gold_in_s1_10"] = sum(1 for x in g if x["in_s1_10"])
    out["gold_kind"] = dict(Counter(x["kind"] for x in g))
    out["gold_rank_bucket"] = dict(Counter(bucket(x["window_rank"]) for x in g))

    for key in ("bare_in_issue", "cls_in_issue", "path_in_issue", "basename_in_issue",
                "all_name_tokens_in_issue", "any_name_token_in_issue"):
        out[f"gold_{key}"] = sum(1 for x in g if x[key])

    out["gold_mention_by_bucket"] = {}
    for b in ("1-10", "11-20", "21-50", "51-100", ">100", "unreachable"):
        sel = [x for x in g if bucket(x["window_rank"]) == b]
        out["gold_mention_by_bucket"][b] = {
            "n": len(sel),
            "bare_in_issue": sum(1 for x in sel if x["bare_in_issue"]),
            "any_name_token_in_issue": sum(1 for x in sel if x["any_name_token_in_issue"]),
            "path_in_issue": sum(1 for x in sel if x["path_in_issue"]),
            "basename_in_issue": sum(1 for x in sel if x["basename_in_issue"]),
        }

    lengths = sorted(x["n_lines"] for x in g if x["n_lines"])
    if lengths:
        out["gold_n_lines"] = {"min": lengths[0], "p25": lengths[len(lengths) // 4],
                               "median": lengths[len(lengths) // 2],
                               "p75": lengths[3 * len(lengths) // 4],
                               "max": lengths[-1]}
    ifr = sorted(x["in_file_rank"] for x in g if x["in_file_rank"])
    if ifr:
        out["gold_in_file_rank"] = {"min": ifr[0], "median": ifr[len(ifr) // 2],
                                    "p75": ifr[3 * len(ifr) // 4], "max": ifr[-1],
                                    "eq1": sum(1 for v in ifr if v == 1)}

    rules = ("zero_overlap", "dunder", "one_line", "private",
             "pure_forward", "no_call_edge", "no_single_bind")
    out["rules"] = {}
    n_gold_window = sum(1 for x in g if x["in_window"])
    for name in rules:
        hit = sum((r["rule"].get(name) or 0) for r in rows)
        hurt = sum((r["rule_gold"].get(name) or 0) for r in rows)
        out["rules"][name] = {
            "hit": hit, "hit_pct_of_window": round(hit / max(1, out["window_total"]), 4),
            "gold_hurt": hurt,
            "gold_hurt_pct": round(hurt / max(1, n_gold_window), 4),
        }
    out["gold_in_window_rows"] = n_gold_window
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
