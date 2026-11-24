"""PER_FILE 对照：短名单每文件取几个函数，能收回多少被截断的 pool gold。

零调用、纯程序。**不修改任何正在运行的实验配置**（三臂已按 PER_FILE=10 发起）。
只回答一个登记为「下一轮运行前修订候选」的问题：把 PER_FILE 从 10 提到 15/20，
短名单能收回多少 gold、规模涨到多大。

用法：python scripts/2026-11-10-m8-perfile-probe.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

CAND_F_FILES = 15


def shortlist_n(P, terms, read_keys, per_file):
    """与 s2a3 驱动同一实现，只把 PER_FILE 参数化。"""
    window = set(P.s0_paths[:CAND_F_FILES])
    cand = [f for f in P.functions
            if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
    if not cand:
        return []
    cnts, lens = [], []
    for f in cand:
        tk = P0.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
        cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
    bm = P0.BM25(cnts, lens)
    sc = bm.score_query(list(terms))
    order = sorted(range(len(cand)), key=lambda i: (-sc[i], i))
    rank_all = {i: r for r, i in enumerate(order, 1)}
    byf = defaultdict(list)
    for i in order:
        byf[cand[i]["path"]].append((i, cand[i]))
    out = []
    for path in sorted(byf):
        for i, f in byf[path][:per_file]:
            out.append({"path": f["path"], "qname": f["qname"],
                        "bm25_rank_in_window": rank_all[i]})
    out.sort(key=lambda x: x["bm25_rank_in_window"])
    return out


def body_of(P, f):
    rows = P._file_lines(f["path"]) if hasattr(P, "_file_lines") else None
    return P0.slice_tokens(rows, f["start"], f["end"]) if rows else []


def main():
    fr = ROOT / "runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300/tasks.jsonl"
    recs = [json.loads(l) for l in fr.read_text(encoding="utf-8").splitlines() if l.strip()]
    recs = [r for r in recs if r.get("n_read") and r.get("shortlist")]
    gold = E.load_gold(P0.lite_ids())
    print("首轮记录可用于本探针的题数：%d" % len(recs))

    per_files = [10, 15, 20, 30]
    agg = {k: {"tasks": 0, "gold": 0, "size": 0, "n": 0, "b0": 0} for k in per_files}
    rows = []
    for r in recs:
        iid = r["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt:
            continue
        read = {tuple(k) for k in (r.get("read_keys") or [])}
        try:
            terms = P0.issue_terms(iid)[0]
            P = P0.Pool(iid); P.build(list(terms))
        except Exception as e:
            print("  [跳过] %s: %s" % (iid, e))
            continue
        window = set(P.s0_paths[:CAND_F_FILES])
        inwin = {k for k in tgt if k[0] in window} - read
        line = {"iid": iid, "n_inwin_gold": len(inwin)}
        for pf in per_files:
            sl = shortlist_n(P, terms, read, pf)
            slset = {(x["path"], x["qname"]) for x in sl}
            got = inwin & slset
            a = agg[pf]
            a["size"] += len(sl); a["n"] += 1
            a["gold"] += len(got)
            if got:
                a["tasks"] += 1
            top = sorted(sl, key=lambda x: x["bm25_rank_in_window"])[:4]
            a["b0"] += len({(x["path"], x["qname"]) for x in top} & inwin)
            line["pf%d_gold" % pf] = len(got)
            line["pf%d_size" % pf] = len(sl)
            line["pf%d_b0" % pf] = len({(x["path"], x["qname"]) for x in top} & inwin)
        rows.append(line)
        P.close()
        print("  %-32s inwin=%d %s"
              % (iid, len(inwin),
                 " ".join("pf%d=%d" % (pf, line["pf%d_gold" % pf]) for pf in per_files)),
              flush=True)

    print()
    print("== PER_FILE 对照（同一批题、同一首轮读集合，只改每文件取几个）==")
    hdr = "%-10s %-8s %-10s %-10s %-12s %-8s"
    print(hdr % ("PER_FILE", "题数", "gold覆盖", "相对10", "短名单均值", "BM25前4"))
    base = agg[10]
    for pf in per_files:
        a = agg[pf]
        print(hdr % (pf, a["tasks"], a["gold"],
                     "%.1f%%" % (100.0 * a["gold"] / max(1, base["gold"])),
                     "%.1f" % (a["size"] / max(1, a["n"])), a["b0"]))
    print()
    print("注：相对分母（%d）固定为 PER_FILE=10 的 gold 覆盖，故该行恒为 100.0%%。"
          % base["gold"])
    out = ROOT / "runs/early-probes/009-mechanism-library/perfile-probe.json"
    out.write_text(json.dumps({"agg": agg, "rows": rows}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print("->", out)


if __name__ == "__main__":
    main()