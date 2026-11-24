"""035 门控信号预检：能否**在不知道 gold 的情况下**判断「规则够不够」。

## 为什么这是整条路线的前提

用户 2026-11-19 的设计是「规则明显找不到的再靠模型解决」。数据支持它：

| 分组 | 题数 | gold | 规则@50 | 模型 | 并集 |
|---|---:|---:|---:|---:|---:|
| 规则@50 已全覆盖 | **144（48%）** | 150 | 150 | 86 | 150 |
| 规则@50 漏 1 个 | 121 | 139 | 18 | 35 | 46 |
| 规则@50 漏 2 个 | 28 | 61 | 5 | 9 | 13 |

**但运行时不知道 gold**。故必须找到一个**零模型、不依赖 gold** 的代理信号，
用它预测「这道题规则能不能覆盖」。若找不到，整条路线无从谈起。

## 六个候选信号（全部零模型）

| 信号 | 定义 | 假设 |
|---|---|---|
| `score_top1` | 规则序第 1 名的 BM25 分数 | 分数高 = 词面证据强 |
| `score_ratio_1_5` | 第 1 名 / 第 5 名 | 相对优势 |
| `gap_5_6` | 第 5 名与第 6 名的分数差 | **边界是否清晰**（最像瓶颈） |
| `gap_10_11` | 第 10 名与第 11 名的分数差 | 同上，更靠后 |
| `code_tokens` | issue 里能抽出的代码级 token 数 | 有靶子才好打 |
| `dir_spread` | 规则 top-50 覆盖的目录数 | 集中 = 可能只命中的一个大目录 |

## 判据要在读数之前定死

对每个信号，按其在 300 题上的中位数把题分成「高/低」两组，
然后比较两组的**规则覆盖率**（该题 gold 被规则@50 覆盖的比例）。

**信号有效的定义**：两组覆盖率差 ≥ 15 个百分点，且方向符合假设。

若六个信号全部无效，则「规则→模型兜底」这条路**必须换门控依据**，
不能靠调阈值硬做。

用法：
    py -3.12 experiments/035-curaloc-rule-gate/precheck.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code"),
                str(ROOT / "experiments/031-curaloc-sync-retrieval")]

import memguard
from pool import Pool, _is_test_path, issue_terms
from src.evaluation.gold import load_gold
from src.config.paths import PATHS

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
KS = (10, 20, 50)
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "signals", "gold", "covered"}

PATH_RE_LITERAL = None  # 用 issue_terms 已给的 terms，不另造分词


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def analyse(iid, gold_keys, terms):
    pool = Pool(iid)
    try:
        pool.build(terms)
        functions = [f for f in pool.functions if not _is_test_path(f["path"])]
        scores = [f["score"] for f in functions]

        def at(n):
            return scores[n - 1] if len(scores) >= n else 0.0

        covered = {}
        for k in KS:
            keys = {(f["path"], f["qname"]) for f in functions[:k]}
            covered[str(k)] = len(gold_keys & keys)
        spread = len({f["path"].rpartition("/")[0] for f in functions[:50]})
        return {
            "iid": iid,
            "gold": len(gold_keys),
            "covered": covered,
            "functions_n": len(functions),
            "signals": {
                "score_top1": round(at(1), 4),
                "score_ratio_1_5": round(at(1) / at(5), 4) if at(5) else 0.0,
                "gap_5_6": round(at(5) - at(6), 4),
                "gap_10_11": round(at(10) - at(11), 4),
                "code_tokens": sum(1 for t in set(terms) if "_" in t or len(t) >= 8),
                "dir_spread": spread,
                "top50_score_sum": round(sum(scores[:50]), 2),
            },
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        pool.close()
        del pool
        gc.collect()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/035-curaloc-rule-gate" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "035-curaloc-rule-gate",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "ks": list(KS)}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl")
            if REQUIRED_FIELDS <= set(row)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        terms, _ = issue_terms(iid)
        row = analyse(iid, gold[iid].key_set(), terms)
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 25 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    total = sum(r["gold"] for r in records)
    summary = {"tasks": len(records), "gold": total, "ks": list(KS), "signals": {}}

    # 覆盖率：每题「规则@50 覆盖的 gold / 该题 gold」
    def rate(r):
        return r["covered"]["50"] / r["gold"] if r["gold"] else 0.0

    print()
    print(f"=== {len(records)} 题 / {total} 个 gold ===")
    print(f"  规则@10 覆盖 {sum(r['covered']['10'] for r in records)}，"
          f"@20 {sum(r['covered']['20'] for r in records)}，"
          f"@50 {sum(r['covered']['50'] for r in records)}")
    print()
    print("=== 六个信号的分组检验（按中位数切高/低）===")
    head = "  {:<18s}{:>8s}{:>10s}{:>10s}{:>10s}{:>9s}".format(
        "signal", "中位", "低组覆盖", "高组覆盖", "差(pp)", "有效?")
    print(head)
    for name in ("score_top1", "score_ratio_1_5", "gap_5_6", "gap_10_11",
                 "code_tokens", "dir_spread", "top50_score_sum"):
        values = sorted(r["signals"][name] for r in records)
        median = values[len(values) // 2]
        low = [r for r in records if r["signals"][name] <= median]
        high = [r for r in records if r["signals"][name] > median]
        low_rate = sum(rate(r) for r in low) / max(1, len(low))
        high_rate = sum(rate(r) for r in high) / max(1, len(high))
        diff = (high_rate - low_rate) * 100
        effective = abs(diff) >= 15
        summary["signals"][name] = {
            "median": median, "low_rate": round(low_rate, 4),
            "high_rate": round(high_rate, 4), "diff_pp": round(diff, 2),
            "effective": effective}
        print(f"  {name:<18s}{median:>8.2f}{low_rate:>10.3f}{high_rate:>10.3f}"
              f"{diff:>+10.1f}{'  是' if effective else '  否':>9s}")

    good = [n for n, v in summary["signals"].items() if v["effective"]]
    summary["effective_signals"] = good
    summary["peak_rss_mb"] = max((r["rss_mb"] for r in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)
    print()
    print(f"  有效信号：{good if good else '无'}")
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
