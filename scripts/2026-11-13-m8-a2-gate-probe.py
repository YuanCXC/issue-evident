"""零调用 A-2：找「事前可得」的门控信号，把 C 层与 D 层分开。

要回答的问题
------------
A-1 实测：在同一文件的候选里，行为描述在 D 层（名字没排第 1）**+10.5pp**，
在 C 层（名字已排第 1）**−48.8pp**，净值 −3.2pp。这与 §4.35 语义融合的
失败形状完全相同（D +15.0 / C −12.5 / 净值 +1.25）。

**无条件使用必然抵消。** 所以唯一能救的机制是「先判断该不该用」，即门控。

本脚本零调用，只做一件事：在**不看 gold** 的前提下，找一个能预测
「BM25 头名是不是已经对了」的信号。找得到 → 门控可行；找不到 → 止损。

为什么用「层」而不是「题」做标签
--------------------------------
A-1 的样本单位是 gold 函数（186 条）。C/D 分层也按 gold 算。
但**门控必须在题上决策**（一次调用只能给一份候选排序），
故同时报 gold 级与题级两套 AUC，并以**题级**为落地口径。

候选特征（全部事前可得，不含 gold）
------------------------------------
  n_same        该文件内非测试候选函数数
  top1_z        (top1 - mean) / std，分数集中度
  gap12         (top1 - top2) / top1，头名领先幅度
  gap_ratio     top1 / 第 3 名
  n_top_share   top1 分 / 文件内总分
  name_len      top1 的 qname 词元数（短名信息少）
  is_private    top1 是否 _ 开头
  is_dunder     top1 是否 __x__
  idf_hit       top1 名字命中 issue 词项的 idf 之和
  idf_hit_z     上者相对文件内均值的 z
  desc_novel    top1 的描述引入的、名字里没有的 issue 相关词数
  f_term_cov    该文件整体覆盖了 issue 词项的比例

判据（运行前冻结）
------------------
  A-2a  最佳单特征题级 AUC >= 0.70 且 95% CI 下界 > 0.55
  A-2b  该特征在 gold 级 AUC 同向且 >= 0.65
  A-2c  用该特征做门控后，文件内 R@1 净增益 >= +5pp（相对不用描述）
三条全过 -> 门控值得做真模型；A-2a 不过 -> 门控止损。
"""
from __future__ import annotations

import gc
import json
import math
import random
import statistics as st
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import funcdesc as FD
import memguard
import p1_access as P1
import pool as P0

PREP = ROOT / "scratch/prep_v2/rows.jsonl"
OUT = ROOT / "scratch/a2_gate"
NFILE = 3
RSS_LIMIT_MB = 5000

PREREG = {
    "frozen_at": "2026-11-13T15:20+08:00",
    "nfile": NFILE,
    "label": "C = 名字表示下 gold 在该文件内排第 1；D = 否则",
    "unit": "gold 级与题级两套，落地口径为题级",
    "features": ["n_same", "top1_z", "gap12", "gap_ratio", "n_top_share",
                 "name_len", "is_private", "is_dunder", "idf_hit", "idf_hit_z",
                 "desc_novel", "f_term_cov"],
    "criteria": {
        "A-2a": "最佳单特征题级 AUC >= 0.70 且 CI 下界 > 0.55",
        "A-2b": "gold 级 AUC 同向且 >= 0.65",
        "A-2c": "门控后文件内 R@1 净增益 >= +5pp",
    },
    "stop": "A-2a 不过 -> 门控止损，不跑真模型",
}


def wfiles(funcs, k):
    out, seen = [], set()
    for f in funcs:
        p = f["path"]
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= k:
            break
    return out


def auc(scores, labels):
    """Mann-Whitney AUC。labels 为 1（正类=C）与 0。"""
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return 0.5
    # 秩和法，处理并列
    allv = sorted([(s, 1) for s in pos] + [(s, 0) for s in neg])
    ranks, i = {}, 0
    n = len(allv)
    r = [0.0] * n
    while i < n:
        j = i
        while j + 1 < n and allv[j + 1][0] == allv[i][0]:
            j += 1
        avg = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            r[k] = avg
        i = j + 1
    rsum = sum(r[i] for i in range(n) if allv[i][1] == 1)
    n1, n0 = len(pos), len(neg)
    return (rsum - n1 * (n1 + 1) / 2.0) / (n1 * n0)


def auc_ci(scores, labels, n_boot=2000, seed=20261113):
    rng = random.Random(seed)
    base = auc(scores, labels)
    idx = list(range(len(scores)))
    vals = []
    for _ in range(n_boot):
        s = [idx[rng.randrange(len(idx))] for _ in idx]
        vals.append(auc([scores[i] for i in s], [labels[i] for i in s]))
    vals.sort()
    return base, vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals))]


def main():
    memguard.watch(RSS_LIMIT_MB, interval=2.0)
    OUT.mkdir(parents=True, exist_ok=True)
    print("=" * 88)
    print("PREREG")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))
    print("=" * 88, flush=True)

    gold = E.load_gold(P0.lite_ids())
    prep = {}
    with PREP.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                b = d["by_nfile"].get(str(NFILE))
                if b and b["gold_in_cand"] > 0:
                    prep[d["iid"]] = b
    iids = sorted(prep)
    print("窗口内题 %d" % len(iids), flush=True)

    fout = OUT / "rows.jsonl"
    rows, done = [], set()
    if fout.exists():
        with fout.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    d = json.loads(line)
                    rows.append(d)
                    done.add(d["iid"])
        print("断点续跑：已有 %d 题" % len(done), flush=True)

    for ti, iid in enumerate(iids, 1):
        if iid in done:
            continue
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid)
        w.build(terms, q_text=text)
        allf = w.all_functions()
        files = wfiles(allf, NFILE)
        fs = set(files)
        cand = [f for f in allf if f["path"] in fs and not P0._is_test_path(f["path"])]
        cand.sort(key=lambda f: f["s0_rank"])

        # 逐候选：名字词项 / 描述词项 / 分数
        items = []
        df = Counter()
        for c in cand:
            nt = set(P0.tokenize_text(c["qname"] or ""))
            ds = FD.describe_func(w, c)
            dt = set(P0.tokenize_text(ds)) if ds else set()
            items.append({"path": c["path"], "qname": c["qname"],
                          "s0_rank": c["s0_rank"], "name_tok": nt, "desc_tok": dt})
            for t in (nt | dt):
                df[t] += 1
        n = max(1, len(items))
        idf = {t: math.log(1.0 + n / (1.0 + v)) for t, v in df.items()}
        qs = set(terms)

        # 两种表示的分（与 A-1 相同口径）
        for it in items:
            it["s_name"] = sum(idf.get(t, 1.0) for t in it["name_tok"] & qs)
            it["s_desc"] = sum(idf.get(t, 1.0) for t in it["desc_tok"] & qs)

        tg = {(a, b) for a, b in gold[iid]["targets"]}
        rec = {"iid": iid, "golds": [], "task": None}

        # ---- 题级特征：只看 BM25 头名所在文件 ----
        top = items[0]
        tfile = top["path"]
        same = [i for i, it in enumerate(items) if it["path"] == tfile]
        if len(same) >= 2:
            sub = [items[i] for i in same]
            vals = [it["s_name"] for it in sub]
            order = sorted(range(len(sub)), key=lambda i: (-vals[i], sub[i]["s0_rank"]))
            top_it = sub[order[0]]
            mean = st.mean(vals)
            sd = st.pstdev(vals) or 1.0
            srt = sorted(vals, reverse=True)
            g12 = (srt[0] - srt[1]) / srt[0] if len(srt) > 1 and srt[0] > 0 else 0.0
            g13 = srt[0] / srt[2] if len(srt) > 2 and srt[2] > 0 else (
                1.0 if srt[0] > 0 else 0.0)
            idf_top = top_it["s_name"]
            rec["task"] = {
                "top_file": tfile, "n_same": len(sub),
                "top1_z": (srt[0] - mean) / sd,
                "gap12": g12, "gap_ratio": g13,
                "n_top_share": srt[0] / (sum(vals) or 1.0),
                "name_len": len(top_it["name_tok"]),
                "is_private": 1.0 if top_it["qname"].split(".")[-1].startswith("_")
                              and not top_it["qname"].split(".")[-1].startswith("__") else 0.0,
                "is_dunder": 1.0 if top_it["qname"].split(".")[-1].startswith("__") else 0.0,
                "idf_hit": idf_top,
                "idf_hit_z": (idf_top - mean) / sd,
                "desc_novel": len((top_it["desc_tok"] - top_it["name_tok"]) & qs),
                "f_term_cov": len(set().union(*[it["name_tok"] | it["desc_tok"]
                                                for it in sub]) & qs) / max(1, len(qs)),
                "top1_qname": top_it["qname"],
                "top1_correct": 0,        # 稍后按 gold 填
            }

        # ---- gold 级 ----
        for g in tg:
            same_g = [it for it in items if it["path"] == g[0]]
            if len(same_g) < 2:
                continue
            vals = [it["s_name"] for it in same_g]
            order = sorted(range(len(same_g)),
                           key=lambda i: (-vals[i], same_g[i]["s0_rank"]))
            pos_name = next((p + 1 for p, i in enumerate(order)
                             if same_g[i]["qname"] == g[1]), None)
            vdesc = [it["s_desc"] for it in same_g]
            order_d = sorted(range(len(same_g)),
                             key=lambda i: (-vdesc[i], same_g[i]["s0_rank"]))
            pos_desc = next((p + 1 for p, i in enumerate(order_d)
                             if same_g[i]["qname"] == g[1]), None)
            rec["golds"].append({"gold": list(g), "n_same": len(same_g),
                                 "rank_name": pos_name, "rank_desc": pos_desc,
                                 "C": 1 if pos_name == 1 else 0})

        # 题级标签：头名文件内是否有 gold 且头名就是它（或该题 gold 全在此文件）
        if rec["task"]:
            tq = rec["task"]["top1_qname"]
            same_t = [g for g in rec["golds"] if g["gold"][0] == rec["task"]["top_file"]]
            rec["task"]["top1_correct"] = 1 if any(
                g["gold"][1] == tq and g["rank_name"] == 1 for g in same_t) else 0
            rec["task"]["has_gold_in_topfile"] = 1 if same_t else 0

        w.close()
        del w, allf
        gc.collect()
        rows.append(rec)
        with fout.open("a", encoding="utf-8") as fa:
            fa.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if memguard.rss_mb() > RSS_LIMIT_MB:
            print("!! RSS 超限，退出", flush=True)
            sys.exit(9)
        if ti % 20 == 0 or ti == len(iids):
            print("  %3d/%d  RSS=%.0f MB  cache=%d"
                  % (ti, len(iids), memguard.rss_mb(), len(P0.Pool._cache)),
                  flush=True)

    # ---------------- 汇总 ----------------
    gsamples = [g for r in rows for g in r["golds"]]
    tsamples = [r["task"] for r in rows
                if r["task"] and r["task"].get("has_gold_in_topfile") == 1]
    print()
    print("=" * 88)
    print("gold 级样本 %d 条（C 层 %d / D 层 %d）"
          % (len(gsamples), sum(g["C"] for g in gsamples),
             len(gsamples) - sum(g["C"] for g in gsamples)))
    print("题级样本 %d 条（头名已对 %d / 头名错 %d）"
          % (len(tsamples), sum(t["top1_correct"] for t in tsamples),
             len(tsamples) - sum(t["top1_correct"] for t in tsamples)))

    FEATS = PREREG["features"]
    print()
    print("=== 单特征 AUC（正类 = C 层 / 头名已对）===")
    print("%-14s %12s %20s %12s %20s" %
          ("特征", "题级AUC", "题级CI", "gold级AUC", "gold级CI"))
    res = {}
    for ft in FEATS:
        s_t = [t[ft] for t in tsamples]
        y_t = [t["top1_correct"] for t in tsamples]
        s_g = [g["n_same"] * 0 + 0 for g in gsamples]
        # gold 级：用其所属题的同一特征值
        rec_by_iid = {r["iid"]: r["task"] for r in rows if r["task"]}
        s_g, y_g = [], []
        for r in rows:
            if not r["task"]:
                continue
            for g in r["golds"]:
                s_g.append(r["task"][ft])
                y_g.append(g["C"])
        a_t, lo_t, hi_t = auc_ci(s_t, y_t)
        a_g, lo_g, hi_g = auc_ci(s_g, y_g)
        res[ft] = {"task": [a_t, lo_t, hi_t], "gold": [a_g, lo_g, hi_g]}
        print("%-14s %11.4f [%.3f,%.3f] %11.4f [%.3f,%.3f]"
              % (ft, a_t, lo_t, hi_t, a_g, lo_g, hi_g))

    best = max(FEATS, key=lambda f: abs(res[f]["task"][0] - 0.5))
    ba, blo, bhi = res[best]["task"]
    bga, bglo, bghi = res[best]["gold"]
    print()
    print("最佳特征：%s  题级 AUC %.4f [%.3f,%.3f]" % (best, ba, blo, bhi))
    print("          方向 = %s" % ("越大越可能是 C 层" if ba > 0.5 else "越小越可能是 C 层"))

    # ---- 门控模拟 ----
    print()
    print("=== 门控模拟：预测为 D 层才用描述，预测为 C 层保留名字序 ===")
    sign = 1.0 if ba > 0.5 else -1.0
    srt = sorted(tsamples, key=lambda t: -sign * t[best])
    print("%-10s %10s %10s %10s %10s" % ("阈值分位", "门控R@1", "全用描述", "全用名字", "净增益"))
    base_name = sum(1 for g in gsamples if g["rank_name"] == 1)
    base_desc = sum(1 for g in gsamples if g["rank_desc"] == 1)
    best_gain, best_q = None, None
    for q in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        k = int(len(srt) * q)
        flagged = set(id(t) for t in srt[:k])     # 预测为 C，保留名字
        hit = 0
        for r in rows:
            if not r["task"]:
                continue
            use_name = id(r["task"]) in flagged
            for g in r["golds"]:
                p = g["rank_name"] if use_name else g["rank_desc"]
                if p == 1:
                    hit += 1
        gain = 100.0 * (hit - base_name) / max(1, len(gsamples))
        print("%-10.1f %9d(%5.1f%%) %9d(%5.1f%%) %9d(%5.1f%%) %+8.2fpp"
              % (q, hit, 100.0 * hit / len(gsamples),
                 base_desc, 100.0 * base_desc / len(gsamples),
                 base_name, 100.0 * base_name / len(gsamples), gain))
        if best_gain is None or gain > best_gain:
            best_gain, best_q = gain, q
    print()
    print("最佳门控：分位 %.1f，净增益 %+.2fpp（相对全用名字 %d/%d = %.1f%%）"
          % (best_q, best_gain, base_name, len(gsamples),
             100.0 * base_name / len(gsamples)))

    ok_a = ba >= 0.70 and blo > 0.55
    ok_b = (bga >= 0.65 and (bga - 0.5) * (ba - 0.5) > 0)
    ok_c = best_gain >= 5.0
    print()
    print("=== 判定 ===")
    print("  A-2a 最佳题级 AUC %.4f >= 0.70 且 CI 下界 %.3f > 0.55 : %s"
          % (ba, blo, "PASS" if ok_a else "FAIL"))
    print("  A-2b gold 级 AUC %.4f >= 0.65 且同向              : %s"
          % (bga, "PASS" if ok_b else "FAIL"))
    print("  A-2c 门控净增益 %+.2fpp >= +5pp                     : %s"
          % (best_gain, "PASS" if ok_c else "FAIL"))
    print("  => %s" % ("PASS，门控值得做真模型" if (ok_a and ok_b and ok_c)
                       else "FAIL，门控止损"))

    out = {"prereg": PREREG, "n_gold": len(gsamples), "n_task": len(tsamples),
           "n_C": sum(g["C"] for g in gsamples),
           "auc": res, "best_feature": best,
           "best_auc_task": [ba, blo, bhi], "best_auc_gold": [bga, bglo, bghi],
           "gate_best_q": best_q, "gate_best_gain_pp": best_gain,
           "base_name_r1": base_name, "base_desc_r1": base_desc,
           "verdict": {"A-2a": ok_a, "A-2b": ok_b, "A-2c": ok_c}}
    (OUT / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", OUT / "summary.json")


if __name__ == "__main__":
    main()
