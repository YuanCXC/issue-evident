"""文件层 vs 函数层：文件层「骨架」= 每个窗口文件展开多少个函数名。

测量目标：
  1. 当前 PER_FILE=10 截掉了多少「文件已在短名单、函数名却不可点选」的 gold；
  2. 把 PER_FILE 放开，能换回多少，代价是多少 token；
  3. 与函数层骨架（S4_calls）的收益做同口径对比。

零模型调用：只算 token 与可点选 gold 数。
"""
import importlib.util
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

CAND_F_FILES = 15
TOK = 0.2321
NL = chr(10)


def bm25_slice(iid, terms, read_keys):
    """复刻 firstread 的候选构造 + BM25 排序，返回按文件分组的排好序的候选。

    与 shortlist() 唯一的区别：**不按 PER_FILE 截断**，好让调用方自己扫 PER_FILE。
    """
    P = P0.Pool(iid).build(terms)
    try:
        window = set(P.s0_paths[:CAND_F_FILES])
        cand = [f for f in P.functions
                if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
        if not cand:
            return {}
        cnts, lens = [], []
        for f in cand:
            rows = P.line_cache.get(f["path"])
            bt = P0.slice_tokens(rows, f["start"], f["end"]) if rows else []
            tk = P0.tokenize_text(f["qname"] or "") * 2 + bt
            cnts.append(Counter(tk))
            lens.append(max(1, len(tk)))
        bm = P0.BM25(cnts, lens)
        sc = bm.score_query(list(terms))
        order = sorted(range(len(cand)), key=lambda i: (-sc[i], i))
        byf = defaultdict(list)
        for r, i in enumerate(order):
            byf[cand[i]["path"]].append(cand[i])
        return dict(byf)
    finally:
        P.close()


def render(byf, per_file):
    """文件层渲染：路径 + (计数) + 该文件前 per_file 个函数名。"""
    out = []
    for p in sorted(byf):
        names = [f["qname"] for f in byf[p][:per_file]]
        out.append("%s (%d 个): %s" % (p, len(names), ", ".join(names)))
    return NL.join(out)


def main():
    ap_arg = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    cache = json.loads((ROOT / "runs/early-probes/009-mechanism-library/bodies-cache.json")
                       .read_text(encoding="utf-8"))
    gold = E.load_gold(P0.lite_ids())
    cache = cache[:ap_arg]
    print("样本 %d 题" % len(cache))

    PER = [10, 15, 20, 30, 60, 10 ** 6]
    agg = {p: {"tok": 0, "hit": 0, "den": 0, "task_hit": 0, "n_task": 0} for p in PER}

    for n, rec in enumerate(cache, 1):
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unseen = tgt - read
        if not unseen:
            continue
        try:
            terms, _ = P0.issue_terms(iid)
            byf = bm25_slice(iid, terms, read)
        except Exception as e:
            print("[跳过] %s: %s" % (iid, e))
            continue
        if not byf:
            continue
        for p in PER:
            txt = render(byf, p)
            pickable = {(f["path"], f["qname"]) for f in sum(byf.values(), [])}
            pickable = set()
            for path, fs in byf.items():
                for f in fs[:p]:
                    pickable.add((f["path"], f["qname"]))
            agg[p]["tok"] += int(len(txt) * TOK)
            agg[p]["hit"] += sum(1 for k in unseen if k in pickable)
            agg[p]["den"] += len(unseen)
            agg[p]["task_hit"] += 1 if any(k in pickable for k in unseen) else 0
            agg[p]["n_task"] += 1
        if n % 10 == 0:
            print("  %d/%d" % (n, len(cache)), flush=True)

    base = agg[10]
    print()
    print("%-14s %9s %10s %12s %12s %12s" % (
        "PER_FILE", "短名单token", "相对现状", "函数级可点选", "题级可点选", "相对现状"))
    print("-" * 78)
    for p in PER:
        d = agg[p]
        lbl = "不限" if p >= 10 ** 6 else str(p)
        print("%-14s %9d %9.1f%% %7d/%-5d %11.1f%% %11.1f%%" % (
            lbl, d["tok"], 100.0 * d["tok"] / max(1, base["tok"]),
            d["hit"], d["den"], 100.0 * d["hit"] / max(1, d["den"]),
            100.0 * d["task_hit"] / max(1, d["n_task"])))

    out = ROOT / "runs/early-probes/009-mechanism-library/20261111-per-file-sweep.json"
    out.write_text(json.dumps({"n_tasks": len(cache),
                               "rows": [{"per_file": ("inf" if p >= 10 ** 6 else p),
                                         **agg[p]} for p in PER]},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
