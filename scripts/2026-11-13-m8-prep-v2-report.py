"""零调用汇总：读 scratch/prep_v2/rows.jsonl 出公平基线、成本与 oracle 上界。

为什么单独一个脚本
------------------
prep v2 建池耗时 23 分钟，汇总只是纯统计。把它拆出来，改口径/加指标时
不必重建池，也就不必再冒一次内存风险。

输入只有 rows.jsonl（每行一题，含 NFILE=2/3/5 的候选数、gold 位置、token 估算）。
**本脚本不建池、不读数据库、零模型调用。**
"""
from __future__ import annotations

import json
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "scratch/prep_v2/rows.jsonl"
K_LIST = (1, 3, 5, 10)


def load():
    rows = []
    with SRC.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main():
    if not SRC.exists():
        print("!! 缺", SRC)
        sys.exit(2)
    rows = load()
    files = sorted({int(k) for r in rows for k in r["by_nfile"]})
    print("题 %d   NFILE 档 %s" % (len(rows), files))
    print()

    out = {}
    for F in files:
        key = str(F)
        sel = [r for r in rows if r["by_nfile"].get(key, {}).get("gold_in_cand", 0) > 0]
        if not sel:
            continue
        gold_total = sum(r["by_nfile"][key]["gold_total"] for r in sel)
        g_in = sum(r["by_nfile"][key]["gold_in_cand"] for r in sel)
        ncand = [r["by_nfile"][key]["n_cand"] for r in sel]
        tdesc = [r["by_nfile"][key]["tok_with_desc"] for r in sel]
        tname = [r["by_nfile"][key]["tok_name_only"] for r in sel]

        block = {"n_tasks": len(sel), "gold_total": gold_total, "gold_in_cand": g_in,
                 "recall_cand": g_in / gold_total,
                 "cand_p10": sorted(ncand)[max(0, len(ncand) // 10)],
                 "cand_median": st.median(ncand), "cand_mean": st.mean(ncand),
                 "cand_max": max(ncand),
                 "tok_name_median": st.median(tname),
                 "tok_desc_median": st.median(tdesc),
                 "tok_desc_mean": st.mean(tdesc), "tok_desc_max": max(tdesc)}

        bm = {}
        for k in K_LIST:
            hit = sum(r["by_nfile"][key]["bm25_hits"][str(k)] for r in sel)
            bm[k] = {"hit": hit, "rate_in_cand": hit / max(1, g_in),
                     "rate_all_gold": hit / max(1, gold_total)}
        block["bm25"] = bm

        orc = {}
        for k in K_LIST:
            # 候选内完美挑选：每题最多贡献 min(gold_in_cand, k) 个命中
            orc[k] = sum(min(r["by_nfile"][key]["gold_in_cand"], k)
                         for r in sel) / max(1, gold_total)
        block["oracle_rate_all_gold"] = orc
        out[F] = block

        print("=" * 88)
        print("NFILE=%d   题 %3d   gold %3d（候选内 %3d, %.2f%%）"
              % (F, block["n_tasks"], gold_total, g_in, 100 * block["recall_cand"]))
        print("  候选数  p10 %d  中位 %d  均值 %.0f  最大 %d"
              % (block["cand_p10"], block["cand_median"], block["cand_mean"],
                 block["cand_max"]))
        print("  token  名-only 中位 %d   带描述 中位 %d  均值 %.0f  最大 %d"
              % (block["tok_name_median"], block["tok_desc_median"],
                 block["tok_desc_mean"], block["tok_desc_max"]))
        print()
        print("  %-4s %8s %14s %14s %12s" %
              ("K", "hit", "R(候选内)", "R(全部gold)", "oracle上界"))
        for k in K_LIST:
            b = bm[k]
            print("  %-4d %8d %13.2f%% %13.2f%% %11.2f%%"
                  % (k, b["hit"], 100 * b["rate_in_cand"],
                     100 * b["rate_all_gold"], 100 * orc[k]))
        print()

    dst = ROOT / "scratch/prep_v2/summary.json"
    dst.write_text(json.dumps({"n_tasks": len(rows),
                               "by_nfile": {str(k): v for k, v in out.items()}},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("写入", dst)


if __name__ == "__main__":
    main()
