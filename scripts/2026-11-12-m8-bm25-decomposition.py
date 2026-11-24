# -*- coding: utf-8 -*-
"""检查一：BM25 得分贡献分解（不调参数、不改生产）。

## 为什么必须先做这个

上一轮我报「gold 词覆盖 0.247 < top1 0.508，且 top1 token 5.3 倍」，
据此推断「长度偏置」是根因。这个推断有两个漏洞：

  1. top1 是**算法挑出来的**，它当然匹配更多词。这是预期现象，不是偏置证据。
  2. 我比较的是覆盖率与文件长度，**没有看 BM25 分数本身怎么构成**。

本脚本做**精确可加的分数分解**，不靠推断。

## 分解方式（代数恒等，不是近似）

BM25 单词贡献：

    c_t = idf_t * tf*(k1+1) / (tf + k1*(1 - b + b*L/avgdl))

定义三层：

    L_bin = sum_{t 命中} idf_t                        # 纯词集：命中哪些词、多稀有
    L_tf  = score(b=0) - L_bin                        # 词频饱和带来的增益
    L_len = score(b)   - score(b=0)                   # 长度归一化带来的增减

因为 b=0 时分母 = tf+k1，所以

    score(b) = L_bin + L_tf + L_len                   # **精确等于**

三个分量都可正可负（L_len 对短文件为正、长文件为负），且逐题可加。

## 要回答的问题

   Q1 gold 与 top1 的分数差，有多少来自 L_bin、多少来自 L_tf、多少来自 L_len？
   Q2 若把 b 从 0.75 改到 0.5 / 1.0，gold 与 top1 的分数差怎么变？方向如何？
   Q3 gold 独占的那些词，IDF 到底多高？（直接检验「2 个独占词是强特征」这句话）
   Q4 长度偏置的净效应：把所有文件长度置为相同（avgdl 相等时的极限）会怎样？

只读 data/，gold 只用于分组，不参与任何打分。
"""
import sys, json, math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

WINDOW = 15
RUN = ROOT / "runs/early-probes/009-mechanism-library/20261112T1620-bm25-decomposition"

K1 = 1.2


def tf_component(tf, L, avgdl, b, k1=K1):
    denom = tf + k1 * (1 - b + b * L / avgdl)
    return tf * (k1 + 1) / denom


def decompose(bm, counters, lengths, doc_i, q_terms):
    """对单个文档做三层分解。返回 dict。"""
    avgdl = bm.avgdl
    L = lengths[doc_i]
    cnt = counters[doc_i]
    qset = set(q_terms)
    matched = [t for t in qset if t in bm.postings and t in cnt]

    l_bin = l_tf = l_len = 0.0
    per_term = []
    for t in matched:
        tf = cnt[t]
        idf = bm.idf[t]
        idf_part = idf
        comp_b0 = tf_component(tf, L, avgdl, 0.0)
        comp_b = tf_component(tf, L, avgdl, 0.75)
        l_bin += idf_part
        l_tf += idf * (comp_b0 - 1.0)
        l_len += idf * (comp_b - comp_b0)
        per_term.append({
            "term": t, "idf": round(idf, 6), "tf": tf,
            "bin": round(idf_part, 4),
            "tf_gain": round(idf * (comp_b0 - 1.0), 4),
            "len_adj": round(idf * (comp_b - comp_b0), 4),
            "contrib": round(idf * comp_b, 4),
        })
    per_term.sort(key=lambda x: -x["contrib"])
    return {"L": L, "n_matched": len(matched),
            "L_bin": l_bin, "L_tf": l_tf, "L_len": l_len,
            "score": l_bin + l_tf + l_len, "per_term": per_term}


def rank_with_b(p0, terms, b):
    """用指定 b 重算文件序，返回 {path: rank}。不碰生产代码。"""
    bm = P0.BM25(p0.counters, p0.lengths, b=b)
    s = bm.score_query(terms)
    order = sorted(range(len(p0.paths)), key=lambda i: (-s[i], i))
    return {p0.paths[i]: r for r, i in enumerate(order, 1)}, s


def main():
    gold = E.load_gold(P0.lite_ids())
    d = json.load(open(ROOT / "runs/early-probes/009-mechanism-library/"
                       "20261112T1540-miss-file-diagnosis/summary.json",
                       encoding="utf-8"))
    outside = [r["iid"] for r in d["outside"]]
    print("窗口外题数:", len(outside))

    rows = []
    for iid in outside:
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid, query_mode="single")
        w.build(terms, q_text=text)
        p0 = w._p0
        bm = p0._bm1
        qset = set(terms)

        gpath = None
        for x in gold[iid]["gold_files"]:
            if x in p0.s0_rank_of:
                gpath = x if gpath is None else (
                    x if p0.s0_rank_of[x] < p0.s0_rank_of[gpath] else gpath)
        if gpath is None:
            w.close(); continue
        top1 = p0.s0_paths[0]
        gi, ti = p0.paths.index(gpath), p0.paths.index(top1)

        dg = decompose(bm, p0.counters, p0.lengths, gi, terms)
        dt = decompose(bm, p0.counters, p0.lengths, ti, terms)

        # Q2：改 b 后 gold 的名次
        rank_at = {}
        for b in (0.0, 0.5, 0.75, 1.0):
            rm, _s = rank_with_b(p0, terms, b)
            rank_at[str(b)] = rm.get(gpath)

        # Q3：gold 独占词的 IDF
        gt = {x["term"] for x in dg["per_term"]}
        tt = {x["term"] for x in dt["per_term"]}
        g_only = gt - tt
        idf_of = {t: bm.idf[t] for t in g_only}
        t_only = tt - gt

        rows.append({
            "iid": iid, "s0_rank": p0.s0_rank_of[gpath],
            "gold": {k: v for k, v in dg.items() if k != "per_term"},
            "top1": {k: v for k, v in dt.items() if k != "per_term"},
            "rank_at_b": rank_at,
            "g_only_terms": sorted(g_only)[:12],
            "g_only_idf_mean": (sum(idf_of.values()) / len(idf_of)) if idf_of else 0.0,
            "t_only_idf_mean": (sum(bm.idf[t] for t in t_only) / len(t_only)) if t_only else 0.0,
            "g_only_n": len(g_only), "t_only_n": len(t_only),
            "n_q": len(qset),
        })
        w.close()

    n = len(rows)
    print("有效题数:", n)
    print()

    def med(vs):
        vs = sorted(vs)
        return vs[len(vs) // 2] if vs else 0.0

    print("=== Q1 三层分解（每题中位，单位：BM25 分）===")
    print("%-10s %10s %10s %10s %10s" % ("对象", "L_bin", "L_tf", "L_len", "总分"))
    for who in ("gold", "top1"):
        b = med([r[who]["L_bin"] for r in rows])
        t = med([r[who]["L_tf"] for r in rows])
        l = med([r[who]["L_len"] for r in rows])
        s = med([r[who]["score"] for r in rows])
        print("%-10s %10.2f %10.2f %10.2f %10.2f" % (who, b, t, l, s))

    print()
    print("=== 分数差归因：top1 - gold 的中位差，按分量拆 ===")
    db = med([r["top1"]["L_bin"] - r["gold"]["L_bin"] for r in rows])
    dt = med([r["top1"]["L_tf"] - r["gold"]["L_tf"] for r in rows])
    dl = med([r["top1"]["L_len"] - r["gold"]["L_len"] for r in rows])
    ds = med([r["top1"]["score"] - r["gold"]["score"] for r in rows])
    tot = abs(db) + abs(dt) + abs(dl)
    for name, v in (("L_bin 词集", db), ("L_tf 词频", dt), ("L_len 长度", dl)):
        share = 100 * abs(v) / tot if tot else 0
        print("  %-14s %+8.2f 分  占总差 %5.1f%%" % (name, v, share))
    print("  %-14s %+8.2f 分（三者之和 = %+.2f）" % ("合计", ds, db + dt + dl))

    print()
    print("=== Q2 改 b 后 gold 文件名的中位名次 ===")
    print("%8s %10s %12s" % ("b", "gold 名次中位", "进 top15 题数"))
    for b in ("0.0", "0.5", "0.75", "1.0"):
        vals = [r["rank_at_b"].get(b) for r in rows if r["rank_at_b"].get(b)]
        print("%8s %10d %12d" % (b, med(vals), sum(1 for v in vals if v <= WINDOW)))

    print()
    print("=== Q3 gold 独占词 vs top1 独占词，IDF 对比 ===")
    print("  gold 独占词数 中位 %d，IDF 均值中位 %.3f" % (
        med([r["g_only_n"] for r in rows]), med([r["g_only_idf_mean"] for r in rows])))
    print("  top1 独占词数 中位 %d，IDF 均值中位 %.3f" % (
        med([r["t_only_n"] for r in rows]), med([r["t_only_idf_mean"] for r in rows])))

    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "summary.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % RUN)


main()
