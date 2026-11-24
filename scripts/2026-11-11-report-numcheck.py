"""报告数字复现自查：把报告里每个关键数从产物重新算一遍并比对。

为什么需要它
------------
报告里的数字来自十几个文件、不同批次、不同口径（函数级/对级、
全部记录/仅有效记录），**靠眼睛核对必然会串**。

本项目已发生过三次：
  1. 把 fg40（40 题轮）的函数体长度检验当成 real100b（100 题轮）的读数；
  2. n_judgments==0 报 15，但按全部记录口径是 22（漏了 7 条 fail:plan）；
  3. 截断疑似报 1 条，但该口径本身错误（tokens.output 是两次调用累计）。

用法
----
    python scripts/2026-11-11-report-numcheck.py

输出每一项的 (值, 来源文件, 字段, 过滤条件)，并给出 PASS/FAIL。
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

REAL = "S2e-real100b"
FG40 = "S2e-fg40"
PROBE = "position-probe"


def find(tag, exclude=None):
    ds = [d for d in sorted(ROOT.glob("runs/early-probes/009-mechanism-library/*" + tag))
          if not (exclude and exclude in d.name)]
    if not ds:
        return None
    return ds[-1]


def load(d):
    f = Path(d) / "tasks.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def func_rows(recs):
    """函数级行（预注册口径）。"""
    out = []
    for rec in recs:
        if not rec.get("effective"):
            continue
        per = {}
        for j in rec.get("judgments") or []:
            k = (j["path"], j["qname"])
            d = per.setdefault(k, {"is_gold": j["is_gold"], "v": 0.0})
            if j["verdict"] == "responsible" and j["verified"]:
                d["v"] = 1.0
        for k, d in per.items():
            out.append({"iid": rec["iid"], "is_gold": d["is_gold"], "v": d["v"]})
    return out


def pair_rows(recs):
    out = []
    for rec in recs:
        if not rec.get("effective"):
            continue
        for j in rec.get("judgments") or []:
            out.append({"iid": rec["iid"], "is_gold": j["is_gold"],
                        "v": 1.0 if (j["verdict"] == "responsible"
                                     and j["verified"]) else 0.0})
    return out


def main():
    d_real = find(REAL)
    if d_real is None:
        print("找不到 %s 运行目录" % REAL)
        return 2
    recs = load(d_real)
    eff = [r for r in recs if r.get("effective")]

    # 报告里声明过的数（写死在这里，与报告正文一一对应）
    claim = {}
    claim["n_tasks_total"] = (len(recs), 100)
    claim["n_effective"] = (len(eff), 75)
    claim["n_fail_incomplete"] = (sum(1 for r in recs
                                     if r.get("status") == "fail:incomplete"), 18)
    claim["n_fail_plan"] = (sum(1 for r in recs
                                 if r.get("status") == "fail:plan"), 7)
    claim["n_zero_judged_all"] = (sum(1 for r in recs
                                     if (r.get("n_judgments") or 0) == 0), 22)
    claim["n_zero_judged_excl_plan"] = (
        sum(1 for r in recs if (r.get("n_judgments") or 0) == 0
            and r.get("status") != "fail:plan"), 15)

    fr = func_rows(recs)
    pos = [r["v"] for r in fr if r["is_gold"]]
    neg = [r["v"] for r in fr if not r["is_gold"]]
    claim["func_n_pos"] = (len(pos), 27)
    claim["func_n_neg"] = (len(neg), 423)
    a = s2e.auc(pos, neg)
    claim["func_auc"] = (round(a, 4) if a is not None else None, 0.8156)
    ci, nv, ns = s2e.cluster_bootstrap_ci(fr, "v")
    claim["func_ci_lo"] = (round(ci[0], 4) if ci else None, 0.7141)
    claim["func_ci_hi"] = (round(ci[1], 4) if ci else None, 0.9106)
    # CI 必须连同 seed 一起可复现：与 summary.json 的持久化值核对
    sj = json.loads((Path(d_real) / "summary.json").read_text(encoding="utf-8"))
    saved_ci = sj.get("auc_ci_cluster") or [None, None]
    claim["summary_ci_lo"] = (saved_ci[0], 0.7141)
    claim["summary_ci_hi"] = (saved_ci[1], 0.9106)
    claim["bootstrap_seed"] = (s2e.BOOTSTRAP_SEED, 20261112)

    pr = pair_rows(recs)
    ppos = [r["v"] for r in pr if r["is_gold"]]
    pneg = [r["v"] for r in pr if not r["is_gold"]]
    claim["pair_n_pos"] = (len(ppos), 84)
    claim["pair_n_neg"] = (len(pneg), 1290)

    # 位置实验：只统计 v2 的两个批次
    probes = [d for d in sorted(ROOT.glob("runs/early-probes/009-mechanism-library/*" + PROBE))
              if d.name >= "20261110T055342"]
    precs = []
    for pd in probes:
        f = pd / "probe.jsonl"
        if f.exists():
            precs.extend(json.loads(l) for l in
                         f.read_text(encoding="utf-8").splitlines() if l.strip())
    claim["probe_records_v2"] = (len(precs), 72)

    print("=" * 92)
    print("报告数字复现自查")
    print("=" * 92)
    print("%-26s %-12s %-12s %-6s  %s"
          % ("项", "实算", "报告写", "结果", "来源"))
    print("-" * 92)
    src = {
        "n_tasks_total": "real100b/tasks.jsonl 行数",
        "n_effective": "同文件 effective==true",
        "n_fail_incomplete": "同文件 status",
        "n_fail_plan": "同文件 status",
        "n_zero_judged_all": "同文件 n_judgments==0",
        "n_zero_judged_excl_plan": "同文件 n_judgments==0 且非 fail:plan",
        "func_n_pos": "函数级聚合（effective 题）",
        "func_n_neg": "函数级聚合（effective 题）",
        "func_auc": "函数级 AUC",
        "func_ci_lo": "聚类 bootstrap 1000 次",
        "func_ci_hi": "聚类 bootstrap 1000 次",
        "pair_n_pos": "对级聚合",
        "pair_n_neg": "对级聚合",
        "summary_ci_lo": "summary.json auc_ci_cluster[0]",
        "summary_ci_hi": "summary.json auc_ci_cluster[1]",
        "bootstrap_seed": "脚本 BOOTSTRAP_SEED 常量",
        "probe_records_v2": "position-probe 的 v2 两批",
    }
    fails = 0
    for k, (got, want) in claim.items():
        ok = (got == want)
        if not ok:
            fails += 1
        print("%-26s %-12s %-12s %-6s  %s"
              % (k, got, want, "PASS" if ok else "**FAIL**", src.get(k, "")))
    print("-" * 92)
    print("字段口径核查：")
    print("  truncation_suspect 应报不可测（tokens.output 是两次调用累计）")
    ts_vals = [(r.get("tokens") or {}).get("output", 0) for r in recs]
    over = [v for v in ts_vals if (v or 0) >= 1950]
    print("  output>=1950 的记录数 %d（这些**不能**判为截断）" % len(over))
    print()
    if fails:
        print("**FAIL：%d 项与报告不符，报告需修**" % fails)
        return 1
    print("PASS：报告中 %d 个关键数全部可从产物复现" % len(claim))
    return 0


if __name__ == "__main__":
    sys.exit(main())