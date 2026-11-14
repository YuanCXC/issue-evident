# -*- coding: utf-8 -*-
"""预算-召回曲线图：模型流程精确重建 vs 零调用检索序 vs 天花板 vs 外部最强基线。

数据源：runs/locator/20261114T1530-p1-int2/budget-scan/
  budget-scan.json（零调用 + 天花板）
  model-rank-rebuild.json（模型重建，300/300 逐位验证）
不调模型、不重跑。
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[1]
SCAN = ROOT / "runs/locator/20261114T1530-p1-int2/budget-scan"
OUT = ROOT / "outputs"
OUT.mkdir(parents=True, exist_ok=True)

# 中文字体（优先常见 Windows 字体）
cand = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "SimSun", "Arial Unicode MS"]
avail = {f.name for f in font_manager.fontManager.ttflist}
cn = next((f for f in cand if f in avail), None)
if cn:
    plt.rcParams["font.sans-serif"] = [cn]
plt.rcParams["axes.unicode_minus"] = False

zc = json.loads((SCAN / "budget-scan.json").read_text(encoding="utf-8"))
mr = json.loads((SCAN / "model-rank-rebuild.json").read_text(encoding="utf-8"))

ks = [r["K"] for r in zc["k_curve"]]
zcv = [r["zerocall_micro_recall"] for r in zc["k_curve"]]
mcv = [r["model_rebuilt_micro_recall"] for r in mr["k_curve"]]
ceiling = zc["ceilings"]["zerocall_recall_ceiling"]

fig, ax = plt.subplots(figsize=(10, 6), dpi=160)
ax.plot(ks, mcv, "o-", color="#c0392b", linewidth=2, markersize=5,
        label="模型流程·精确重建 (K>10 为外推)")
ax.plot(ks, zcv, "s--", color="#2980b9", linewidth=2, markersize=5,
        label="零调用检索序")
ax.axhline(ceiling, color="#7f8c8d", linestyle=":", linewidth=1.8,
           label="结构性天花板 276/372 = %.4f" % ceiling)
ax.axhline(0.9106, color="#27ae60", linestyle="-.", linewidth=1.6,
           label="外部 CoSIL 最强快照 function_recall@10 ≈ 0.9106")
ax.axvline(10, color="#bdc3c7", linestyle=":", linewidth=1.2)
ax.annotate("生产 top_k=10", xy=(10, 0.3306), xytext=(12, 0.28),
            arrowprops=dict(arrowstyle="->", color="#555"), fontsize=9)
ax.annotate("K=400 → 0.7177", xy=(400, 0.7177), xytext=(120, 0.75),
            arrowprops=dict(arrowstyle="->", color="#c0392b"),
            color="#c0392b", fontsize=9)

ax.set_xscale("log")
ax.set_xlabel("输出预算 K（log 轴）", fontsize=11)
ax.set_ylabel("Micro Recall（分母 372）", fontsize=11)
ax.set_title("提高预算的收益：模型流程 vs 零调用检索序 vs 天花板", fontsize=13)
ax.set_ylim(0.1, 1.0)
ax.grid(alpha=0.3, which="both")
ax.legend(loc="lower right", fontsize=9, framealpha=0.95)
fig.tight_layout()
p = OUT / "budget-recall-curve.png"
fig.savefig(p, bbox_inches="tight")
plt.close(fig)
print("写出 %s" % p)
print("K=10 模型=%.4f 零调用=%.4f 天花板=%.4f 外部最强≈0.9106"
      % (mcv[ks.index(10)], zcv[ks.index(10)], ceiling))
