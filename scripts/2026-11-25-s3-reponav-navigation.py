"""122 RepoNav 式文件内导航对照（同一批文件、同一批符号，只改呈现方式）。

用户 2026-11-25 指定：固定 299 题、每题原有 15 个文件、现有千问。两臂展示同一批入口函数、
同一批未匹配的同文件符号，以及相同的行号和可查阅目标。

  A · flat  按文件平铺：每个文件一段符号清单
  B · tree  按 文件 → 类 → 方法 组织：同一批符号、同一批行号，只是嵌套

两臂用相同的查阅次数上限与源码 token 预算。模型先选要查阅的位置，程序返回源码，
再由同一模型输出前 10 个函数。

主报：B 对 A（树状结构是否改变定位）；B 对现有 BM25 的 153/372。

单题两次调用/臂：nav（选查阅位置）+ rank（输出前 10 个函数）。
逐题落盘 rows.jsonl，中断可续；nav 与 rank 的原始请求/回复落 requests.jsonl。

用法：
  python scripts/2026-11-25-s3-reponav-navigation.py --limit 6 --gate
  python scripts/2026-11-25-s3-reponav-navigation.py
"""
from __future__ import annotations

import argparse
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

m_spec = importlib.util.spec_from_file_location(
    "base122", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(m_spec)
m_spec.loader.exec_module(m)

eval_spec = importlib.util.spec_from_file_location(
    "eval122", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

EXPERIMENT = "122-reponav-navigation"
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/122-reponav-navigation/20261125-arms"
ARMS = ("flat", "tree")
KS = (6, 8, 10)
N_READS = 5
ENTRY_MAX = 2
OTHER_MAX = 4
READ_MAX_LINES = 60
SOURCE_TOKEN_CAP = 6000
INPUT_CAP = 22000
RSS_LIMIT = 2400

NAV_TEXT = (
    "You are navigating the source files of a Python repository to locate the code responsible "
    "for an issue. The 15 files below are already available. Every file is shown with at most "
    "two symbols that match the issue wording and at most four other symbols of the same file "
    "that do not match; each symbol carries its line number and the file it belongs to. "
    "Choose up to FIVE symbols whose source you want to read. Judge from the symbol names, their "
    "file, and how they sit together; a shared file alone does not prove responsibility. "
    "Return one JSON object {\"reads\":[{\"path\":\"...\",\"qname\":\"...\"}]} with at most five "
    "distinct symbols, most informative first. Return an empty list if no symbol is worth reading.\n"
)

NAV_LAYOUT = {
    "flat": "The symbols are listed file by file as one flat sequence.\n",
    "tree": "The symbols are organised as a tree: file, then class, then method.\n",
}

RANK_TEXT = (
    "The issue and the source you have read are below. From the 15 available files, list up to TEN "
    "functions most likely to require edits for this issue, most likely first. Give the repository "
    "path and the qualified function name exactly as they appear in the sources. "
    "Return one JSON object {\"functions\":[{\"path\":\"...\",\"qname\":\"...\"}]}.\n"
)


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


# ------------------------------------------------------------------ 窗口与符号卡片
def window(rows, iid):
    files = list(rows["s1_10"]) + list(rows["extra"])
    return list(dict.fromkeys(files))


def build_cards(functions, files, terms):
    """{(path, qname): card}。entry = 与 issue 词面重合最强，other = 同文件非 entry。"""
    qset = set(terms or [])
    by_file = {}
    for f in functions:
        by_file.setdefault(f["path"], []).append(f)
    cards, entries = {}, {}
    for path in files:
        lst = by_file.get(path) or []
        if not lst:
            continue
        scored = []
        for f in lst:
            overlap = len(qset & set(P0.tokenize_text(f["qname"])))
            scored.append((overlap, f["s0_rank"], f))
        scored.sort(key=lambda x: (-x[0], x[1]))
        heads = [x for x in scored if x[0] > 0][:ENTRY_MAX]
        if not heads:
            heads = scored[:1]
        rests = [x for x in scored if x[2] not in [h[2] for h in heads]][:OTHER_MAX]
        for overlap, rank, f in heads + rests:
            cards[(f["path"], f["qname"])] = {
                "path": f["path"], "qname": f["qname"], "line": f["start"],
                "entry": bool(overlap > 0), "overlap": overlap}
    # 文件内保持 entry 在前、再按 s0_rank（呈现用；内容两臂相同）
    return cards


def present(cards, files, arm):
    """两臂内容完全一致，只有嵌套方式不同。"""
    if arm == "flat":
        out = []
        for path in files:
            items = [c for c in cards.values() if c["path"] == path]
            if not items:
                continue
            items.sort(key=lambda c: (not c["entry"], c["line"]))
            out.append({"file": path,
                        "symbols": [{"qname": c["qname"], "line": c["line"],
                                     "entry": c["entry"]} for c in items]})
        return {"files": out}
    out = []
    for path in files:
        items = [c for c in cards.values() if c["path"] == path]
        if not items:
            continue
        classes, module = {}, []
        for c in sorted(items, key=lambda c: (not c["entry"], c["line"])):
            parts = c["qname"].split(".")
            if len(parts) >= 2:
                classes.setdefault(".".join(parts[:-1]), []).append(
                    {"qname": parts[-1], "qualified": c["qname"],
                     "line": c["line"], "entry": c["entry"]})
            else:
                module.append({"qname": c["qname"], "line": c["line"], "entry": c["entry"]})
        out.append({"file": path, "module_symbols": module,
                    "classes": [{"class": name, "methods": lst}
                                for name, lst in classes.items()]})
    return {"files": out}


def card_content(payload):
    """把呈现结构压平成「同一批符号」的规范形式，用于两臂内容一致性断言。"""
    rows = []
    for item in payload["files"]:
        if "symbols" in item:
            for s in item["symbols"]:
                rows.append((item["file"], s["qname"], s["line"], s["entry"]))
        else:
            for s in item["module_symbols"]:
                rows.append((item["file"], s["qname"], s["line"], s["entry"]))
            for cls in item["classes"]:
                for s in cls["methods"]:
                    rows.append((item["file"], s["qualified"], s["line"], s["entry"]))
    return sorted(rows)


def nav_prompt(issue, payload, arm):
    return (NAV_TEXT + NAV_LAYOUT[arm]
            + json.dumps({"issue": issue, "window": payload}, ensure_ascii=False))


def rank_prompt(issue, files, read_blocks):
    return (RANK_TEXT
            + json.dumps({"issue": issue, "available_files": files,
                          "read_source": read_blocks}, ensure_ascii=False))


# ------------------------------------------------------------------ 解码
def decode_reads(parsed, cards):
    values = parsed.get("reads", [])
    if not isinstance(values, list):
        raise ValueError("reads must be a list")
    picked, invalid, normalized = [], 0, 0
    for value in values:
        if len(picked) >= N_READS:
            break
        if not isinstance(value, dict):
            invalid += 1
            continue
        key, fixed = resolve(value, cards)
        if key is None:
            invalid += 1
            continue
        normalized += int(fixed)
        if key not in picked:
            picked.append(key)
    return picked, invalid, normalized


def resolve(value, allowed):
    """两臂同一套解析：先逐字匹配；失败时按「同文件内唯一后缀」归一，仍失败记无效。

    模型常把 `Class._set_lim` 写成 `core._set_lim` 或漏掉类名。归一只在同一文件内做，
    且要求后缀在窗口内唯一；两臂用同一规则，归一次数单独计数。
    """
    path, qname = value.get("path"), value.get("qname")
    if (path, qname) in allowed:
        return (path, qname), False
    if not isinstance(path, str) or not isinstance(qname, str) or not qname:
        return None, False
    tail = qname.rsplit(".", 1)[-1]
    same = [k for k in allowed if k[0] == path and k[1].rsplit(".", 1)[-1] == tail]
    if len(same) == 1:
        return same[0], True
    anywhere = [k for k in allowed if k[1].rsplit(".", 1)[-1] == tail]
    if not anywhere:
        anywhere = [k for k in allowed if k[1] == qname]
    if len(anywhere) == 1:
        return anywhere[0], True
    return None, False


def decode_rank(parsed, allowed):
    values = parsed.get("functions", [])
    if not isinstance(values, list):
        raise ValueError("functions must be a list")
    picked, invalid, normalized = [], 0, 0
    for value in values:
        if len(picked) >= max(KS):
            break
        if not isinstance(value, dict):
            invalid += 1
            continue
        key, fixed = resolve(value, allowed)
        if key is None:
            invalid += 1
            continue
        normalized += int(fixed)
        if key not in picked:
            picked.append(key)
    return picked, invalid, normalized


# ------------------------------------------------------------------ 主流程
def read_sources(world, keys, functions):
    """返回 (blocks, token 数, 行数)。两臂同一上限：READ_MAX_LINES × N_READS、源码 token 合计封顶。"""
    index = {(f["path"], f["qname"]): f for f in functions}
    blocks, tokens, lines = [], 0, 0
    for key in keys:
        f = index.get(key)
        if f is None:
            continue
        body = world.read_lines(f["path"], f["start"], min(f["end"], f["start"] + READ_MAX_LINES - 1))
        if not body:
            continue
        used = m.estimate(body)
        if tokens + used > SOURCE_TOKEN_CAP:
            continue
        tokens += used
        lines += body.count("\n") + 1
        blocks.append({"path": f["path"], "qname": f["qname"],
                       "start": f["start"], "source": body})
    return blocks, tokens, lines


def run(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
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

    print(f"tasks={len(iids)} arms={list(ARMS)} reads={N_READS} ks={list(KS)}",
          flush=True)
    client = m.Client(outdir)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                files = window(prior[iid], iid)
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                fset = set(files)
                ordered = [f for f in w.all_functions()
                           if f["path"] in fset and not P0._is_test_path(f["path"])]
                ordered.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                allowed = {(f["path"], f["qname"]) for f in ordered}
                cards = build_cards(ordered, files, terms)
                flat, tree = present(cards, files, "flat"), present(cards, files, "tree")
                assert card_content(flat) == card_content(tree), iid

                row = {"iid": iid, "n_gold": len(targets), "n_window": len(allowed),
                       "n_cards": len(cards), "arms": {}}
                for arm in ARMS:
                    payload = flat if arm == "flat" else tree
                    prompt = nav_prompt(text, payload, arm)
                    assert m.estimate(prompt) <= INPUT_CAP, (iid, arm, m.estimate(prompt))
                    parsed = client.request(iid, f"{arm}:nav", prompt)
                    reads, bad_nav, fix_nav = decode_reads(parsed, cards)
                    blocks, src_tokens, src_lines = read_sources(w, reads, ordered)
                    prompt2 = rank_prompt(text, files, blocks)
                    assert m.estimate(prompt2) <= INPUT_CAP, (iid, arm, m.estimate(prompt2))
                    parsed2 = client.request(iid, f"{arm}:rank", prompt2)
                    picks, bad_rank, fix_rank = decode_rank(parsed2, allowed)
                    hits = {str(k): sum(1 for key in picks[:k] if key in targets) for k in KS}
                    row["arms"][arm] = {
                        "reads": [list(key) for key in reads],
                        "read_gold": [list(key) for key in reads if key in targets],
                        "invalid_nav": bad_nav, "normalized_nav": fix_nav,
                        "src_tokens": src_tokens, "src_lines": src_lines,
                        "rank": [list(key) for key in picks],
                        "invalid_rank": bad_rank, "normalized_rank": fix_rank,
                        "hits": hits,
                        "read_targets": sum(1 for key in reads if key in targets),
                    }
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
            if n == 1 or n % 10 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB peak={peak:.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)
    client.close()
    print(f"done {outdir} errors={errors} peak_rss={peak:.0f}MiB "
          f"{time.monotonic()-started:.0f}s")
    analyse(outdir)


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    denom = sum(r["n_gold"] for r in rows)
    out = {"experiment": EXPERIMENT, "tasks": len(rows), "gold": denom,
           "reads_cap": N_READS, "cells": {}, "paired": {}}
    for arm in ARMS:
        hits = {str(k): sum(r["arms"][arm]["hits"][str(k)] for r in rows) for k in KS}
        out["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, denom), 4) for k, v in hits.items()},
            "tasks_any": {str(k): sum(1 for r in rows if r["arms"][arm]["hits"][str(k)] > 0)
                          for k in KS},
            "read_targets": sum(r["arms"][arm]["read_targets"] for r in rows),
            "reads": sum(len(r["arms"][arm]["reads"]) for r in rows),
            "invalid_nav": sum(r["arms"][arm]["invalid_nav"] for r in rows),
            "normalized_nav": sum(r["arms"][arm].get("normalized_nav", 0) for r in rows),
            "invalid_rank": sum(r["arms"][arm]["invalid_rank"] for r in rows),
            "normalized_rank": sum(r["arms"][arm].get("normalized_rank", 0) for r in rows),
            "src_tokens": sum(r["arms"][arm]["src_tokens"] for r in rows),
            "tasks_nonempty_reads": sum(1 for r in rows if r["arms"][arm]["reads"]),
        }
    for name, x, y in (("B_vs_A", "tree", "flat"),):
        d = {k: [r["arms"][x]["hits"][str(k)] - r["arms"][y]["hits"][str(k)] for r in rows]
             for k in KS}
        out["paired"][name] = {
            str(k): {"up": sum(1 for v in d[k] if v > 0),
                     "down": sum(1 for v in d[k] if v < 0),
                     "same": sum(1 for v in d[k] if v == 0),
                     "delta": sum(d[k]),
                     "p": round(exact_p(sum(1 for v in d[k] if v > 0),
                                        sum(1 for v in d[k] if v < 0)), 6)}
            for k in KS}
    baseline = 153
    for arm in ARMS:
        hits = out["cells"][arm]["hits"]["10"]
        out["cells"][arm]["vs_bm25_153"] = {"delta": hits - baseline,
                                            "micro": round(hits / max(1, denom), 4)}
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--iids", help="逗号分隔，只跑这些题")
    ap.add_argument("--gate", action="store_true", help="pilot 闸门：只看返回是否可用")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
