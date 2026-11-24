"""S2e 敏感性分析：检验「按回答率门槛剔除不完整题」是否引入偏置。

为什么需要这个
-----------------
S2e 的 8 题 smoke 显示：不完整不是连续分布，而是两极（6 题 100%、1 题 66.7%）。
说明「不完整」是特定失效模式（模型在长函数体尾部停住），**不是随机缺失**。
按门槛剔除这类题，剔除的样本会系统性偏向「读集合里有长函数」的题；
而函数体长度可能与「gold 是不是大函数」相关，进而系统性移走某一类 gold。

「剔除样本又不检验剔除的影响」是这类实验最常见的错误之一，故本脚本并排给两套：
  主分析      ：只算满足门槛的题（Lead 方案 B）
  敏感性分析  ：主分析 + 不完整题的**已答配对**（例如 7746 的那 12 对）
两者方向一致 -> 剔除没引入偏置；不一致 -> 以主分析为准，但须写明偏置风险。

另外报：被剔除题 vs 保留题的**函数体长度中位数**，用于直接检验「剔除是否与长度相关」。

用法
----
    python scripts/2026-11-11-m8-s2e-sensitivity.py <run-dir>
    python scripts/2026-11-11-m8-s2e-sensitivity.py runs/early-probes/009-mechanism-library/xxx-S2e-fg40
"""
from __future__ import annotations

import collections
import json
import math
import random
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

BOOTSTRAP_N = 1000
BOOTSTRAP_SEED = 20261112
CI_ALPHA = 0.05


def auc(pos, neg):
    if not pos or not neg:
        return None
    allv = [(s, 1) for s in pos] + [(s, 0) for s in neg]
    allv.sort()
    rs = 0.0
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        ar = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            if allv[k][1] == 1:
                rs += ar
        i = j + 1
    n1, n2 = len(pos), len(neg)
    if n1 == 0 or n2 == 0:
        return None
    return (rs - n1 * (n1 + 1) / 2.0) / (n1 * n2)


def cluster_bootstrap_ci(rows, key, n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED):
    by_task = collections.defaultdict(list)
    for r in rows:
        by_task[r["iid"]].append(r)
    iids = sorted(by_task)
    if not iids:
        return None, 0
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        pick = [rng.choice(iids) for _ in iids]
        pos, neg = [], []
        for iid in pick:
            for r in by_task[iid]:
                (pos if r["is_gold"] else neg).append(r[key])
        a = auc(pos, neg)
        if a is not None:
            vals.append(a)
    if not vals:
        return None, 0
    vals.sort()
    lo = vals[int(math.floor(CI_ALPHA / 2 * len(vals)))]
    hi = vals[int(math.ceil((1 - CI_ALPHA / 2) * len(vals))) - 1]
    return (lo, hi), len(vals)

def rows_from_records(records, include_incomplete=False):
    """从 tasks.jsonl 记录重建函数级行。

    include_incomplete=False -> 只取 effective 题（主分析）
    include_incomplete=True  -> 再加不完整题的**已答配对**（敏感性分析）
    """
    rows = []
    for rec in records:
        if rec.get("status") == "fail:plan":
            continue
        if not rec.get("effective") and not include_incomplete:
            continue
        js = rec.get("judgments") or []
        if not js:
            continue
        per_func = {}
        for j in js:
            k = (j["path"], j["qname"])
            d = per_func.setdefault(k, {"is_gold": j["is_gold"],
                                        "claimed_resp": 0.0,
                                        "verified_resp": 0.0})
            if j["verdict"] == "responsible":
                d["claimed_resp"] = 1.0
                if j["verified"]:
                    d["verified_resp"] = 1.0
        for d in per_func.values():
            rows.append({"iid": rec["iid"], "is_gold": d["is_gold"],
                         "claimed_resp": d["claimed_resp"],
                         "verified_resp": d["verified_resp"]})
    return rows


def stats(rows, key="verified_resp"):
    pos = [r[key] for r in rows if r["is_gold"]]
    neg = [r[key] for r in rows if not r["is_gold"]]
    a = auc(pos, neg)
    ci, n_valid = cluster_bootstrap_ci(rows, key)
    return {"auc": round(a, 4) if a is not None else None,
            "ci": [round(x, 4) for x in ci] if ci else None,
            "n_pos": len(pos), "n_neg": len(neg),
            "n_tasks": len({r["iid"] for r in rows}),
            "bootstrap_valid": n_valid}


def body_lens(records):
    """离线重建 world，取每题**读集合内**函数体长度（字符）。零 API 调用。

    为什么不从 tasks.jsonl 读：那个字段是在跑完之后才加的，
    运行中的进程已在启动时加载了旧脚本，中途改文件不会影响它。
    故这里用 P1World 重新读源码文件计算，结果等价且不依赖运行期字段。
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                           / "experiments/009-mechanism-library/code"))
    import pool as P0
    import p1_access as P1
    out = {}
    for rec in records:
        iid = rec.get("iid")
        order = rec.get("read_order") or []
        if not iid or not order:
            continue
        try:
            terms, _t = P0.issue_terms(iid)
            w = P1.P1World(iid)
            w.build(terms)
            by = {f["qname"]: f for f in w.all_functions()}
            lens = []
            for qn in order:
                f = by.get(qn)
                if not f:
                    continue
                try:
                    src = w.read_function(f, max_lines=200)
                except Exception:
                    src = ""
                if src:
                    lens.append(len(src))
            w.close()
            if lens:
                out[iid] = lens
        except Exception:
            continue
    return out


def median_of(vals):
    if not vals:
        return None
    vals = sorted(vals)
    n = len(vals)
    return (vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0)


def main():
    if len(sys.argv) < 2:
        print("用法: python %s <run-dir>" % Path(sys.argv[0]).name)
        return 2
    d = Path(sys.argv[1])
    tf = d / "tasks.jsonl"
    if not tf.exists():
        print("找不到 %s" % tf)
        return 2
    records = []
    for line in tf.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                records.append(json.loads(line))
            except Exception:
                pass

    ok = [r for r in records if r.get("effective")]
    bad = [r for r in records if not r.get("effective")]

    main_rows = rows_from_records(records, include_incomplete=False)
    sens_rows = rows_from_records(records, include_incomplete=True)

    m = stats(main_rows)
    s = stats(sens_rows)

    print("=" * 78)
    print("S2e 敏感性分析：剔除不完整题是否引入偏置")
    print("  运行目录 %s" % d.name)
    print("=" * 78)
    print()
    print("题数：总 %d / 满足门槛 %d / 被剔除 %d"
          % (len(records), len(ok), len(bad)))
    if bad:
        print("被剔除：")
        for r in bad:
            print("  %-32s %-16s 回答率 %s  缺 %s 对  缺gold %s"
                  % (r["iid"][:32], r.get("status"),
                     r.get("answer_rate"), r.get("n_missing_pairs"),
                     r.get("missing_gold_n")))
    print()
    print("-" * 78)
    print("%-34s %-12s %-18s %s" % ("", "AUC", "CI(cluster)", "n_pos/n_neg"))
    print("-" * 78)
    print("%-34s %-12s %-18s %s" % ("主分析（仅满足门槛）",
                                    m["auc"], m["ci"],
                                    (m["n_pos"], m["n_neg"])))
    print("%-34s %-12s %-18s %s" % ("敏感性（+不完整题已答对）",
                                    s["auc"], s["ci"],
                                    (s["n_pos"], s["n_neg"])))
    print("-" * 78)
    print()
    if m["auc"] is not None and s["auc"] is not None:
        diff = abs(m["auc"] - s["auc"])
        same_dir = ((m["auc"] - 0.5) * (s["auc"] - 0.5) > 0)
        print("两套 AUC 差 %.4f，方向%s"
              % (diff, "一致" if same_dir else "**不一致**"))
        if same_dir:
            print("  -> 剔除没有改变结论方向，主分析可信")
        else:
            print("  -> **剔除可能引入偏置**；以主分析为准，但报告须写明此风险")
    print()
    print("函数体长度中位数（剔除偏置的直接检验）：")
    BL = body_lens(records)
    ok_lens = [x for r in ok for x in (BL.get(r["iid"]) or [])]
    bad_lens = [x for r in bad for x in (BL.get(r["iid"]) or [])]
    mo = median_of(ok_lens)
    mb = median_of(bad_lens)
    print("  保留题中位数 %s (%d 个函数体) / 被剔除题 %s (%d 个)"
          % (mo, len(ok_lens), mb, len(bad_lens)))
    if mo and mb:
        ratio = mb / mo
        print("  比值 %.2f" % ratio)
        if ratio > 1.5 or ratio < 1 / 1.5:
            print("  -> **两者差异明显，剔除与函数体长度相关，须写明偏置风险**")
        else:
            print("  -> 差异不大，未见明显长度相关")
    print()
    out = d / "sensitivity.json"
    out.write_text(json.dumps({"main": m, "sensitivity": s,
                               "n_tasks": len(records),
                               "n_ok": len(ok), "n_bad": len(bad),
                               "median_body_len_ok": mo,
                               "median_body_len_bad": mb,
                               "excluded": [{"iid": r["iid"],
                                             "status": r.get("status"),
                                             "answer_rate": r.get("answer_rate")}
                                            for r in bad]},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print("产物 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())