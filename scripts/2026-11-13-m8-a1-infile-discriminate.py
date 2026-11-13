"""零调用 A-1：行为描述在**文件内部**是否比函数名更能挑中 gold。

要回答的唯一问题
----------------
「文件对了、函数选错」（CFWF）占窗口内题的 54.12%（46/85）。如果给每个候选
加一行行为描述，模型能不能把同文件里的 gold 从兄弟符号中挑出来？

本脚本不调模型，只测**词面层的可判别性**：issue 词项与候选的匹配分，
分别用「函数名」和「函数名 + 行为描述」两种表示，看 gold 在**它自己的文件内**
的名次如何变化。

为什么这是正确的零调用代理
--------------------------
真实机制是「模型看描述后判断更准」。模型判断测不了，但模型判断的**输入**测得
了：如果描述里根本不含能区分 gold 与兄弟的词，模型再强也挑不出来。
本脚本测的就是这个必要条件。必要条件不过 -> 真实实验必败，可直接止损。

三个打分器（全部只用 issue 词项，不碰 gold）
-------------------------------------------
  name   BM25 风格：query 词项与 qname 词项的重叠（按 idf 加权）
  desc   query 词项与「签名 + docstring 首句 + 首条语句」词项的重叠
  both   name 分 + desc 分

指标
----
  1. 文件内名次（gold 在自己文件内排第几），三种表示各一份
  2. 文件内 R@1 / R@2 / R@3
  3. 配对：gold 在 desc 下比 name 下更靠前的题数（McNemar）

判据（运行前冻结）
------------------
  A-1a  文件内 R@1(both) - R@1(name) >= +10pp
  A-1b  McNemar（both vs name，按 gold 配对）p < 0.05
  A-1c  描述非空率 >= 90%
三条全过才值得跑真模型；A-1a 不过即止损。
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

NPREP = ROOT / "scratch/prep_v2/rows.jsonl"
OUT = ROOT / "scratch/a1_infile"
NFILE = 3
RSS_LIMIT_MB = 5000

PREREG = {
    "frozen_at": "2026-11-13T15:05+08:00",
    "nfile": NFILE,
    "representation": {
        "name": "qualified_name 词项",
        "desc": "签名 + docstring 首句 + 首条实质语句的词项",
        "both": "name 分 + desc 分",
    },
    "scorer": "idf 加权重叠（query 词项 -> 候选词项）",
    "unit": "gold 函数（同题多 gold 各算一条）",
    "criteria": {
        "A-1a": "文件内 R@1(both) - R@1(name) >= +10pp",
        "A-1b": "McNemar(both vs name) 精确双侧 p < 0.05",
        "A-1c": "描述非空率 >= 90%",
    },
    "stop": "A-1a 不过 -> 呈现级重排止损，不跑真模型",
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


def score_cands(q_terms, cands, idf, rep):
    """对每个候选算 idf 加权重叠分。rep 决定用哪部分词项。"""
    qs = set(q_terms)
    out = []
    for c in cands:
        toks = set(c["name_tok"] if rep == "name" else c["desc_tok"])
        s = 0.0
        for t in toks & qs:
            s += idf.get(t, 1.0)
        out.append(s)
    return out


def main():
    memguard.watch(RSS_LIMIT_MB, interval=2.0)
    OUT.mkdir(parents=True, exist_ok=True)
    print("=" * 88)
    print("PREREG")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))
    print("=" * 88, flush=True)

    gold = E.load_gold(P0.lite_ids())
    prep = {}
    with NPREP.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                b = d["by_nfile"].get(str(NFILE))
                if b and b["gold_in_cand"] > 0:
                    prep[d["iid"]] = b
    iids = sorted(prep)
    print("窗口内题 %d" % len(iids), flush=True)

    rows = []
    fout = OUT / "rows.jsonl"
    done = set()
    if fout.exists():
        with fout.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    d = json.loads(line)
                    done.add(d["iid"])
                    rows.append(d)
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
        cand = [f for f in allf
                if f["path"] in fs and not P0._is_test_path(f["path"])]
        cand.sort(key=lambda f: f["s0_rank"])

        # 候选词项：名字路 / 描述路
        items = []
        df = Counter()
        for c in cand:
            nt = set(P0.tokenize_text(c["qname"] or ""))
            ds = FD.describe_func(w, c)
            dt = set(P0.tokenize_text(ds)) if ds else set()
            items.append({"path": c["path"], "qname": c["qname"],
                          "s0_rank": c["s0_rank"],
                          "name_tok": nt, "desc_tok": dt, "has_desc": bool(ds)})
            for t in (nt | dt):
                df[t] += 1
        n = max(1, len(items))
        idf = {t: math.log(1.0 + n / (1.0 + v)) for t, v in df.items()}

        tg = {(a, b) for a, b in gold[iid]["targets"]}
        rec = {"iid": iid, "n_cand": len(items),
               "desc_nonempty": sum(1 for it in items if it["has_desc"]),
               "golds": []}

        # 逐 gold：在**它自己的文件内**排名
        for g in tg:
            same = [i for i, it in enumerate(items)
                    if it["path"] == g[0] and not P0._is_test_path(it["path"])]
            if not same:
                continue
            sub = [items[i] for i in same]
            res = {}
            for rep in ("name", "desc", "both"):
                sc = []
                for it in sub:
                    s = 0.0
                    qs = set(terms)
                    if rep in ("name", "both"):
                        for t in it["name_tok"] & qs:
                            s += idf.get(t, 1.0)
                    if rep in ("desc", "both"):
                        dsc = 0.5 if rep == "both" else 1.0
                        for t in it["desc_tok"] & qs:
                            s += dsc * idf.get(t, 1.0)
                    sc.append(s)
                order = sorted(range(len(sub)),
                               key=lambda i: (-sc[i], sub[i]["s0_rank"]))
                pos = next((p + 1 for p, i in enumerate(order)
                            if sub[i]["qname"] == g[1]), None)
                res[rep] = pos
            rec["golds"].append({"gold": list(g), "n_same_file": len(sub),
                                 "rank": res})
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
    samples = [gd for r in rows for gd in r["golds"] if gd["n_same_file"] >= 2]
    print()
    print("=" * 88)
    print("可比样本：gold 所在文件内至少有 2 个**非测试**候选函数 = %d 条" % len(samples))
    if not samples:
        print("!! 无样本")
        sys.exit(3)
    tot_desc = sum(r["desc_nonempty"] for r in rows)
    tot_cand = sum(r["n_cand"] for r in rows)
    cov = tot_desc / max(1, tot_cand)
    print("描述非空率：%d/%d = %.2f%%（按候选计）" % (tot_desc, tot_cand, 100 * cov))

    print()
    print("%-8s %8s %8s %8s" % ("表示", "R@1", "R@2", "R@3"))
    res = {}
    for rep in ("name", "desc", "both"):
        vals = [gd["rank"][rep] for gd in samples]
        hits = {k: sum(1 for v in vals if v is not None and v <= k) for k in (1, 2, 3)}
        res[rep] = hits
        print("%-8s %5d(%5.1f%%) %5d(%5.1f%%) %5d(%5.1f%%)"
              % (rep, hits[1], 100 * hits[1] / len(samples),
                 hits[2], 100 * hits[2] / len(samples),
                 hits[3], 100 * hits[3] / len(samples)))

    print()
    print("gold 文件内名次中位数：", {rep: st.median(
        [gd["rank"][rep] for gd in samples if gd["rank"][rep] is not None])
        for rep in ("name", "desc", "both")})

    # 配对 McNemar
    only_both = only_name = 0
    for gd in samples:
        hb = gd["rank"]["both"] is not None and gd["rank"]["both"] <= 1
        hn = gd["rank"]["name"] is not None and gd["rank"]["name"] <= 1
        if hb and not hn:
            only_both += 1
        elif hn and not hb:
            only_name += 1
    p = mcnemar_exact(only_both, only_name)
    print()
    print("McNemar @1（both vs name）：both 独有 %d / name 独有 %d  p=%.4f"
          % (only_both, only_name, p))

    d1 = 100.0 * (res["both"][1] - res["name"][1]) / len(samples)
    # 变量名不能叫 P1：本文件顶部 import p1_access as P1，同名会把它遮住
    ok_a = d1 >= 10.0
    ok_b = p < 0.05
    ok_c = cov >= 0.90
    print()
    print("=== 判定 ===")
    print("  A-1a 文件内 R@1 提升 %.2fpp >= +10pp : %s" % (d1, "PASS" if ok_a else "FAIL"))
    print("  A-1b McNemar p=%.4f < 0.05          : %s" % (p, "PASS" if ok_b else "FAIL"))
    print("  A-1c 描述非空率 %.2f%% >= 90%%         : %s" % (100 * cov, "PASS" if ok_c else "FAIL"))
    print("  => %s" % ("PASS，可跑真模型" if (ok_a and ok_b and ok_c) else "FAIL，呈现级重排止损"))

    out = {"prereg": PREREG, "n_tasks": len(rows), "n_samples": len(samples),
           "desc_cov": cov, "res": {k: v for k, v in res.items()},
           "mcnemar_at1": {"both_only": only_both, "name_only": only_name, "p": p},
           "verdict": {"A-1a": ok_a, "A-1b": ok_b, "A-1c": ok_c}}
    (OUT / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", OUT / "summary.json")


if __name__ == "__main__":
    main()
