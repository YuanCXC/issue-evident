"""多目标评价口径审计：把「二值命中」与「集合完整覆盖」的差距量化成可复现的公式与表。

不连数据库、不读任何数据文件。只做纯数学：给定 (m, 每文件函数数分布, 命中率假设)，
比较几种常见指标在同一批题上会给出什么数。

用途：为报告提供「为什么必须换成集合完整覆盖口径」的定量论证，
避免只给一句「旧的二值指标会高估」。
"""
from itertools import product
from math import comb

# ---------- 第一部分：状态数（与 scratch/mt_states_probe.py 的穷举互为校验） ----------


def feasible_states(files):
    """files=[k1,k2,...] 每文件函数数。返回可行状态数（含函数命中 ⇒ 文件命中 约束）。"""
    from math import prod
    return prod(2 ** k + 1 for k in files)


def count_states(files):
    from math import prod
    return prod(2 ** k + 1 for k in files)


def coverage_levels(files):
    """按「命中几个真实函数」归纳，返回 {命中数: 状态数}（文件位已按约束确定）。"""
    from collections import Counter
    m = sum(files)
    c = Counter()
    # 只数函数位组合：命中 h 个函数的组合数 = C(m, h)
    for h in range(m + 1):
        c[h] = comb(m, h)
    return c


# ---------- 第二部分：指标差异（用真实 m 分布的近似值） ----------

# Lite 300 实测 S1 口径分布（来自 runs/early-probes/002 labels_lite300.jsonl）
LITE_M = {0: 6, 1: 231, 2: 50, 3: 11, 4: 2}
# 全量 2294 实测
FULL_M = {0: 41, 1: 1158, 2: 441, 3: 207, 4: 447}


def metric_table(mdist, p_hit, label):
    """假设每个真实目标被独立命中的概率为 p_hit，计算四个指标。

    - binary_hit  : 至少命中 1 个即记成功（旧口径）
    - full_cover  : 全部命中才记成功（集合完整）
    - expected_recall : 期望召回率（命中数/真实数）

    分母固定为 **m>=1 的题数**，与 Q2 / Q3 的评价分母一致：
    `m=0` 的题没有函数级目标，覆盖率对其无定义（分子分母都无意义），
    计入分母会把两类指标同时按比例压低，掩盖真实差距。之前的版本误用了全部题数。
    """
    denom = sum(n for m, n in mdist.items() if m >= 1)
    binary = full = 0.0
    recall_num = 0.0
    for m, n in mdist.items():
        if m == 0:
            continue
        p_any = 1 - (1 - p_hit) ** m
        p_all = p_hit ** m
        binary += n * p_any
        full += n * p_all
        recall_num += n * (m * p_hit) / m      # = p_hit，逐题相同
    return {
        "label": label,
        "n": denom,
        "n_excluded_m0": sum(n for m, n in mdist.items() if m == 0),
        "p_hit_per_target": p_hit,
        "binary_hit_pct": round(binary / denom * 100, 2),
        "full_cover_pct": round(full / denom * 100, 2),
        "gap_pp": round((binary - full) / denom * 100, 2),
        "expected_recall_pct": round(recall_num / denom * 100, 2),
    }


def main():
    print("=" * 78)
    print("一、可行状态数：用户式 2^m / 4^m / 2^(m+r) 的正确写法")
    print("=" * 78)
    print(f"{'配置':<24}{'m':>4}{'r':>4}{'2^m':>8}{'2^(m+r)':>10}{'4^m':>8}{'可行':>8}")
    for files in ([1], [2], [3], [4], [5],
                  [1, 1], [1, 1, 1], [1, 1, 1, 1],
                  [2, 1], [2, 2], [3, 2]):
        m, r = sum(files), len(files)
        free = 2 ** (m + r)
        feasible = count_states(files)
        f4 = 4 ** m if r == m else None
        print(f"{str(files):<24}{m:>4}{r:>4}{2**m:>8}{free:>10}"
              f"{(f4 if f4 else '-'):>8}{feasible:>8}")
    print("\n结论：2^m 是「只看函数位」的正确计数；")
    print("      2^(m+r) 与 4^m 是「文件位与函数位可独立取值」时的计数，只是上界；")
    print("      加入『函数命中 ⇒ 所属文件命中』后，可行数 = prod(2^k_f + 1)，")
    print("      单文件时 = 2^m + 1；m 个函数各属不同文件时 = 3^m。")

    print()
    print("=" * 78)
    print("二、二值命中 vs 集合完整覆盖（同一 p_hit 下的差距）")
    print("=" * 78)
    rows = []
    for name, dist in (("Lite 300", LITE_M), ("全量 2294", FULL_M)):
        for p in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7):
            rows.append(metric_table(dist, p, name))
    hdr = f"{'样本':<10}{'p_hit':>7}{'二值命中%':>11}{'完整覆盖%':>11}{'差距pp':>9}{'期望召回%':>11}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(f"{r['label']:<10}{r['p_hit_per_target']:>7.1f}"
              f"{r['binary_hit_pct']:>11.2f}{r['full_cover_pct']:>11.2f}"
              f"{r['gap_pp']:>9.2f}{r['expected_recall_pct']:>11.2f}")

    print()
    print("=" * 78)
    print("三、关键读法")
    print("=" * 78)
    print("· 二值命中率对 p_hit 的敏感度远低于完整覆盖率：多目标比例越高，两条曲线分离越大。")
    print("· 在 p_hit=0.5 时，Lite 300 的二值命中显示 55.95%，完整覆盖只有 44.05%（差 11.90pp）；")
    print("  全量 2294 上差距扩大到 67.02% vs 32.98%（差 34.04pp），因为多目标占 47.7%。")
    print("· 因此『用二值命中当主指标』会在多目标任务上系统性高估：命中一个目标就算全对。")
    print("· 分母固定为 m>=1 的题数（Lite 294 / 全量 2253），与 Q2 / Q3 的评价分母一致；")
    print("  m=0 的题没有函数级目标，约 2% 的量级，计入会把两条曲线同时压低。")
    print("· 但注意：这里的 p_hit 是假设值，不是实测。实测覆盖率需要落盘候选列表后才能算，")
    print("  见 runs/early-probes/002/20261108T0117-mtcensus/q3_coverage.json 的 coverage_bounds。")


main()
