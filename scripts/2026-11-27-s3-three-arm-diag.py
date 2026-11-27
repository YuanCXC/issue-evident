"""131 三臂配对诊断：预检（零 Qwen 调用）。

用户 2026-11-27 拟定协议（原文见 experiments/131-evidence-vs-window/README.md）：
从原 299 题中固定抽 **24 道单目标且目标在窗内**的题，其中 16 道是 127 原始源码臂漏选的题、
8 道是已命中的题。每题构造 5 个候选（目标函数 + 4 个容易混淆的函数），目标身份只用于构造
和计分。三臂：

  A  5 个函数，沿用 127 当时展示的原始片段（同一 `per_func_tok`、同一取行规则）
  B  同样 5 个函数、同等源码预算，换成能区分行为的源码段
  C  B 的 5 个函数及源码逐字保留，再放回原 15 文件窗口

本脚本只做选题、候选构造、三臂提示组装与预算核对，**不调用任何模型**。
第 3 步的「核对者遮住 gold」与第 5 步的 72 次千问调用分别由后续两步执行。

抽样固定为 `random.Random(20261127).sample(排序后的 iid 列表, n)`。

用法：
  python scripts/2026-11-27-s3-three-arm-diag.py --stage precheck
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import random
import sqlite3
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


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S127 = _load("s131_127", "scripts/2026-11-26-s3-conditional-outcome.py")
m = S127.m
E = S127.E

EXPERIMENT = "131-evidence-vs-window"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
RUN127 = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts/20261126-arms/rows.jsonl"

# ---- 冻结参数
N_TASK = 24
N_MISS = 16
N_HIT = 8
N_CAND = 5
N_OUT = 1
SEED = 20261127
INPUT_CAP = S127.INPUT_CAP
SOURCE_TOTAL = S127.SOURCE_TOTAL
SIG_CHARS = S127.SIG_CHARS
RSS_LIMIT = S127.RSS_LIMIT
LINE_CHARS = 200

RANK_TEXT_1 = (
    "You are locating the Python function that must be edited to fix an issue. Below are the "
    "issue and a set of functions taken from the selected files. Every function carries an id, "
    "its repository path, its line span, its qualified name, its signature, and an excerpt of "
    "its source. The listing order carries no meaning. Read the issue and the functions, then "
    "choose the SINGLE function most likely to require edits for this issue. Choose only by id. "
    "Return one JSON object {\"functions\":[{\"id\":1}]}.\n"
)


def ts():
    from datetime import datetime as _dt
    return _dt.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def tok(text):
    return m.estimate(text) - 128


def build_prompt(text, blocks):
    return RANK_TEXT_1 + json.dumps({"issue": text, "functions": blocks},
                                    ensure_ascii=False)


# ------------------------------------------------------------------ 选题
def pick_tasks(rows127, gold, prior):
    """24 题：16 道 127 源码臂漏选 + 8 道已命中的单目标窗内题。"""
    miss, hit = [], []
    for iid in sorted(rows127):
        targets = [tuple(t) for t in (gold[iid].get("targets") or [])]
        if len(targets) != 1:
            continue
        files = set(list(prior[iid]["s1_10"]) + list(prior[iid]["extra"]))
        if targets[0][0] not in files:
            continue
        keys = {tuple(x) for x in rows127[iid]["arms"]["A"]["hit_keys"]}
        (hit if targets[0] in keys else miss).append(iid)
    rng = random.Random(SEED)
    chosen_miss = sorted(rng.sample(sorted(miss), N_MISS))
    chosen_hit = sorted(rng.sample(sorted(hit), N_HIT))
    return chosen_miss + chosen_hit, {"pool_miss": len(miss), "pool_hit": len(hit),
                                      "miss": chosen_miss, "hit": chosen_hit}


# ------------------------------------------------------------------ 候选
def confusables(meta, win, keys, target_key, n=4):
    """目标之外最容易混淆的 4 个窗口函数（冻结规则）。

    排序键：① 末段函数名与目标相同优先 ② 窗口内 BM25 名次靠前优先
            ③ path ④ qname。只用目标自身的名字，不读 gold 其它信息。
    """
    base = target_key[1].split(".")[-1]
    cand = [k for k in keys if k != target_key]
    by_key = {k: i for i, k in enumerate(keys)}
    cand.sort(key=lambda k: (0 if k[1].split(".")[-1] == base else 1,
                             by_key[k], k[0], k[1]))
    picked = cand[:n]
    picked.append(target_key)
    picked.sort(key=lambda k: (k[0], k[1]))
    return picked


# ------------------------------------------------------------------ B 的行为判别段
def behavior_rows(src, start):
    """[(绝对行号, 原文行)] —— B 臂的行池：行为骨架行（冻结，运行前定死）。

    行池 = ① `return` / `raise` 语句行 ② 任一 `if` 头行（含 `elif` / `else`）
           ③ 赋值与裸调用语句行。
    三者合并成一个池，交给预算按判别力挑选；池为空时退到函数体的非空行。
    第 1 行（`def` / 装饰器）不进池，头部已单独给出签名。
    """
    try:
        tree = ast.parse(textwrap.dedent(src))
    except SyntaxError:
        return []
    lines = src.splitlines()

    def ok(rel):
        return rel > 1 and 1 <= rel <= len(lines) and bool(lines[rel - 1].strip())

    pool = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Return, ast.Raise)):
            pool.add(node.lineno)
        elif isinstance(node, ast.If):
            pool.add(node.lineno)
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            pool.add(node.lineno)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            pool.add(node.lineno)
    picked = sorted(r for r in pool if ok(r))
    if not picked:
        picked = [r for r in range(2, len(lines) + 1) if ok(r)]
    return [(start + rel - 1, clip(lines[rel - 1].rstrip(), LINE_CHARS))
            for rel in picked]


def _fit(text, budget):
    """把一行裁到 budget 以内（按字符二分），保证渲染后不超过 budget。"""
    if budget <= 0:
        return None
    if tok("  @L1 " + text) <= budget:
        return text
    lo, hi, best = 0, len(text), None
    while lo <= hi:
        mid = (lo + hi) // 2
        if tok("  @L1 " + text[:mid]) <= budget:
            best = text[:mid]
            lo = mid + 1
        else:
            hi = mid - 1
    return best if best and best.strip() else None


def select_behavior_block(rows_by_func, allowances):
    """B 臂选行：**逐函数额度 = 该函数 A 臂实际用掉的源码 token**。

    判别力 = 该行文本在 5 个候选里出现的次数越少越强。
    排序：判别力（次数升序）→ 行号；逐行加入直到该函数额度用完，单行装不下就按字符裁。
    因此 B 每函数源码 token 恒 ≤ 该函数 A 臂实际值，两臂**源码预算逐函数对齐**。
    """
    freq = {}
    for rows in rows_by_func.values():
        for _ln, text in rows:
            t = " ".join(text.split())
            freq[t] = freq.get(t, 0) + 1
    kept, total = {}, 0
    for key, rows in rows_by_func.items():
        order = sorted(rows, key=lambda x: (freq[" ".join(x[1].split())], x[0]))
        block, used = [], 0
        for ln, text in order:
            room = allowances[key] - used
            if room <= 0:
                break
            body = _fit(text, room)
            if body is None:
                continue
            block.append((ln, body))
            used += tok("  @L%d %s" % (ln, body))
        block.sort()
        kept[key] = block
        total += used
    return kept, total


# ------------------------------------------------------------------ 主流程
def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    rows127 = {}
    for line in RUN127.open(encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            rows127[r["iid"]] = r
    iids, sel = pick_tasks(rows127, gold, prior)

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"stage=precheck tasks={len(iids)} miss={len(sel['miss'])} hit={len(sel['hit'])} "
          f"cand={N_CAND} model_calls=0", flush=True)
    started = time.monotonic()
    conn = sqlite3.connect(P0.DB, uri=True)
    rows, blind = [], []
    try:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                fset = set(list(r0["s1_10"]) + list(r0["extra"]))
                targets = [tuple(t) for t in (gold[iid].get("targets") or [])]
                target_key = targets[0]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                idx_of = {k: i for k, i in zip(keys, win)}
                rank = {k: p for p, k in enumerate(keys, 1)}
                budget = rows127[iid]["per_func_tok"]

                cand = confusables(meta, win, keys, target_key, N_CAND - 1)
                # A：127 当时展示的原始片段（同 per_func_tok、同取行规则）
                src_a, allowance = {}, {}
                for k in cand:
                    body, used_k, _cut = S127._raw_lines(meta, idx_of[k], w, budget)
                    src_a[k] = body
                    allowance[k] = used_k
                # 两臂都用「逐行 token 之和」计数，口径一致
                used_a = sum(allowance.values())
                # B：逐函数额度 = 该函数 A 臂实际用掉的 token
                rows_b = {}
                for k in cand:
                    mm = meta[idx_of[k]]
                    span = w.read_lines(k[0], mm["start"], mm["end"]) or ""
                    rows_b[k] = behavior_rows(span, mm["start"]) if span else []
                kept_b, used_b = select_behavior_block(rows_b, allowance)
                src_b = {k: [f"  @L{ln} {t}" for ln, t in kept_b[k]] for k in cand}
                # 提示层实际源码量（拼接后一次性估计），与预算层的逐行累加分开记
                tok_a_prompt = tok("\n".join("\n".join(v) for v in src_a.values()))
                tok_b_prompt = tok("\n".join("\n".join(v) for v in src_b.values()))

                def blocks(src_map, head_style=True):
                    out = []
                    for c, k in enumerate(cand, 1):
                        mm = meta[idx_of[k]]
                        first = (w.read_lines(k[0], mm["start"], mm["start"]) or "").strip()
                        head = (f"[{c}] {k[0]}:{mm['start']}-{mm['end']} {k[1]} :: "
                                f"{clip(first, SIG_CHARS)}")
                        out.append("\n".join([head] + src_map[k]))
                    return out

                blocks_a = blocks(src_a)
                blocks_b = blocks(src_b)
                prompt_a = build_prompt(text, blocks_a)
                prompt_b = build_prompt(text, blocks_b)

                # C：B 的 5 个函数与源码逐字保留，放回原 15 文件窗口
                heads = S127.heads_for(meta, win, w)
                pos = {k: p for p, k in enumerate(win, 1)}
                blocks_c, src_tok_c = [], 0
                for p, i in enumerate(win, 1):
                    k = keys[p - 1]
                    body = src_b[k] if k in src_b else \
                        S127._raw_lines(meta, i, w, budget)[0]
                    src_tok_c += tok("\n".join(body))
                    blocks_c.append("\n".join([heads[p - 1]] + body))
                prompt_c = build_prompt(text, blocks_c)

                row = {
                    "iid": iid, "tier": "miss" if iid in sel["miss"] else "hit",
                    "n_func": len(win), "per_func_tok": budget,
                    "target": list(target_key), "target_rank": rank[target_key],
                    "candidates": [list(k) for k in cand],
                    "target_pos": cand.index(target_key) + 1,
                    "a_src_tok": used_a, "b_src_tok": used_b,
                    "a_src_tok_prompt": tok_a_prompt, "b_src_tok_prompt": tok_b_prompt,
                    "a_lines": sum(len(v) for v in src_a.values()),
                    "b_lines": sum(len(v) for v in src_b.values()),
                    "b_rows_total": sum(len(v) for v in rows_b.values()),
                    "est_a": m.estimate(prompt_a), "est_b": m.estimate(prompt_b),
                    "est_c": m.estimate(prompt_c),
                    "c_src_tok": src_tok_c,
                    "over_cap": max(m.estimate(prompt_a), m.estimate(prompt_b),
                                    m.estimate(prompt_c)) > INPUT_CAP,
                    "b_est_le_a": m.estimate(prompt_b) <= m.estimate(prompt_a),
                }
                row["prompts"] = {"A": prompt_a, "B": prompt_b, "C": prompt_c}
                rows.append(row)

                # 核对者材料：只有 issue 与 B 的片段，没有 gold 身份
                blind.append({
                    "iid": iid,
                    "issue": text,
                    "functions": [
                        {"id": c, "path": k[0], "span": [meta[idx_of[k]]["start"],
                                                         meta[idx_of[k]]["end"]],
                         "qname": k[1],
                         "signature": clip((w.read_lines(k[0], meta[idx_of[k]]["start"],
                                                         meta[idx_of[k]]["start"]) or "").strip(),
                                           SIG_CHARS),
                         "evidence": src_b[k]}
                        for c, k in enumerate(cand, 1)],
                })
            except Exception as exc:  # noqa: BLE001
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 6 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)
    finally:
        conn.close()

    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    (outdir / "blind.json").write_text(json.dumps(blind, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    brief = [{k: v for k, v in r.items() if k != "prompts"} for r in rows]
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "seed": SEED, "tasks": len(rows), "n_miss": N_MISS, "n_hit": N_HIT,
        "pool": {"miss": sel["pool_miss"], "hit": sel["pool_hit"]},
        "chosen": {"miss": sel["miss"], "hit": sel["hit"]},
        "per_func_tok_median": sorted(r["per_func_tok"] for r in rows)[len(rows) // 2],
        "a_src_tok_total": sum(r["a_src_tok"] for r in rows),
        "b_src_tok_total": sum(r["b_src_tok"] for r in rows),
        "a_src_tok_prompt_total": sum(r["a_src_tok_prompt"] for r in rows),
        "b_src_tok_prompt_total": sum(r["b_src_tok_prompt"] for r in rows),
        "per_func_le_a": sum(1 for r in rows if r["b_src_tok"] <= r["a_src_tok"]),
        "a_lines_total": sum(r["a_lines"] for r in rows),
        "b_lines_total": sum(r["b_lines"] for r in rows),
        "b_rows_total": sum(r["b_rows_total"] for r in rows),
        "b_est_le_a": sum(1 for r in rows if r["b_est_le_a"]),
        "over_cap": sum(1 for r in rows if r["over_cap"]),
        "est": {"A": {"median": sorted(r["est_a"] for r in rows)[len(rows) // 2],
                      "max": max(r["est_a"] for r in rows)},
                "B": {"median": sorted(r["est_b"] for r in rows)[len(rows) // 2],
                      "max": max(r["est_b"] for r in rows)},
                "C": {"median": sorted(r["est_c"] for r in rows)[len(rows) // 2],
                      "max": max(r["est_c"] for r in rows)}},
        "target_rank": sorted(r["target_rank"] for r in rows),
        "elapsed_s": round(time.monotonic() - started, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    (outdir / "rows_brief.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in brief) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "chosen"},
                     ensure_ascii=False, indent=1))
    print(f"done {outdir}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck",))
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    if args.stage == "precheck":
        stage_precheck(args)


if __name__ == "__main__":
    main()
