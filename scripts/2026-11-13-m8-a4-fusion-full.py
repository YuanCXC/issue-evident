"""A-4：把融合检验扩到全部 372 个 gold，不再局限窗口内。

为什么要扩
----------
A-3 的 186 条样本只覆盖 372 的 50.0%，且全部来自 NFILE=3 窗口内。
无参数臂 minscore（两路名次取小）在那 186 条上是 +5 条、端到端 +1.34pp，
但 p=0.3323 —— 不显著。不显著有两种可能：效应不存在，或样本不够。
本脚本把样本扩到全部 gold，直接区分这两种。

与 A-3 的口径差异（必须写明）
-----------------------------
A-3：候选 = 窗口内 15 个文件的非测试函数，只在 gold 所在文件内排名。
A-4：候选 = 全仓该 gold 所在文件的全部非测试函数，不再要求它在窗口内。

样本因此从 186 条扩到全部 gold，但每个 gold 的文件内候选集也变大了
（窗口外文件的全部函数都进来）。两者不是包含关系，读数不可与 A-3 直接拼接。

判据（运行前冻结）
------------------
  A-4a  minscore 相对 name 的端到端 R@1 增益 >= +1.0pp（分母 372）
  A-4b  McNemar 精确双侧 p < 0.05（单臂预注册，不校正）
  A-4c  增益方向与 A-3 一致（同为正）
三条全过 -> 融合成立，进真模型实验。
"""
from __future__ import annotations

import gc
import json
import math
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

OUT = ROOT / "runs/early-probes/009-mechanism-library/20261113T1625-a4-fusion-full"
RSS_LIMIT_MB = 5000
GOLD_ALL = 372

PREREG = {
    "frozen_at": "2026-11-13T16:25+08:00",
    "candidate_scope": "gold 所在文件的全仓非测试函数（不再限制在窗口内）",
    "arms": ["name", "desc", "minscore"],
    "why_only_three": "minscore 无参数，不需要调参扫描；三个臂不构成多重比较问题",
    "unit": "gold",
    "criteria": {
        "A-4a": "端到端 R@1 增益 >= +1.0pp（分母 372）",
        "A-4b": "McNemar 精确双侧 p < 0.05",
        "A-4c": "增益方向与 A-3 一致（同为正）",
    },
    "stop": "A-4a 或 A-4b 不过 -> 融合不成立，如实写「方向为正但测不出」",
}


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n))


def main():
    memguard.watch(RSS_LIMIT_MB, interval=2.0)
    OUT.mkdir(parents=True, exist_ok=True)
    print("=" * 88)
    print("PREREG")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))
    print("=" * 88, flush=True)

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(i for i in gold if gold[i]["targets"])
    print("函数级题 %d" % len(iids), flush=True)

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

        by_file = {}
        for f in allf:
            if P0._is_test_path(f["path"]):
                continue
            by_file.setdefault(f["path"], []).append(f)

        tg = [(a, b) for a, b in gold[iid]["targets"]]
        need_files = {p for p, _ in tg}
        sub_items = {}
        df = Counter()
        for p in need_files:
            fs = by_file.get(p) or []
            items = []
            for c in fs:
                nt = set(P0.tokenize_text(c["qname"] or ""))
                ds = FD.describe_func(w, c)
                dt = set(P0.tokenize_text(ds)) if ds else set()
                items.append({"path": p, "qname": c["qname"],
                              "s0_rank": c["s0_rank"], "name_tok": nt, "desc_tok": dt})
                for t in (nt | dt):
                    df[t] += 1
            sub_items[p] = items

        n_doc = max(1, sum(len(v) for v in sub_items.values()))
        idf = {t: math.log(1.0 + n_doc / (1.0 + v)) for t, v in df.items()}
        qs = set(terms)

        rec = {"iid": iid, "golds": []}
        for g in tg:
            items = sub_items.get(g[0]) or []
            if len(items) < 2:
                continue
            m = len(items)
            for it in items:
                it["s_name"] = sum(idf.get(t, 1.0) for t in it["name_tok"] & qs)
                it["s_desc"] = sum(idf.get(t, 1.0) for t in it["desc_tok"] & qs)
            ord_n = sorted(range(m), key=lambda i: (-items[i]["s_name"], items[i]["s0_rank"]))
            ord_d = sorted(range(m), key=lambda i: (-items[i]["s_desc"], items[i]["s0_rank"]))
            ra = [0] * m
            rb = [0] * m
            for pos, i in enumerate(ord_n, 1):
                ra[i] = pos
            for pos, i in enumerate(ord_d, 1):
                rb[i] = pos
            gi = next((i for i in range(m) if items[i]["qname"] == g[1]), None)
            if gi is None:
                continue
            sc = [min(ra[i], rb[i]) for i in range(m)]
            ord_m = sorted(range(m), key=lambda i: (sc[i], i))
            pos_n = next(p + 1 for p, i in enumerate(ord_n) if i == gi)
            pos_d = next(p + 1 for p, i in enumerate(ord_d) if i == gi)
            pos_m = next(p + 1 for p, i in enumerate(ord_m) if i == gi)
            rec["golds"].append({"gold": list(g), "n_same": m,
                                 "name": pos_n, "desc": pos_d, "minscore": pos_m})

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
                  % (ti, len(iids), memguard.rss_mb(), len(P0.Pool._cache)), flush=True)

    gs = [g for r in rows for g in r["golds"]]
    print()
    print("=" * 88)
    print("样本 %d 条（gold 所在文件内至少 2 个非测试函数；全部 gold 为 %d）"
          % (len(gs), GOLD_ALL))

    print()
    print("%-10s %10s %10s %10s %12s" % ("臂", "R@1", "R@2", "R@3", "端到端@1"))
    res = {}
    for arm in ("name", "desc", "minscore"):
        h = {k: sum(1 for g in gs if g[arm] <= k) for k in (1, 2, 3)}
        res[arm] = h
        print("%-10s %4d(%5.1f%%) %4d(%5.1f%%) %4d(%5.1f%%) %+11.2fpp"
              % (arm, h[1], 100.0 * h[1] / len(gs), h[2], 100.0 * h[2] / len(gs),
                 h[3], 100.0 * h[3] / len(gs),
                 100.0 * (h[1] - res["name"][1]) / GOLD_ALL))

    w_ = l_ = 0
    for g in gs:
        hm = g["minscore"] <= 1
        hn = g["name"] <= 1
        if hm and not hn:
            w_ += 1
        elif hn and not hm:
            l_ += 1
    p = mcnemar_exact(w_, l_)
    gain = 100.0 * (res["minscore"][1] - res["name"][1]) / GOLD_ALL

    print()
    print("minscore vs name @1：赢 %d / 输 %d  p=%.4f" % (w_, l_, p))
    print("端到端增益 %+.2fpp（分母 372）" % gain)

    C = [g for g in gs if g["name"] == 1]
    c_keep = sum(1 for g in C if g["minscore"] == 1)
    print("C 层 %d 条：融合保住 %d，损失 %.2fpp"
          % (len(C), c_keep, 100.0 * (len(C) - c_keep) / max(1, len(C))))

    ok_a = gain >= 1.0
    ok_b = p < 0.05
    ok_c = gain > 0
    print()
    print("=== 判定 ===")
    print("  A-4a 端到端 %+.2fpp >= +1.0pp : %s" % (gain, "PASS" if ok_a else "FAIL"))
    print("  A-4b McNemar p=%.4f < 0.05   : %s" % (p, "PASS" if ok_b else "FAIL"))
    print("  A-4c 方向与 A-3 一致（正）   : %s" % ("PASS" if ok_c else "FAIL"))
    print("  => %s" % ("PASS，融合成立，进真模型" if (ok_a and ok_b)
                       else "FAIL，如实写「方向为正但测不出」"))

    out = {"prereg": PREREG, "n_samples": len(gs),
           "res": {a: {str(k): v for k, v in h.items()} for a, h in res.items()},
           "mcnemar": {"win": w_, "lose": l_, "p": p},
           "e2e_gain_pp": gain,
           "c_layer": {"n": len(C), "kept": c_keep},
           "verdict": {"A-4a": ok_a, "A-4b": ok_b, "A-4c": ok_c}}
    (OUT / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", OUT / "summary.json")


if __name__ == "__main__":
    main()
