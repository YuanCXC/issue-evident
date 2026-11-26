"""128 条件与结果「对应关系」本身的可分离测量（零调用预检）。

用户 2026-11-27 指出 127 的三处设计问题（原话见
`experiments/128-conditional-binding-ablation/README.md` 第 2 节），本实验只做一件事：
在**同一批函数、同一输入上限、同一每函数额度**下，把「条件与结果的对应关系」单独拆出来。

三臂逐条共享函数 ID、路径、行跨、限定名、签名、呈现顺序、每函数额度，只有内容块形态不同：

  · `A`  原始源码，从函数第 2 行起逐行填到额度上限（= 127 A，重建后按 sha256 核对）
  · `B`  带行号的「条件 → 结果」事实，抽不出事实时退回原始片段（= 127 B，同样核对）
  · `C1` 先放事实，**剩余额度继续填原始源码**：条件与结果之外，把 `else`、前置赋值、
         调用参数、最终返回按原顺序补回
  · `C2` 事实的**去绑定**对照：内容与 `B` 逐条相同、条数相同，但去掉行号与箭头，
         条件与结果分成两段、两段排序不同，使「哪条结果属于哪条条件」不再可配对

`A` / `B` 的提示若与 127 实跑逐条 sha256 相同，则该臂直接复用 127 的回复，只新发 `C1` / `C2`。
本轮只做零调用预检：两臂 ID 是否一致、额度是否可比、`C1` 补回了多少 `else` / `return`、
`C2` 的 token 是否不高于 `B`。**预检不发任何模型请求。**

用法：
  python scripts/2026-11-27-s3-binding-ablation.py --stage precheck --limit 6
  python scripts/2026-11-27-s3-binding-ablation.py --stage precheck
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
from hashlib import sha256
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

EXPERIMENT = "128-conditional-binding-ablation"
PREV = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
ARMS = ("A", "B", "C1", "C2")
RSS_LIMIT = 2400
INPUT_CAP = s127.INPUT_CAP
SOURCE_TOTAL = s127.SOURCE_TOTAL
N_OUT = s127.N_OUT


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


# ------------------------------------------------------------------ 语句特征
def feats(span):
    """函数里出现的 `else` 分支语句与 `return` 表达式，压空白后的文本。"""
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


# ------------------------------------------------------------------ 渲染
def _raw_fill(meta, i, world, budget, used=0, start_off=1, order=None):
    """在已有 used 额度上继续填原始源码。

    `order=None` 时与 s127._raw_lines 完全一致（从函数第 `start_off` 行起逐行）。
    给定 `order`（行号列表）时按该顺序取行，用于「先补事实没覆盖到的语句」。
    """
    mm = meta[i]
    block, used_now, truncated = [], used, False
    seq = order if order is not None else range(mm["start"] + start_off, mm["end"] + 1)
    for line_no in seq:
        text = world.read_lines(mm["path"], line_no, line_no) or ""
        if not text.strip():
            continue
        t = s127.tok("  " + text.rstrip())
        if used_now + t > budget and used_now > used:
            truncated = True
            break
        block.append("  " + text.rstrip())
        used_now += t
    return block, used_now, truncated


def _gap_lines(span, start, facts):
    """事实没覆盖到的语句行，按「else 分支 → 末尾返回 → 其余」排序。

    只用源码本身与已抽到的事实行号，不读 gold、不看 issue。
    """
    try:
        tree = ast.parse(textwrap.dedent(span))
    except SyntaxError:
        return []
    covered = {ln for ln, _k, _t in facts}
    prio = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and node.orelse:
            for st in node.orelse:
                for ln in range(st.lineno, (st.end_lineno or st.lineno) + 1):
                    if start + ln - 1 not in covered:
                        prio.append((0, start + ln - 1))
    returns = [n for n in ast.walk(tree) if isinstance(n, ast.Return)]
    if returns:
        last = max(returns, key=lambda n: n.lineno)
        for ln in range(last.lineno, (last.end_lineno or last.lineno) + 1):
            if start + ln - 1 not in covered:
                prio.append((1, start + ln - 1))
    seen, out = set(), []
    for _p, ln in sorted(prio):
        if ln in seen:
            continue
        seen.add(ln)
        out.append(ln)
    rest = [start + d for d in range(len(span.splitlines()))
            if (start + d) not in covered and (start + d) not in seen]
    return out + rest


def render(meta, win, world, qset, budget, arm, heads):
    """返回 (blocks, stats)。头部四臂逐条相同。"""
    lines = []
    stats = {"facts": 0, "kept": 0, "raw": 0, "head_only": 0, "src_tok": 0,
             "truncated": 0, "n_else": 0, "n_return": 0,
             "else_vis": 0, "return_vis": 0}
    for n, i in enumerate(win, 1):
        mm = meta[i]
        block = [heads[n - 1]]
        span = (world.read_lines(mm["path"], mm["start"], mm["end"]) or "")
        f = feats(span) if span else None
        facts = s127.facts_for(span, mm["start"], qset) if span else []
        stats["facts"] += len(facts)
        if f is not None:
            stats["n_else"] += int(bool(f["else"]))
            stats["n_return"] += int(bool(f["return"]))
        # 先按 B 的规则算出能放进额度的前若干条事实。
        kept, used = [], 0
        for line_no, _kind, text in facts:
            t = s127.tok(f"  @L{line_no} {text}")
            if used + t > budget:
                break
            kept.append((line_no, text))
            used += t
        stats["kept"] += len(kept)

        if arm == "A" or (arm == "B" and not facts) or (arm in ("C1", "C2") and not kept):
            # A 臂；或 B / C1 / C2 在该函数上落到原始片段（B 无事实，C1 / C2 一条也放不下）。
            body, used, cut = _raw_fill(meta, i, world, budget)
            block += body
            stats["raw"] += int(bool(body))
            stats["src_tok"] += used
            stats["truncated"] += int(cut)
        elif arm == "B":
            block += [f"  @L{ln} {tx}" for ln, tx in kept]
            stats["src_tok"] += used
        elif arm == "C2":
            # 去绑定：去掉行号与箭头，条件段与结果段分成两段、两段排序不同，
            # 使「哪条结果属于哪条条件」不再可配对。条数与 B 相同。
            conds, results = [], []
            for _ln, tx in kept:
                head, _, tail = tx.partition(" -> ")
                conds.append(head)
                if tail:
                    results.append(tail)
            rows_c = [f"  cond: {x}" for x in conds]
            rows_r = [f"  then: {x}" for x in reversed(results)]
            # 两段都受同一每函数额度约束，超出就整条舍弃，保证与 B 同额度。
            c2, u2 = [], 0
            for r_ in rows_c + rows_r:
                t = s127.tok(r_)
                if u2 + t > budget:
                    break
                c2.append(r_)
                u2 += t
            block += c2
            stats["src_tok"] += u2
        else:  # C1：事实之后，用原始源码补回事实没覆盖到的语句
            block += [f"  @L{ln} {tx}" for ln, tx in kept]
            order = _gap_lines(span, mm["start"], facts)
            body, used2, cut = _raw_fill(meta, i, world, budget, used=used, order=order)
            block += body
            stats["raw"] += int(bool(body))
            stats["src_tok"] += used2
            stats["truncated"] += int(cut)
        if arm == "B" and facts and not kept:
            # B 保持 127 实跑形态（事实一条都放不下时只剩头部），单独记数，不改它。
            stats["head_only"] += 1
        bodytext = " ".join(" ".join(block[1:]).split())
        if f is not None:
            if f["else"] and any(e in bodytext for e in f["else"]):
                stats["else_vis"] += 1
            if f["return"] and any(e in bodytext for e in f["return"]):
                stats["return_vis"] += 1
        lines.append("\n".join(block))
    return lines, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=["precheck"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iids", default="")
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "precheck.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in s127.SOURCE.open(encoding="utf-8") if l.strip()}
    prev = {}
    for line in (PREV / "20261126-arms/requests.jsonl").open(encoding="utf-8"):
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("status") == "ok":
            prev[(ev["iid"], ev["stage"])] = ev["prompt_sha256"]
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [x for x in iids if x in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [x for x in iids if x not in done]

    print(f"stage=precheck tasks={len(iids)} arms={list(ARMS)} cap={INPUT_CAP} "
          f"source_total={SOURCE_TOTAL} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    with rows_path.open("a", encoding="utf-8") as stream:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                fset = set(list(r0["s1_10"]) + list(r0["extra"]))
                terms, text = P0.issue_terms(iid)
                qset = set(terms)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                plan = s127.plan_budgets(meta, win, w, text)
                budget = plan["per_func_tok"]
                row = {"iid": iid, "n_func": len(win), "per_func_tok": budget,
                       "infeasible": plan["infeasible"], "arms": {}}
                heads = plan["heads"]
                ids_ref = [b.split("\n")[0] for b in heads]
                for arm in ARMS:
                    blocks, st = render(meta, win, w, qset, budget, arm, heads)
                    prompt = s127.build_prompt(text, blocks)
                    digest = sha256(prompt.encode("utf-8")).hexdigest()
                    row["arms"][arm] = {
                        "estimate": s127.m.estimate(prompt),
                        "sha256": digest,
                        "ids_identical": [b.split("\n")[0] for b in blocks] == ids_ref,
                        "src_tok": st["src_tok"], "facts": st["facts"],
                        "kept": st["kept"], "raw": st["raw"],
                        "head_only": st["head_only"],
                        "n_else": st["n_else"], "else_vis": st["else_vis"],
                        "n_return": st["n_return"], "return_vis": st["return_vis"],
                    }
                row["match_127_A"] = row["arms"]["A"]["sha256"] == prev.get((iid, "A"))
                row["match_127_B"] = row["arms"]["B"]["sha256"] == prev.get((iid, "B"))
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
    tot = {"tasks": len(rows), "errors": errors,
           "match_127_A": sum(r["match_127_A"] for r in rows),
           "match_127_B": sum(r["match_127_B"] for r in rows),
           "over_cap": {a: sum(1 for r in rows
                              if r["arms"][a]["estimate"] > INPUT_CAP) for a in ARMS},
           "infeasible": sum(r["infeasible"] for r in rows),
           "ids_identical": {a: sum(r["arms"][a]["ids_identical"] for r in rows)
                             for a in ARMS},
           "est_p50": {a: statistics.median([r["arms"][a]["estimate"] for r in rows])
                       for a in ARMS},
           "est_max": {a: max(r["arms"][a]["estimate"] for r in rows) for a in ARMS},
           "per_func_tok_p50": statistics.median([r["per_func_tok"] for r in rows]),
           "per_func_tok_min": min(r["per_func_tok"] for r in rows),
           "n_func_p50": statistics.median([r["n_func"] for r in rows]),
           "elapsed_s": round(time.monotonic() - started, 1),
           "peak_rss_mb": round(peak, 1)}
    for key in ("facts", "kept", "raw", "head_only", "src_tok",
                "n_else", "else_vis", "n_return", "return_vis"):
        tot[key] = {a: sum(r["arms"][a][key] for r in rows) for a in ARMS}
    (outdir / "summary.json").write_text(json.dumps(tot, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(tot, ensure_ascii=False, indent=1))
    print(f"done {outdir}")


if __name__ == "__main__":
    main()
