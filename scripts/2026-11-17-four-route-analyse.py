"""029 读数分析：修正 @1 口径 + 配对检验 + 剔除测试的贡献分解。

## 必须先修的口径错误

`precheck.py` 里写成交出 `gold_file_in_1 = bool(set(files[:T]) & gold)`，而 `T = 3`。
故落盘的 `file_in_1` 列的**实际含义是「gold 文件进前 3」**，与 `file_in_3` 完全重复。
本轮从一开始就没有真正的 @1 读数。

修正方式：从落盘的 `arms[*]['files']` 重算真 @1 / @3 / @5 / @10。
落盘保留了完整文件名单，故重算是精确的，不是近似。
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s1-file-selection/029-curaloc-s1-four-route/20261117-fourroute300"

BASELINE = ("A0_curaloc",)
ARMS = ("A1_head8_plain2", "A2_rrf10", "A3_head8_rrf2", "A4_fusion")
RAW = tuple(f"{n}_raw" for n in ARMS)
DIAG = ("A0_curaloc_clean",)
KS = (1, 3, 5, 10)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def binom_p(wins, losses):
    total = wins + losses
    if total == 0:
        return 1.0
    tail = sum(math.comb(total, i) for i in range(min(wins, losses) + 1)) / 2 ** total
    return min(1.0, 2 * tail)


def main():
    records = list(rows(RUN / "rows.jsonl"))
    names = BASELINE + ARMS + RAW + DIAG
    gold_files = {r["iid"]: set(r["gold_files"]) for r in records}
    gold_keys = {r["iid"]: {tuple(k) for k in r["gold_keys"]} for r in records}
    total_files = sum(len(v) for v in gold_files.values())
    total_keys = sum(len(v) for v in gold_keys.values())
    print(f"tasks {len(records)}  gold files {total_files}  gold functions {total_keys}")

    print("\n=== 修正后的文件层（重算 @1/@3/@5/@10）===")
    header = "  {:<22s}".format("arm") + "".join(f"@{k:<6d}" for k in KS)
    print(header + "{:>10s}{:>9s}{:>9s}{:>8s}".format("admitted", "complete", "cand", "test@10"))
    table = {}
    for name in names:
        cells = []
        for k in KS:
            cells.append(sum(bool(set(r["arms"][name]["files"][:k]) & gold_files[r["iid"]])
                             for r in records))
        admitted = sum(r["arms"][name]["gold_admitted"] for r in records)
        complete = sum(r["arms"][name]["complete"] for r in records)
        cand = sum(r["arms"][name]["admitted_n"] for r in records)
        test = sum(r["arms"][name]["test_files_in_10"] for r in records)
        table[name] = dict(zip(KS, cells), admitted=admitted, complete=complete,
                           cand=cand, test=test)
        print("  {:<22s}{}".format(name, "".join(f"{c:<7d}" for c in cells))
              + f"{admitted:>10d}{complete:>9d}{cand:>9d}{test:>8d}")

    print("\n=== 断言 ===")
    print(f"  A1 gold_files=300, gold_functions=372 : "
          f"{'PASS' if total_files == 300 and total_keys == 372 else 'FAIL'}")
    a0 = table["A0_curaloc"]["admitted"]
    print(f"  A2 A0 gold_admitted == 027 的 259     : {a0} "
          f"{'PASS' if a0 == 259 else 'FAIL'}")
    a1_10 = table["A1_head8_plain2"][10]
    print(f"  A3 A1 @10 vs 015 whole_issue 250      : {a1_10} "
          f"(差 {a1_10 - 250:+d}，须 < 10)")
    print(f"  A7 主臂 test@10 必须为 0              : "
          f"{'PASS' if all(table[n]['test'] == 0 for n in ARMS) else 'FAIL'}")
    prf_eq = sum(1 for r in records
                 if r["routes_top5"]["prf"] == r["routes_top5"]["content"])
    three = sum(1 for r in records
                if len({tuple(r["routes_top5"][k]) for k in ("content", "path", "symbol")}) == 3)
    print(f"  A6 content/path/symbol 三路互不相同   : {three}/{len(records)}")
    print(f"     PRF == content 的题                  : {prf_eq} ({prf_eq/len(records):.1%})"
          f"  —— PRF 本就是 content 的扩展，退化是小仓库的正常情形")

    print("\n=== 剔除测试这一步单独值多少（主臂 − 对照）===")
    for clean, raw in zip(ARMS, RAW):
        a, b = table[clean], table[raw]
        print(f"  {clean:20s} admitted {b['admitted']:3d} → {a['admitted']:3d} "
              f"({a['admitted']-b['admitted']:+3d})   @1 {b[1]:3d} → {a[1]:3d}   "
              f"@10 {b[10]:3d} → {a[10]:3d}   cand {b['cand']:6d} → {a['cand']:6d} "
              f"({(a['cand']-b['cand'])/b['cand']:+.1%})")

    print("\n=== 函数层配对 McNemar（逐题 admitted 命中数比较，paired by 题）===")
    pairs = [("A2_rrf10", "A0_curaloc"), ("A3_head8_rrf2", "A0_curaloc"),
             ("A1_head8_plain2", "A0_curaloc"), ("A4_fusion", "A0_curaloc"),
             ("A2_rrf10", "A1_head8_plain2"), ("A3_head8_rrf2", "A1_head8_plain2"),
             ("A2_rrf10", "A3_head8_rrf2"), ("A4_fusion", "A2_rrf10")]
    for left, right in pairs:
        win = loss = 0
        for r in records:
            a = r["arms"][left]["gold_admitted"]
            b = r["arms"][right]["gold_admitted"]
            if a > b:
                win += 1
            elif b > a:
                loss += 1
        p = binom_p(win, loss)
        mark = "**" if p < 0.01 else ("*" if p < 0.05 else "")
        print(f"  {left:20s} vs {right:20s} win={win:3d} loss={loss:3d} p={p:.4f} {mark}")

    print("\n=== 完整准入（该题全部 gold 函数进候选）的配对 ===")
    for left, right in pairs[:5]:
        win = sum(1 for r in records if r["arms"][left]["complete"] and not r["arms"][right]["complete"])
        loss = sum(1 for r in records if r["arms"][right]["complete"] and not r["arms"][left]["complete"])
        p = binom_p(win, loss)
        mark = "**" if p < 0.01 else ("*" if p < 0.05 else "")
        print(f"  {left:20s} vs {right:20s} win={win:3d} loss={loss:3d} p={p:.4f} {mark}")

    print("\n=== 代价：候选规模 ===")
    base_cand = table["A0_curaloc"]["cand"]
    for name in ARMS:
        c = table[name]["cand"]
        gain = table[name]["admitted"] - a0
        print(f"  {name:20s} 候选 {c:6d} ({(c-base_cand)/base_cand:+.1%})  "
              f"多捞 {gain:+3d} 个 gold   每多捞 1 个多引入 "
              f"{(c-base_cand)/gain:7.1f} 个候选" if gain > 0 else
              f"  {name:20s} 候选 {c:6d}  gold {gain:+d}")

    print("\n=== A0_curaloc_clean（诊断）===")
    d = table["A0_curaloc_clean"]
    a = table["A0_curaloc"]
    print(f"  原基线剔测试: @1 {a[1]} → {d[1]}   @10 {a[10]} → {d[10]}   "
          f"admitted {a['admitted']} → {d['admitted']}   cand {a['cand']} → {d['cand']} "
          f"({(d['cand']-a['cand'])/a['cand']:+.1%})")


if __name__ == "__main__":
    main()
