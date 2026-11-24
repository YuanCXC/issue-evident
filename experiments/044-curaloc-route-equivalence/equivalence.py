"""044 的等效性检验：在「可容忍损失 Δ」下，哪条路能删。

## 为什么不能用「p ≥ 0.05 就算等效」

那是「没测出差异」，样本不够时任何两路都「等效」。
正确的等效性检验要**预设一个不可接受的损失 Δ**，并检验「亏得超过 Δ」这个假设。

## 做法：McNemar 版的单侧等效性检验

对每一臂（相对 `A0_four`）：

    b = A0 命中、该臂不命中
    c = A0 不命中、该臂命中（理论上多为 0，删路不应新增）
    net = c - b            （必为负或 0）

零假设 `H0: 真实差异 ≥ -Δ`（即「亏得没超过 Δ」，可删）
备择 `H1: 真实差异 < -Δ`（即「确实亏超过 Δ」，不能删）

用**精确二项检验**在 `b + c` 上算单侧 p：
    p = P(Binomial(b+c, 0.5) ≥ b)   当 b > c

判据：
- `p < 0.05` → 能证明亏超 Δ → **不能删**
- `p ≥ 0.05` → 没能证明亏超 Δ → 在 Δ 下**可删**

## Δ 取四个值同时报

| Δ | 占 372 的比例 | 含义 |
|---:|---:|---|
| 0 | 0% | 任何损失都不接受 |
| 5 | 1.3% | 可接受 5 个 gold |
| 10 | 2.7% | 可接受 10 个 |
| 20 | 5.4% | 可接受 20 个 |

**不预先挑一个**，因为这是业务判断，不是统计判断。

## 一个额外硬约束

`complete`（该题所有 gold 全部命中）掉超过 5% 时，即使 gold 在 Δ 内也不建议删。
这是比计数更硬的指标：gold −3 可能只是零星损失，`complete` −10 说明成批失效。

用法：
    py -3.12 experiments/044-curaloc-route-equivalence/equivalence.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "runs/s1-file-selection/044-curaloc-route-equivalence"
KS = (1, 3, 5, 10)
BASE = "A0_four"
ARMS = ("A1_no_content", "A2_no_path", "A3_no_symbol", "A4_no_prf",
        "B1_two_cp", "B2_two_cs", "B3_two_ps", "B4_single_content",
        "B5_single_symbol", "F0_function")
DELTAS = (0, 5, 10, 20)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def binom_upper(b, n):
    """单侧精确二项：P(X >= b | n, 0.5)。"""
    if n == 0:
        return 1.0
    return sum(math.comb(n, i) for i in range(b, n + 1)) / 2 ** n


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    records = [r for r in rows(RUN / args.run_id / "rows.jsonl") if r.get("hits")]
    total = sum(len(r["gold_keys"]) for r in records)
    print(f"tasks {len(records)}  gold {total}")
    print(f"Δ 网格：{list(DELTAS)}（占 gold 的 "
          f"{[round(d / total * 100, 1) for d in DELTAS]}%）\n")

    rows_out = {}
    for arm in ARMS:
        b = c = 0
        base_n = alt_n = 0
        base_complete = alt_complete = 0
        for r in records:
            base = {tuple(x) for x in r["hits"][BASE]}
            alt = {tuple(x) for x in r["hits"][arm]}
            base_n += len(base)
            alt_n += len(alt)
            b += len(base - alt)
            c += len(alt - base)
            base_complete += r["arms"][BASE]["complete"]
            alt_complete += r["arms"][arm]["complete"]
        net = alt_n - base_n
        n = b + c

        entry = {"base": base_n, "alt": alt_n, "b": b, "c": c, "net": net,
                 "base_complete": base_complete, "alt_complete": alt_complete,
                 "complete_delta": alt_complete - base_complete, "by_delta": {}}

        line = (f"  {arm:<20s} gold {base_n} → {alt_n}（{net:+d}）"
                f"  complete {base_complete} → {alt_complete}"
                f"（{alt_complete - base_complete:+d}）\n"
                f"  {'':<20s} b={b}(既有丢失) c={c}(新增)  净损失 {b - c}  ")
        for delta in DELTAS:
            # 判据分两层，**不可混用**：
            #
            # 第一层（点估计，硬判据）：观测到的净损失 b - c 是否已经超过 Δ。
            #   超过 → 直接判「不能删」，不看 p 值。这一层保证「亏了 15 个
            #   却因为样本不够显著而被判可删」这种荒谬结果不会出现。
            #
            # 第二层（统计，软判据）：净损失未超 Δ 时，检验「真实损失是否可能
            #   超过 Δ」。单侧精确二项：P(Binomial(b+c, 0.5) >= k)，k = Δ + c + 1。
            #   p < 0.05 → 有证据说真实损失超过 Δ → 不能删。
            #   p >= 0.05 → 没能证明超过 Δ → 在 Δ 口径下可删。
            observed = b - c
            k = delta + c + 1
            if observed > delta:
                p = binom_upper(k, n) if k <= n else 1.0
                proven = True
                reason = "观测净损失已超 Δ"
            elif k > n or b < k:
                p = 1.0
                proven = False
                reason = "观测净损失未超 Δ，且样本不足以证伪"
            else:
                p = binom_upper(k, n)
                proven = p < 0.05
                reason = "统计上可证真实损失超 Δ" if proven else "未证真实损失超 Δ"
            complete_ok = (alt_complete - base_complete) >= -0.05 * base_complete
            removable = (not proven) and complete_ok
            entry["by_delta"][str(delta)] = {"threshold_b": k, "observed_net_loss": observed,
                                             "p": round(p, 6), "proven_loss": proven,
                                             "complete_ok": complete_ok,
                                             "removable": removable, "reason": reason}
            mark = "可删" if removable else "不可删"
            line += f"  Δ{delta}:{mark}(p={p:.3f})"
        rows_out[arm] = entry
        print(line)

    print("\n=== 判读（按 Δ）===")
    for delta in DELTAS:
        ok = [a for a in ARMS if rows_out[a]["by_delta"][str(delta)]["removable"]]
        print(f"  Δ={delta}（可容忍 {delta} 个 gold）可删的臂："
              f"{ok if ok else '无'}")

    print("\n=== complete 的独立约束 ===")
    print("  按「complete 不得掉超过 5%」，以下臂就算 gold 在 Δ 内也不能删：")
    blocked = [a for a in ARMS
               if rows_out[a]["complete_delta"] < -0.05 * rows_out[a]["base_complete"]]
    print(f"  {blocked if blocked else '无'}")

    out = RUN / args.run_id / "equivalence.json"
    out.write_text(json.dumps({"tasks": len(records), "gold": total,
                               "deltas": list(DELTAS), "arms": rows_out},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
