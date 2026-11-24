"""两层 token 结构与预算可交换性：零调用测量。

回答两个问题：
  1. prompt 里「函数层」与「文件层」各占多少（不能用一个 tok/char 比率算，
     中文与代码的 BPE 比率不同）；
  2. 函数层骨架省下的 token，能换回多少「每文件函数名额」。

用法：
  python scripts/2026-11-11-m8-layer-budget.py
"""
import importlib.util
import json
import statistics as st
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

FIRSTREAD = ROOT / "runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300"
SKEL40 = ROOT / "runs/early-probes/009-mechanism-library/20261111T010540-skel40"
CACHE = ROOT / "runs/early-probes/009-mechanism-library/bodies-cache.json"
NL = chr(10)


def load_skel_module():
    p = ROOT / "scripts/2026-11-11-m8-skeleton-llm.py"
    spec = importlib.util.spec_from_file_location("skel", p)
    m = importlib.util.module_from_spec(spec)
    old, sys.argv = sys.argv, ["x"]
    try:
        spec.loader.exec_module(m)
    finally:
        sys.argv = old
    return m


def main():
    M = load_skel_module()
    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    recs = {r["iid"]: r for r in cache}
    cons = {}
    for line in FIRSTREAD.joinpath("tasks.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            cons[r["iid"]] = r.get("constraints") or []
    runs = [json.loads(l) for l in SKEL40.joinpath("tasks.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    real = {r["iid"]: r["tokens"]["prompt"] for r in runs if r["scheme"] == "S0_full"}

    df, docs = Counter(), 0
    for rec in cache:
        for b in rec["bodies"]:
            docs += 1
            for x in set(M.ID.findall(b["text"] or "")):
                df[x] += 1
    idf = {k: (docs / (v + 1)) for k, v in df.items()}

    def sizes(iid):
        rec = recs[iid]
        zh = len(M.HEAD) + len(M.fmt_cons(cons.get(iid) or []))
        body = len(M.fmt_bodies(rec["bodies"], "S0_full", idf))
        sl = len(M.fmt_shortlist(rec["shortlist"]))
        return zh, body, sl

    # 两参数最小二乘：真实 prompt = a*中文chars + b*代码chars
    rows = [(real[i], *sizes(i)) for i in real if i in recs]
    sz = [r[1] for r in rows]
    cd = [r[2] + r[3] for r in rows]
    y = [r[0] for r in rows]
    szz = sum(x * x for x in sz)
    ccc = sum(x * x for x in cd)
    szc = sum(a * b for a, b in zip(sz, cd))
    szy = sum(a * b for a, b in zip(sz, y))
    ccy = sum(a * b for a, b in zip(cd, y))
    det = szz * ccc - szc * szc
    a_zh = (szy * ccc - ccy * szc) / det
    b_code = (ccy * szz - szy * szc) / det
    pred = [a_zh * s + b_code * c for s, c in zip(sz, cd)]
    err = [abs(p - t) / t for p, t in zip(pred, y)]

    print("两参数回归: 中文 tok/char = %.4f   代码 tok/char = %.4f" % (a_zh, b_code))
    print("拟合误差 median %.2f%%  max %.2f%%" % (100 * st.median(err), 100 * max(err)))
    print()

    body_t = [b_code * r[2] for r in rows]
    sl_t = [b_code * r[3] for r in rows]
    zh_t = [a_zh * r[1] for r in rows]
    tot = [x + y2 + z for x, y2, z in zip(body_t, sl_t, zh_t)]
    print("40 题（真实 API 校准）：")
    print("  函数层 %6.0f token/题  聚合占比 %.1f%%" % (st.median(body_t), 100 * sum(body_t) / sum(tot)))
    print("  文件层 %6.0f token/题  聚合占比 %.1f%%" % (st.median(sl_t), 100 * sum(sl_t) / sum(tot)))
    print("  头+约束 %5.0f token/题  聚合占比 %.1f%%" % (st.median(zh_t), 100 * sum(zh_t) / sum(tot)))
    print()

    allb, alls, allz = [], [], []
    for rec in cache:
        iid = rec["iid"]
        allb.append(b_code * len(M.fmt_bodies(rec["bodies"], "S0_full", idf)))
        alls.append(b_code * len(M.fmt_shortlist(rec["shortlist"])))
        allz.append(a_zh * (len(M.HEAD) + len(M.fmt_cons(cons.get(iid) or []))))
    T = sum(allb) + sum(alls) + sum(allz)
    print("285 题聚合：函数层 %.1f%%  文件层 %.1f%%  头+约束 %.1f%%"
          % (100 * sum(allb) / T, 100 * sum(alls) / T, 100 * sum(allz) / T))
    print()

    # 交换率：函数层骨架省下的 token 能买多少「每文件名额」
    saved = [real[i] for i in real]
    s4 = {r["iid"]: r["tokens"]["prompt"] for r in runs if r["scheme"] == "S4_calls"}
    diffs = [real[i] - s4[i] for i in real if i in s4]
    sweep = json.loads((ROOT / "runs/early-probes/009-mechanism-library/20261111-per-file-sweep.json")
                       .read_text(encoding="utf-8"))
    r10 = next(x for x in sweep["rows"] if x["per_file"] == 10)
    r20 = next(x for x in sweep["rows"] if x["per_file"] == 20)
    n = sweep["n_tasks"]
    per_slot = (r20["tok"] - r10["tok"]) / n / 10
    print("S4_calls 省 %.0f token/题（中位）" % st.median(diffs))
    print("每增加 1 个「每文件名额」成本 %.1f token/题" % per_slot)
    print("交换率 = %.1f 个名额" % (st.median(diffs) / per_slot))
    print("PER_FILE 10->20 成本 %.0f token/题，可点选 %d -> %d (%.1f%% -> %.1f%%)"
          % ((r20["tok"] - r10["tok"]) / n, r10["hit"], r20["hit"],
             100.0 * r10["hit"] / r10["den"], 100.0 * r20["hit"] / r20["den"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
