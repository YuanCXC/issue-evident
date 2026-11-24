
"""B2 通路的上界测量：**未读 gold 到底能不能被已读函数的源码线索「够到」**。

上一轮（b2-arms-v2）测的是「用 body 标识符重算 BM25 后 top-8 能抓多少」，
那是**排序结果**；本脚本测**可达性上界**——完全不管排序，只看 relation 是否成立。

四条关系（逐条可复核）：
  R_file   未读 gold 与某个已读函数**同文件**
  R_name   未读 gold 的**函数名**出现在某个已读函数体里（调用/引用）
  R_body   未读 gold 的函数体里出现某个**已读函数体里也未出现在 issue 中的稀有标识符**
  R_import 未读 gold 与某个已读函数同**父类**（containment）

若 R_name 上界很高而实抓只有 2/79，说明是排序问题；若上界本身很低，说明通路信息饥饿。
"""
from __future__ import annotations
import json, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []


def parent_of(qn):
    return qn.rsplit(".", 1)[0] if "." in qn else ""


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    tot = 0
    reach = Counter()
    per_task = []
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt or not read:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_files = {f["path"] for f in read_funcs}
        read_parents = {parent_of(f["qname"]) for f in read_funcs} - {""}
        read_bodies = Counter()
        for f in read_funcs:
            read_bodies.update(body_of(P, f))
        read_iss = set(terms)
        rare = {t for t in read_bodies if t not in read_iss and IDENT.match(t) and len(t) >= 4}
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}

        n_miss = 0
        for (path, qn) in sorted(tgt - read_keys):
            n_miss += 1
            tot += 1
            hit_any = False
            if path in read_files:
                reach["R_file"] += 1; hit_any = True
            if qn in read_bodies:
                reach["R_name"] += 1; hit_any = True
            if parent_of(qn) and parent_of(qn) in read_parents:
                reach["R_import"] += 1; hit_any = True
            tgt_f = [f for f in P.functions if f["path"] == path and f["qname"] == qn]
            if tgt_f:
                tb = set(body_of(P, tgt_f[0])) & rare
                if tb:
                    reach["R_body"] += 1; hit_any = True
            if hit_any:
                reach["ANY"] += 1
        per_task.append({"iid": iid, "n_missed": n_miss})
        P.close()

    print("missed gold total:", tot)
    for k in ("R_file", "R_name", "R_import", "R_body", "ANY"):
        print("  %-9s %3d / %3d = %5.1f%%" % (k, reach[k], tot, 100 * reach[k] / max(1, tot)))
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1600-b2-reach"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(json.dumps(
        {"n_missed_gold": tot, "reach": dict(reach), "per_task": per_task},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)


main()
