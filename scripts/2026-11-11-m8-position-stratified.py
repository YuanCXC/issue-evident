"""按位置分层的 AUC —— **函数级为主，对级为敏感性**（Lead 2026-11-10 裁定）。

单位问题
--------
预注册（§4.10 / §4.11）写的分析单位是**函数**。但本脚本 v1 输出的是
**(函数, 约束) 对**级 —— 同一 gold 函数的多条约束被各算一个正例，
而它们高度相关、不独立。实测 50 题时：
    对级  gold=59 / 非gold=745
    函数级 gold=19 / 非gold=245      <- 差 3.11 倍

后果：对级下 n_pos 看起来很大（59），按「n_pos>=20 才能报 AUC」的门槛
会被误判为够格，而函数级实际只有 19，**不够格**。

故本版：
  主读数    = 函数级（一个函数只要在某条约束上被判 responsible 即算正）
  敏感性    = 对级（并列报，注明单位不独立）
  位置分层  = 也用函数级

位置的取法：函数在**读序中首次出现**的位置（1-based）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8")

import importlib.util
_spec = importlib.util.spec_from_file_location(
    "s2e", str(ROOT / "scripts" / "2026-11-10-m8-judge-s2e.py"))
s2e = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s2e)

MIN_NPOS_REPORT = 20


def load_records(d):
    f = Path(d) / "tasks.jsonl"
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    by = {}
    for r in out:
        iid = r.get("iid")
        if not iid:
            continue
        prev = by.get(iid)
        if prev is None or r.get("effective"):
            by[iid] = r
    return list(by.values())


def func_rows(recs, max_pos=None, min_pos=None):
    """函数级行：每 (题, 函数) 一个样本。

    正例 = 该函数在任一条约束上被判 responsible 且通过闸门。
    位置 = 该函数在读序中首次出现的位置（1-based）。
    """
    out = []
    for rec in recs:
        if not rec.get("effective"):
            continue
        order = rec.get("read_order") or []
        per = {}
        for j in rec.get("judgments") or []:
            k = (j["path"], j["qname"])
            d = per.setdefault(k, {"is_gold": j["is_gold"], "v": 0.0, "c": 0.0})
            if j["verdict"] == "responsible":
                d["c"] = 1.0
                if j["verified"]:
                    d["v"] = 1.0
        for k, d in per.items():
            try:
                pos = order.index(k[1]) + 1
            except ValueError:
                pos = None
            if pos is not None:
                if max_pos is not None and pos > max_pos:
                    continue
                if min_pos is not None and pos < min_pos:
                    continue
            out.append({"iid": rec["iid"], "is_gold": d["is_gold"],
                        "pos": pos, "v": d["v"], "c": d["c"]})
    return out


def pair_rows(recs):
    """对级行（敏感性用）：每条 judgment 一个样本。"""
    out = []
    for rec in recs:
        if not rec.get("effective"):
            continue
        for j in rec.get("judgments") or []:
            out.append({"iid": rec["iid"], "is_gold": j["is_gold"], "pos": None,
                        "v": 1.0 if (j["verdict"] == "responsible"
                                     and j["verified"]) else 0.0,
                        "c": 1.0 if j["verdict"] == "responsible" else 0.0})
    return out


def report(label, rows):
    pos = [r["v"] for r in rows if r["is_gold"]]
    neg = [r["v"] for r in rows if not r["is_gold"]]
    a = s2e.auc(pos, neg)
    ci, _nv, _ns = s2e.cluster_bootstrap_ci(rows, "v")
    pc = [r["c"] for r in rows if r["is_gold"]]
    nc = [r["c"] for r in rows if not r["is_gold"]]
    ac = s2e.auc(pc, nc)
    ok = len(pos) >= MIN_NPOS_REPORT
    print("%-22s n_pos=%-4d n_neg=%-5d AUC(v)=%-8s CI=%-22s AUC(c)=%-8s %s"
          % (label, len(pos), len(neg),
             round(a, 4) if a is not None else None,
             [round(x, 4) for x in ci] if ci else None,
             round(ac, 4) if ac is not None else None,
             "" if ok else "<- n_pos<20 功效不足"))
    return len(pos), a, ci, ok


def main():
    if len(sys.argv) >= 2:
        d = Path(sys.argv[1])
    else:
        d = sorted(ROOT.glob("runs/early-probes/009-mechanism-library/*S2e-real100b"))[-1]
    recs = load_records(d)
    eff = [r for r in recs if r.get("effective")]
    print("目录 %s" % d.name)
    print("题数 %d / 有效 %d" % (len(recs), len(eff)))
    print()
    print("=" * 126)
    print("【主读数】函数级（预注册口径）")
    print("=" * 126)
    n1, a1, ci1, ok1 = report("全体", func_rows(eff))
    print()
    print("位置分层（函数级）:")
    n_f1, _, _, ok_f1 = report("  仅 F1", func_rows(eff, max_pos=1))
    n_nf1, _, _, ok_nf1 = report("  仅 F2 及以后", func_rows(eff, min_pos=2))
    print()
    print("=" * 126)
    print("【敏感性】对级（单位不独立，仅供参考）")
    print("=" * 126)
    n2, a2, ci2, ok2 = report("全体(对级)", pair_rows(eff))
    print()
    print("单位对照：函数级 n_pos=%d  vs  对级 n_pos=%d  (倍比 %.2f)"
          % (n1, n2, n2 / max(1, n1)))
    print("按门槛（函数级 n_pos>=20 才报 AUC）：全体 %s / 仅F1 %s / 仅F2+ %s"
          % ("可报" if ok1 else "功效不足",
             "可报" if ok_f1 else "功效不足",
             "可报" if ok_nf1 else "功效不足"))
    print("=" * 126)
    return 0


if __name__ == "__main__":
    sys.exit(main())