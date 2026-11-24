"""零调用 A-3：不用二值门控，改用「按名次融合」实现条件化。

为什么改了设计
--------------
原计划是把门控的题级样本从 111 扩到 150。**数据已经满了**：A-2 已覆盖全部
150 题 / 186 条 gold，没有更多样本可加。而且正类（描述更优）上限只有约 20 条，
无论怎么切都到不了 40，二值门控在这批数据上永远测不准。

**所以问题不在样本量，在问题形式。** 「判断该用哪个表示」要求一个二值决策，
而实测只有约 20% 的题属于「该用描述」，类别极度不平衡。

改测另一种形式：**不做决策，直接按名次融合。**
名字排第 1、描述排第 40 的候选，融合后仍靠前；名字排第 15、描述排第 2 的候选，
融合后会被抬上来。这正是「条件化」想要的行为，**但它不需要一个学出来的门控**。

六种融合方式（全部零调用、零训练）
----------------------------------
  name       基线：只用 s_name 排序
  desc       只用 s_desc 排序
  rrf60      RRF(k=60)，两路名次融合
  rrf10      RRF(k=10)
  minscore   两路名次取 min（最激进的「取更好者」）
  decay      条件化：名字名次 <= D 时保留名字，否则取 min(name_rank, desc_rank)
             D 取 1/2/3/5 各测一次。这是「BM25 自信时不动它」的直接实现。

判据（运行前冻结）
------------------
  A-3a  最佳融合的文件内 R@1 >= 基线 + 1.0pp（按 372 全 gold 折算端到端）
  A-3b  相对基线 McNemar 精确双侧 p < 0.10
  A-3c  融合不得在 C 层（名字已排第 1）造成 >= 5pp 的净损失
两条主判据（A-3a/A-3b）全过才值得跑真模型。
"""
from __future__ import annotations

import gc
import json
import math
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

PREP = ROOT / "runs/early-probes/009-mechanism-library/20261113T1305-funcprep-v2/rows.jsonl"
OUT = ROOT / "runs/early-probes/009-mechanism-library/20261113T1530-a3-fusion"
NFILE = 3
RSS_LIMIT_MB = 5000
GOLD_ALL = 372

PREREG = {
    "frozen_at": "2026-11-13T15:32+08:00",
    "nfile": NFILE,
    "why_fusion": "二值门控的正类上限约 20 条，类别极不平衡；改用按名次融合，"
                  "不需要学一个决策规则",
    "arms": ["name", "desc", "rrf60", "rrf10", "minscore",
             "decay1", "decay2", "decay3", "decay5"],
    "unit": "gold 在其所在文件内的名次",
    "criteria": {
        "A-3a": "最佳融合的端到端 R@1 增益 >= +1.0pp（分母 372）",
        "A-3b": "相对 name 基线 McNemar 精确双侧 p < 0.10",
        "A-3c": "C 层（name 已排第 1）净损失 < 5pp",
    },
    "stop": "A-3a 或 A-3b 不过 -> 融合止损",
}


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tot = sum(math.comb(n, i) for i in range(k + 1))
    return min(1.0, 2.0 * tot / (2 ** n))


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


def rrf_rank(ra, rb, k):
    """RRF：1/(k+rank_a) + 1/(k+rank_b)。返回升序名次列表（0-based 索引）。"""
    n = len(ra)
    sc = [1.0 / (k + ra[i]) + 1.0 / (k + rb[i]) for i in range(n)]
    return sorted(range(n), key=lambda i: (-sc[i], i))


def min_rank(ra, rb):
    n = len(ra)
    sc = [min(ra[i], rb[i]) for i in range(n)]
    return sorted(range(n), key=lambda i: (sc[i], i))


def decay_rank(ra, rb, D):
    """名字自信（名次 <= D）时保留名字，否则取两路更好者。"""
    n = len(ra)
    sc = [ra[i] if ra[i] <= D else min(ra[i], rb[i]) for i in range(n)]
    return sorted(range(n), key=lambda i: (sc[i], i))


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

    ARMS = PREREG["arms"]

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
        for it in items:
            it["s_name"] = sum(idf.get(t, 1.0) for t in it["name_tok"] & qs)
            it["s_desc"] = sum(idf.get(t, 1.0) for t in it["desc_tok"] & qs)

        tg = {(a, b) for a, b in gold[iid]["targets"]}
        rec = {"iid": iid, "golds": []}

        # 逐个文件做：只在同一文件内部融合与排名
        by_file = {}
        for idx, it in enumerate(items):
            by_file.setdefault(it["path"], []).append(idx)

        for g in tg:
            idxs = by_file.get(g[0], [])
            if len(idxs) < 2:
                continue
            sub = [items[i] for i in idxs]
            m = len(sub)
            # 两路名次（1-based，并列按 s0_rank 破）
            ord_n = sorted(range(m), key=lambda i: (-sub[i]["s_name"], sub[i]["s0_rank"]))
            ord_d = sorted(range(m), key=lambda i: (-sub[i]["s_desc"], sub[i]["s0_rank"]))
            ra = [0] * m
            rb = [0] * m
            for p, i in enumerate(ord_n, 1):
                ra[i] = p
            for p, i in enumerate(ord_d, 1):
                rb[i] = p
            gi = next((i for i in range(m) if sub[i]["qname"] == g[1]), None)
            if gi is None:
                continue

            ranks = {}

            def put(arm, order):
                pos = next((p + 1 for p, i in enumerate(order) if i == gi), None)
                ranks[arm] = pos

            put("name", ord_n)
            put("desc", ord_d)
            put("rrf60", rrf_rank(ra, rb, 60))
            put("rrf10", rrf_rank(ra, rb, 10))
            put("minscore", min_rank(ra, rb))
            for D in (1, 2, 3, 5):
                put("decay%d" % D, decay_rank(ra, rb, D))

            rec["golds"].append({"gold": list(g), "n_same": m,
                                 "rank_name": ranks["name"],
                                 "is_C": 1 if ranks["name"] == 1 else 0,
                                 "ranks": ranks})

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
    gs = [g for r in rows for g in r["golds"]]
    print()
    print("=" * 88)
    print("可比样本 %d 条（gold 所在文件内至少 2 个非测试候选）" % len(gs))

    base = {k: sum(1 for g in gs if g["rank_name"] <= k) for k in (1, 2, 3)}
    print()
    print("%-10s %10s %10s %10s %12s" %
          ("臂", "R@1", "R@2", "R@3", "端到端@1"))
    res = {}
    for arm in ARMS:
        h = {k: sum(1 for g in gs if g["ranks"][arm] and g["ranks"][arm] <= k)
             for k in (1, 2, 3)}
        res[arm] = h
        print("%-10s %4d(%5.1f%%) %4d(%5.1f%%) %4d(%5.1f%%) %+11.2fpp"
              % (arm, h[1], 100.0 * h[1] / len(gs), h[2], 100.0 * h[2] / len(gs),
                 h[3], 100.0 * h[3] / len(gs),
                 100.0 * (h[1] - base[1]) / GOLD_ALL))

    # 找最佳
    best = max(ARMS, key=lambda a: res[a][1])
    b1 = res[best][1]
    only_best = only_name = 0
    for g in gs:
        hb = g["ranks"][best] and g["ranks"][best] <= 1
        hn = g["ranks"]["name"] and g["ranks"]["name"] <= 1
        if hb and not hn:
            only_best += 1
        elif hn and not hb:
            only_name += 1
    p = mcnemar_exact(only_best, only_name)
    e2e = 100.0 * (b1 - base[1]) / GOLD_ALL

    print()
    print("最佳臂：%s  R@1 %d -> %d（+%d 条）" % (best, base[1], b1, b1 - base[1]))
    print("McNemar @1：%s 独有 %d / name 独有 %d  p=%.4f" % (best, only_best, only_name, p))
    print("端到端增益：%+.2fpp（分母 372）" % e2e)

    # C 层损失
    C = [g for g in gs if g["is_C"] == 1]
    c_keep = sum(1 for g in C if g["ranks"][best] == 1)
    c_loss_pp = 100.0 * (len(C) - c_keep) / max(1, len(C))
    print()
    print("C 层（name 已排第 1）%d 条：融合后仍排第 1 的 %d 条，损失 %.2fpp"
          % (len(C), c_keep, c_loss_pp))

    ok_a = e2e >= 1.0
    ok_b = p < 0.10
    ok_c = c_loss_pp < 5.0
    print()
    print("=== 判定 ===")
    print("  A-3a 端到端增益 %+.2fpp >= +1.0pp : %s" % (e2e, "PASS" if ok_a else "FAIL"))
    print("  A-3b McNemar p=%.4f < 0.10       : %s" % (p, "PASS" if ok_b else "FAIL"))
    print("  A-3c C 层损失 %.2fpp < 5pp        : %s" % (c_loss_pp, "PASS" if ok_c else "FAIL"))
    print("  => %s" % ("PASS，融合值得跑真模型" if (ok_a and ok_b)
                       else "FAIL，融合止损"))

    out = {"prereg": PREREG, "n_samples": len(gs),
           "base": {str(k): v for k, v in base.items()},
           "res": {a: {str(k): v for k, v in h.items()} for a, h in res.items()},
           "best_arm": best, "mcnemar": {"best_only": only_best,
                                         "name_only": only_name, "p": p},
           "e2e_gain_pp": e2e, "c_layer": {"n": len(C), "kept": c_keep,
                                           "loss_pp": c_loss_pp},
           "verdict": {"A-3a": ok_a, "A-3b": ok_b, "A-3c": ok_c}}
    (OUT / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", OUT / "summary.json")


if __name__ == "__main__":
    main()
