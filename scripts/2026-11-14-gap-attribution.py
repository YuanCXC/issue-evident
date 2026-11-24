# -*- coding: utf-8 -*-
"""K=10 差距归因：检索漏掉 vs 排序没放出 + 完美排序 oracle 上界。

用曲面 rows.jsonl（各窗口的 gold_in_window / hits）+ int2 gold。
零模型、零重跑、不重建池。

对每个 file_window 与 K：
  窗口内 gold G_w            = 候选宇宙的乐观上界（假设无剔除损失）
  oracle 上界               = Σ_i min(g_i, K) / 372  （完美排序把窗口内 gold 排最前）
  检索序实际                = Σ_i hits_i(K) / 372
  检索漏掉                 = (372 - G_w) / 372
  排序没放出               = (oracle - 检索序实际) / 372
  预算/窗口内排序稀释       = 剩余

同时量化 exclude_tests 的潜在高估：gold 落在测试路径的数量。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation import gold as G
from src.index.file_index import is_test_path

SURF = ROOT / "runs/early-probes/009-mechanism-library/20261114T1900-window-budget-surface"
OUT = ROOT / "runs/locator/20261114T1530-p1-int2/budget-scan"
NL = chr(10)
KS = (6, 10, 20)


def main():
    surf = json.loads((SURF / "summary.json").read_text(encoding="utf-8"))
    rows = {}
    for l in (SURF / "rows.jsonl").open(encoding="utf-8"):
        l = l.strip()
        if l:
            d = json.loads(l)
            rows[d["iid"]] = d
    gm = G.load_gold(iids=list(rows))

    # 全仓 gold 里落在测试路径的数量（量化 exclude_tests 对 oracle 的潜在高估）
    all_gold = [tuple(t) for gt in gm.values() for t in gt.targets]
    n_test_gold = sum(1 for p, _q in all_gold if is_test_path(p))
    m_hist = Counter(len(gm[i].targets) for i in rows)

    out = {
        "meta": {
            "source": "surface rows + int2 gold；零模型、零重跑",
            "n_tasks": len(rows), "gold_total": len(all_gold),
            "n_gold_in_test_path": n_test_gold,
            "gold_per_task_hist": dict(sorted(m_hist.items())),
            "oracle_def": "Σ_i min(窗口内 gold 数, K) / 372，假设完美排序把窗口内 gold 全排到最前",
            "oracle_caveat": "乐观上界：未扣 exclude_tests 剔除的窗口内测试文件 gold；"
                             "15 窗口下瓶颈分解已证 C=0（无剔除损失），故方向可靠",
        },
        "by_window": {},
    }

    for w in (10, 15, 20, 30, 40, 50, 75, 100, 150, 200):
        sw = str(w)
        col = {}
        for k in KS:
            # 逐题 oracle：min(该题窗口内 gold 数, K)
            oracle_hits = 0
            for iid, r in rows.items():
                gi = r["per_window"][sw]["gold_in_window"]
                oracle_hits += min(gi, k)
            actual = sum(r["per_window"][sw]["hits"][str(k)] for r in rows.values())
            gwin = sum(r["per_window"][sw]["gold_in_window"] for r in rows.values())
            col[str(k)] = {
                "window_gold": gwin,
                "retrieval_missed": len(all_gold) - gwin,
                "retrieval_missed_rate": round((len(all_gold) - gwin) / len(all_gold), 6),
                "oracle_hits": oracle_hits,
                "oracle_micro_recall": round(oracle_hits / len(all_gold), 6),
                "actual_hits": actual,
                "actual_micro_recall": round(actual / len(all_gold), 6),
                "ranking_not_surfaced": oracle_hits - actual,
                "ranking_gap_rate": round((oracle_hits - actual) / len(all_gold), 6),
            }
        out["by_window"][sw] = col

    (OUT / "gap-attribution.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print("gold_total=%d  gold 在测试路径=%d  每题 m 分布=%s"
          % (len(all_gold), n_test_gold, dict(sorted(m_hist.items()))))
    print("")
    for k in KS:
        print("=== K=%d ===" % k)
        print("%-8s %10s %10s %10s %10s %10s" % (
            "window", "检索漏掉", "oracle", "检索序实际", "排序未放出", "排序占比"))
        for w in (10, 15, 20, 30, 40, 50, 75, 100, 150, 200):
            c = out["by_window"][str(w)][str(k)]
            gap = c["ranking_gap_rate"]
            miss = c["retrieval_missed_rate"]
            share = round(gap / (gap + miss), 4) if (gap + miss) else None
            print("%-8d %10.4f %10.4f %10.4f %10.4f %10s" % (
                w, miss, c["oracle_micro_recall"], c["actual_micro_recall"], gap, share))
        print("")

    # 生产点：15 窗口 / K=10
    c = out["by_window"]["15"]["10"]
    print("生产点（15 窗口 / K=10）：")
    print("  检索漏掉 %.4f（96 个窗口外 gold）" % c["retrieval_missed_rate"])
    print("  完美排序上界 %.4f" % c["oracle_micro_recall"])
    print("  检索序实际 %.4f" % c["actual_micro_recall"])
    print("  排序未放出 %.4f（%.1f%% 的剩余差距来自排序）" % (
        c["ranking_gap_rate"],
        100 * c["ranking_gap_rate"] / (c["ranking_gap_rate"] + c["retrieval_missed_rate"])))
    print("")
    print("写出 gap-attribution.json")


if __name__ == "__main__":
    main()
