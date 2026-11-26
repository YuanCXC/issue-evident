"""127 证据保真度审计（零模型调用）。

用户 2026-11-26 指出 127 的三处设计问题，本脚本只做**只读量化**，不改动 127 的任何产物：

  ① B 臂把原始源码**整块替换**掉，条件与结果被提前展示的同时，`else`、前置赋值、
     调用参数与最终返回都可能不出现。审计目标：逐函数看两臂各自把哪些证据留在提示里。
  ② 全窗一次选 10 个本身会丢已有命中：历史 BM25 前 10 的 153 个窗内目标，两臂各保住多少。
  ③ 零事实题（10 题）两臂提示并不相同：事实存在但因每函数额度太小，一条都放不下，
     于是该函数的块只剩头部，**既没有源码也没有事实**。审计目标：这类「只剩头部」有多少。

口径（冻结，运行前定死）：
  · 窗口、预算、事实抽取全部复用 `2026-11-26-s3-conditional-outcome.py` 的函数，
    不另写一份规则，保证与 127 实跑同源。
  · 「证据可见」= 该语句 `ast.unparse` 后压空白，逐字出现在该函数块的正文行里。
    B 臂核事实文本，A 臂核源码行文本。
  · 只核 `else`（`If.orelse` 非空）与 `return` 两类；不做语义判断。

用法：
  python scripts/2026-11-26-s3-evidence-retention.py --limit 6
  python scripts/2026-11-26-s3-evidence-retention.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import statistics
import sys
import textwrap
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

BASE = ROOT / "scripts/2026-11-26-s3-conditional-outcome.py"
spec = importlib.util.spec_from_file_location("base127", BASE)
s127 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s127)

EXPERIMENT = "127-conditional-outcome-facts"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
RSS_LIMIT = 2400


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def feats(span):
    """返回 {'else': [...], 'return': [...]}，均为压空白后的语句文本。"""
    try:
        tree = ast.parse(textwrap.dedent(span))
    except SyntaxError:
        return None
    out = {"else": [], "return": []}
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and node.orelse:
            for st in node.orelse:
                t = s127._src(st)
                if t:
                    out["else"].append(" ".join(t.split()))
        elif isinstance(node, ast.Return):
            t = s127._src(node.value)
            if t:
                out["return"].append(" ".join(t.split()))
    return out


def audit_task(iid, prior, gold, w, terms, qset, text):
    meta, _c, bmf = w._p0.fn_index
    sc = bmf.score_query(terms)
    order = sorted(range(len(meta)),
                   key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
    fset = set(list(prior[iid]["s1_10"]) + list(prior[iid]["extra"]))
    win = [i for i in order
           if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
    plan = s127.plan_budgets(meta, win, w, text)
    budget = plan["per_func_tok"]
    row = {"iid": iid, "n_func": len(win), "per_func_tok": budget,
           "n_parsed": 0, "n_parse_fail": 0,
           "b_replaced": 0, "b_head_only": 0, "b_raw": 0,
           "with_else": 0, "else_in_head_only": 0,
           "else_visible_B": 0, "else_visible_A": 0,
           "with_return": 0, "return_in_head_only": 0,
           "return_visible_B": 0, "return_visible_A": 0,
           "facts_total": 0, "facts_dropped": 0,
           "a_lines": 0, "b_lines": 0}
    for i in win:
        mm = meta[i]
        span = w.read_lines(mm["path"], mm["start"], mm["end"]) or ""
        f = feats(span)
        if f is None:
            row["n_parse_fail"] += 1
            continue
        row["n_parsed"] += 1
        facts = s127.facts_for(span, mm["start"], qset)
        row["facts_total"] += len(facts)
        used, kept = 0, 0
        fact_rows = []
        for line_no, _kind, txt in facts:
            r = f"  @L{line_no} {txt}"
            t = s127.tok(r)
            if used + t > budget:
                break
            fact_rows.append(r)
            used += t
            kept += 1
        row["facts_dropped"] += len(facts) - kept
        if facts:
            if kept:
                row["b_replaced"] += 1
                btext = " ".join(" ".join(fact_rows).split())
            else:
                # 事实存在但一条也放不下：块里只有头部，没有源码也没有事实
                row["b_head_only"] += 1
                btext = ""
        else:
            row["b_raw"] += 1
            body, _u, _c2 = s127._raw_lines(meta, i, w, budget)
            btext = " ".join(" ".join(body).split())
        body_a, _ua, _ca = s127._raw_lines(meta, i, w, budget)
        atext = " ".join(" ".join(body_a).split())
        row["a_lines"] += len(body_a)
        row["b_lines"] += len(fact_rows) if facts else len(body_a)
        if f["else"]:
            row["with_else"] += 1
            if facts and not kept:
                row["else_in_head_only"] += 1
            if any(e in btext for e in f["else"]):
                row["else_visible_B"] += 1
            if any(e in atext for e in f["else"]):
                row["else_visible_A"] += 1
        if f["return"]:
            row["with_return"] += 1
            if facts and not kept:
                row["return_in_head_only"] += 1
            if any(e in btext for e in f["return"]):
                row["return_visible_B"] += 1
            if any(e in atext for e in f["return"]):
                row["return_visible_A"] += 1
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iids", default="")
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-evidence-audit"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in s127.SOURCE.open(encoding="utf-8") if l.strip()}
    gold = s127.E.load_gold(P0.lite_ids())
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [x for x in iids if x in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [x for x in iids if x not in done]

    print(f"stage=evidence-audit tasks={len(iids)} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    with rows_path.open("a", encoding="utf-8") as stream:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                terms, text = P0.issue_terms(iid)
                qset = set(terms)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                row = audit_task(iid, prior, gold, w, terms, qset, text)
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            peak = max(peak, memguard.rss_mb())
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 20 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB peak={peak:.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    keys = ("n_func", "n_parsed", "n_parse_fail", "b_replaced", "b_head_only", "b_raw",
            "with_else", "else_in_head_only", "else_visible_B", "else_visible_A",
            "with_return", "return_in_head_only", "return_visible_B", "return_visible_A",
            "facts_total", "facts_dropped", "a_lines", "b_lines")
    tot = {k: sum(r[k] for r in rows) for k in keys}
    tot["tasks"] = len(rows)
    tot["errors"] = errors
    tot["budget_p50"] = statistics.median([r["per_func_tok"] for r in rows]) if rows else 0
    tot["budget_min"] = min((r["per_func_tok"] for r in rows), default=0)
    tot["head_only_tasks"] = sum(1 for r in rows if r["b_head_only"])
    tot["elapsed_s"] = round(time.monotonic() - started, 1)
    tot["peak_rss_mb"] = round(peak, 1)
    (outdir / "summary.json").write_text(json.dumps(tot, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(tot, ensure_ascii=False, indent=1))
    print(f"done {outdir}")


if __name__ == "__main__":
    main()
