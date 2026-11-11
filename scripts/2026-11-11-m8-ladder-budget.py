# -*- coding: utf-8 -*-
"""阶梯降级的正式核算：同一函数层 token 预算下，降级能换多少可见函数。

口径（全部实测，不估计）：
  每题 prompt 3,466 token（300 题实测 1,039,984 / 300）
  函数体占 prompt 30.2%（§4.16.7）
  读 6 个全文 -> 每个全文函数体平均 174.5 token
  压缩率：sig 0.138（§4.21.3 S4_calls 实测）、summary 0.30、name 0.05
  召回曲线用修好读序后的实测值（K=6/10/15/20/30）

零模型调用。
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "experiments/009-mechanism-library/code")
import ladder as L

PROMPT_TOK = 3466.0
BODY_SHARE = 0.302
READS = 6
FULL = PROMPT_TOK * BODY_SHARE / READS
BUDGET = READS * FULL

# 修好读序后的实测召回曲线（§4.22）
CURVE = {6: 25.9, 8: 34.7, 10: 37.4, 15: 41.5, 20: 42.9, 25: 45.3, 30: 47.4}


def interp(n):
    ks = sorted(CURVE)
    if n <= ks[0]:
        return CURVE[ks[0]]
    if n >= ks[-1]:
        return CURVE[ks[-1]]
    for i in range(len(ks) - 1):
        if ks[i] <= n <= ks[i + 1]:
            a, b = ks[i], ks[i + 1]
            return CURVE[a] + (CURVE[b] - CURVE[a]) * (n - a) / (b - a)
    return CURVE[ks[-1]]


PLANS = [
    ("现状：6 全文", 6, 0, 0),
    ("4 全文 + 6 签名", 4, 6, 0),
    ("4 全文 + 8 签名 + 2 摘要", 4, 8, 2),
    ("3 全文 + 8 签名 + 6 摘要", 3, 8, 6),
    ("3 全文 + 10 签名 + 10 摘要", 3, 10, 10),
    ("2 全文 + 10 签名 + 20 摘要", 2, 10, 20),
]

print("实测常数：每题 prompt %.0f tok，函数体占 %.1f%%，每个全文 %.1f tok" % (
    PROMPT_TOK, 100 * BODY_SHARE, FULL))
print("函数层预算 = %.0f tok（与现状相等，不增加）" % BUDGET)
print()
print("%-30s %5s %8s %9s %9s %9s" % ("配置", "函数数", "token", "相对预算", "召回", "vs 现状"))
base = interp(6)
rows = []
for name, f, s, m in PLANS:
    cost = f * L.COST_RATIO["full"] + s * L.COST_RATIO["sig"] + m * L.COST_RATIO["summary"]
    tok = cost * FULL
    n = f + s + m
    r = interp(n)
    rows.append((name, n, tok, r))
    print("%-30s %5d %8.0f %8.0f%% %8.1f%% %+8.1fpp" % (
        name, n, tok, 100 * tok / BUDGET, r, r - base))
print()
print("判读：")
print("  最省的一档（4全文+6签名）在 %.0f%% 预算下拿到 +%.1fpp。" % (
    100 * rows[1][2] / BUDGET, rows[1][3] - base))
print("  最激进的一档（2全文+10签名+20摘要）用 %.0f%% 预算拿到 +%.1fpp。" % (
    100 * rows[-1][2] / BUDGET, rows[-1][3] - base))
print()
print("风险（必须记下）：")
print("  1. 全文档从 6 降到 2-4，模型判断可能变差；判断质量必须真实模型测。")
print("  2. 召回曲线来自「读序修好」的模拟值，真实管线的读序尚未改。")