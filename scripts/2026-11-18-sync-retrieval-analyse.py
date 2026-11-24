"""031 读数分析：全仓函数序的覆盖曲线 + 对 030 那两段缺口的交叉覆盖。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300"
FUNNEL = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300"
KS = (10, 20, 50, 100, 200, 400)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    records = list(rows(RUN / "rows.jsonl"))
    total = sum(len(r["gold"]) for r in records)
    print(f"tasks {len(records)}  gold {total}")

    print("\n=== 断言 ===")
    print(f"  A1 gold 合计 = {total}  {'PASS' if total == 372 else 'FAIL'}")
    w2 = sum(len(r["w2"]) for r in records)
    w1 = sum(len(r["w1"]) for r in records)
    print(f"  A3 W2 窗口 gold = {w2} vs HTML 的 276  "
          f"(差 {w2 - 276:+d})")
    mono = all(records[0]["top"][str(KS[0])] is not None
               and sum(len(r["top"][str(a)]) for r in records)
               <= sum(len(r["top"][str(b)]) for r in records)
               for a, b in zip(KS, KS[1:]))
    print(f"  A4 top@K 单调不减  {'PASS' if mono else 'FAIL'}")
    top400 = sum(len(r["top"]["400"]) for r in records)
    print(f"  A2 top@400 = {top400}，372 − 8 = 364  "
          f"{'PASS' if top400 >= 364 else 'FAIL'}")

    print("\n=== 覆盖曲线 ===")
    print(f"  {'K':>6s}{'原序':>8s}{'剔测试':>9s}{'占 372':>9s}")
    for k in KS:
        a = sum(len(r["top"][str(k)]) for r in records)
        b = sum(len(r["top_nontest"][str(k)]) for r in records)
        print(f"  {k:>6d}{a:>8d}{b:>9d}{a/total:>8.1%}")
    print(f"\n  W1 窗口（四路 RRF 前 15 文件）: {w1}  "
          f"文件命中 {sum(r['file_hit_w1'] for r in records)}/{len(records)}")
    print(f"  W2 窗口（函数序首现 15 文件） : {w2}  "
          f"文件命中 {sum(r['file_hit_w2'] for r in records)}/{len(records)}")

    print("\n=== 与 030 两段缺口的交叉 ===")
    # key 必须带 iid：12 个 (path, name) 在不同题间重复（如 `Collector.delete` 出现在两题），
    # 只用 (path, name) 做字典会静默丢掉 12 条记录。
    funnel = {(r["iid"], r["path"], r["name"]): r["stage"] for r in rows(FUNNEL / "rows.jsonl")}
    print(f"  funnel 记录 {len(funnel)}（应为 372；<372 说明 key 冲突）")
    assert len(funnel) == 372, "funnel key 冲突"

    def cover(stage, k):
        n = 0
        for r in records:
            hit = {(r["iid"], a, b) for a, b in map(tuple, r["top"][str(k)])}
            n += sum(1 for key, s in funnel.items() if s == stage and key in hit)
        return n

    todo = Counter(v for v in funnel.values())
    print(f"  030 的分层: {dict(todo)}")
    print(f"\n  {'层':22s}{'总量':>6s}" + "".join(f"{('@'+str(k)):>7s}" for k in (10, 20, 50, 100, 200)))
    for stage in ("L1_not_admitted", "L2_not_ordered", "L4_reaches_prompt"):
        cells = "".join(f"{cover(stage, k):>7d}" for k in (10, 20, 50, 100, 200))
        print(f"  {stage:22s}{todo[stage]:>6d}{cells}")

    print("\n=== W2 窗口是否被少数文件吃满 ===")
    ratios = []
    for r in records:
        files = r["w2_files"]
        if files:
            ratios.append(len(files))
    print(f"  W2 窗口文件数: min={min(ratios)} med={sorted(ratios)[len(ratios)//2]} max={max(ratios)}")
    print(f"  函数总数中位: {sorted(r['functions_n'] for r in records)[len(records)//2]}")
    print(f"  剔测试后中位: {sorted(r['nontest_n'] for r in records)[len(records)//2]}")


if __name__ == "__main__":
    main()
