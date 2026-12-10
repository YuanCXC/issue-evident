# -*- coding: utf-8 -*-
"""当前最强流程图：七个阶段（214 D 口径）。

数据源（只读，不重跑、不调模型）：
  docs/archive/2026-12-09-S3按issue线索排序候选补位.md      214 D 终判与预算
  docs/archive/2026-12-07-S3同宽候选准入.md                 205 / 206 / 208 候选表
  docs/archive/2026-12-07-S3模型查阅计划与源码关系核对.md    200 规划与关系核对
  docs/archive/2026-12-07-S3候选骨架辅助模型规划.md         199 骨架与规划
  docs/archive/2026-12-03-S1至S3实验进展.md                 S1 / S2 / S3 跨阶段读数
  docs/design/2026-11-18-S1检索方案.md                      四路 RRF 与单列表提示
  docs/design/2026-11-19-S2至S5跨文件搜索设计.md            有向前向导入定义

用法：python scripts/2026-12-10-pipeline-flowchart.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "design"
STEM = "2026-12-10-当前最强流程图"

width_mm = 183.0
height_mm = 240.0

matplotlib.rcParams.update({
    "font.family": ["Arial", "Microsoft YaHei"],
    "font.sans-serif": ["Arial", "Microsoft YaHei", "DejaVu Sans"],
    "font.size": 7.0,
    "axes.unicode_minus": False,
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
})

# ── 版式常量（单位 mm；整张画布即 183 × 240） ────────────────────────────────
X_LEFT = 8.0
X_RIGHT = 175.0
BOX_W = X_RIGHT - X_LEFT
BAR_X = X_LEFT + 0.6
BAR_W = 2.4
TEXT_X = X_LEFT + 7.0
TEXT_MAX_W = X_RIGHT - 1.5 - TEXT_X
CHIP_X0 = 150.0
CHIP_X1 = 172.0
SPINE_X = BAR_X + BAR_W / 2.0
LEGEND_GAP = 7.0

TITLE_Y = 229.5
SUBTITLE_Y = 222.5
LEGEND_TOP = 218.0
LEGEND_BOTTOM = 213.0
INPUT_TOP = 211.0
INPUT_H = 8.0

C_PROGRAM = "#3775BA"
C_PROGRAM_FILL = "#F3F7FC"
C_PROGRAM_EDGE = "#C6D6EC"
C_MODEL = "#9A4D8E"
C_MODEL_FILL = "#FAF4F9"
C_MODEL_EDGE = "#E2CDE0"
C_CENTER = "#0F4D92"
C_WARN = "#B64342"
C_WARN_FILL = "#FCF4F3"
C_TEXT = "#272727"
C_MUTED = "#4D4D4D"
C_SPINE = "#A8A8A8"
C_NEUTRAL = "#767676"
C_NEUTRAL_FILL = "#F2F2F2"
C_NEUTRAL_EDGE = "#CFCECE"

STAGES = [
    dict(
        no="①", name="仓库静态预处理", chip="程序 · 0 调用", kind="program",
        height=18.0,
        lines=[
            ("AST 符号表（文件 / 类 / 函数 / 方法 / 变量，带起止行号）· 五类关系边（调用 / 继承 / 重写 / 有向导入）", "body"),
            ("四路倒排索引 · 两档结构清单 · 标记测试文件（gold 落在测试文件 1/6,630）", "body"),
        ],
    ),
    dict(
        no="②", name="文件定位", chip="模型 · 1 调用", kind="model",
        height=22.0,
        lines=[
            ("规则侧：四路异质检索等权 RRF（k = 60），检索时剔除测试文件", "body"),
            ("模型侧：单列表重排，只返回候选池内路径，不要求 consumer / reason", "body"),
            ("合并：五路 RRF → 冻结前 10 个文件 · 读数 覆盖 257/299 个目标文件", "read"),
        ],
    ),
    dict(
        no="③", name="导入扩展", chip="程序 · 0 调用", kind="program",
        height=18.0,
        lines=[
            ("从前 10 个文件沿有向前向导入取邻居，只保留冻结 S1 第 11–300 位", "body"),
            ("按冻结 S1 名次取前 5 个 → 窗口 15 个文件 · 读数 42 道漏题补回 10/42", "read"),
        ],
    ),
    dict(
        no="④", name="查阅规划", chip="模型 · 1 调用", kind="model",
        height=22.0,
        lines=[
            ("输入：issue ＋ 15 个文件 ＋ ≤8 个额外索引文件 ＋ 骨架（定义行 ＋ ≤2 条行为原句）", "body"),
            ("输出：≤3 条计划 —— 路径 / 符号 / 触发条件 / 行为 / 两端操作 / 关系类型", "body"),
            ("读数 299 条回复全部可解析，897 条计划 · 898,297 token", "read"),
        ],
    ),
    dict(
        no="⑤", name="候选表构造 ★", chip="程序 · 0 调用", kind="center",
        height=26.0,
        lines=[
            ("宽索引按计划检索，命中片段须同时含「条件」与「结果」词项", "body"),
            ("填满 25–26 席（核心 19–20 ＋ 补位 6），逐席附证据：定义行 ＋ ≤2 条行为原句 ＋ ≤1 张关系卡", "body"),
            ("换位只在「不降级且至少一项更强」时允许，每题至多 1 席；无新增核验线索则整表不动", "body"),
            ("读数 覆盖 236/321 · 45 题换位 · 挤掉 0 个金标", "read"),
        ],
    ),
    dict(
        no="⑥", name="读预算分配", chip="程序 · 0 调用", kind="warn",
        height=22.0,
        lines=[
            ("25–26 席全部装入源码，顺序 ＝ 候选表顺序", "body"),
            ("每席 ＝ 定义行 ＋ ≤2 条行为原句 ＋ ≤1 张关系卡 ＋ 补位文本", "body"),
            ("零机制读数：席位选择、顺序、每席行数三项均无读数", "warn"),
        ],
    ),
    dict(
        no="⑦", name="终判", chip="模型 · 1 调用", kind="model",
        height=18.0,
        lines=[
            ("168 冻结接口：字符串 ID LOC_A–LOC_T · 恰好 10 个互异 ID", "body"),
            ("读数 身份校验 functions 为 visible_functions 子集 300/300 · 299/299 题交满", "read"),
        ],
    ),
]

GAP = 3.5
OUTPUT_TOP = 29.0
OUTPUT_H = 9.0
LEDGER_TOP = 17.0
LEDGER_H = 15.0

LEDGER_LINES = [
    ("总账 S3 token 2,308,944（规划 898,297 ＋ 终判 1,410,647）· 终判输入约 4,659 token/题，上限 28,672", "body"),
    ("逐轮 Recall@10（分母 321）规则 169 → 199 201 → 200 204 → 205 205 → 208 206 → 214 D 208", "body"),
    ("缺口 S1 token 未记录 · 199–214 全部在同 299 题上开发，无留出验证", "warn"),
]

LEGEND_ITEMS = [
    (C_PROGRAM, C_PROGRAM_FILL, C_PROGRAM_EDGE, "-", "程序阶段（0 调用）"),
    (C_MODEL, C_MODEL_FILL, C_MODEL_EDGE, "-", "模型调用（1 次）"),
    (C_CENTER, C_PROGRAM_FILL, C_CENTER, "-", "中心机制"),
    (C_WARN, C_WARN_FILL, C_WARN, "--", "零机制读数"),
]


def style_of(kind: str) -> tuple[str, str, str, str]:
    if kind == "model":
        return C_MODEL, C_MODEL_FILL, C_MODEL_EDGE, "-"
    if kind == "center":
        return C_CENTER, C_PROGRAM_FILL, C_CENTER, "-"
    if kind == "warn":
        return C_WARN, C_WARN_FILL, C_WARN, "--"
    return C_PROGRAM, C_PROGRAM_FILL, C_PROGRAM_EDGE, "-"


def main() -> None:
    fig = plt.figure(figsize=(width_mm / 25.4, height_mm / 25.4))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, width_mm)
    ax.set_ylim(0.0, height_mm)
    ax.set_axis_off()

    checks: list[tuple[object, float, str]] = []

    def put(x, y, s, fontsize, color=C_TEXT, weight="normal", va="top", ha="left", max_w=None):
        obj = ax.text(x, y, s, fontsize=fontsize, color=color, fontweight=weight, va=va, ha=ha)
        if max_w is not None:
            checks.append((obj, max_w, s))
        return obj

    # ── 标题 ────────────────────────────────────────────────────────────────
    put(X_LEFT, TITLE_Y, "当前最强流程：四路检索 ＋ 模型规划 ＋ 证据闸门候选表",
        10, C_TEXT, "bold", va="bottom")
    put(X_LEFT, SUBTITLE_Y,
        "299 道有效题 · 159 核验金标 321 个 · 每题 3 次模型调用 · issue 代码执行 0 次 · 训练 0",
        7.5, C_MUTED, va="bottom")

    # ── 图例：先量真实标签宽度，再按等间距排布 ──────────────────────────────
    ly = (LEGEND_TOP + LEGEND_BOTTOM) / 2.0
    labels = [put(X_LEFT, ly, label, 6.5, C_MUTED, va="center") for *_, label in LEGEND_ITEMS]
    fig.canvas.draw()
    px_per_mm = fig.get_size_inches()[0] * fig.dpi / width_mm
    label_w = [obj.get_window_extent(fig.canvas.get_renderer()).width / px_per_mm for obj in labels]
    lx = X_LEFT
    for (bar, fill, edge, ls, _), obj, w in zip(LEGEND_ITEMS, labels, label_w):
        ax.add_patch(Rectangle((lx, ly - 1.5), 3.0, 3.0, facecolor=bar, edgecolor="none", zorder=3))
        ax.add_patch(Rectangle((lx + 3.6, ly - 1.5), 3.0, 3.0, facecolor=fill, edgecolor=edge,
                               linewidth=0.8, linestyle=ls, zorder=3))
        obj.set_position((lx + 8.2, ly))
        lx += 8.2 + w + LEGEND_GAP
    legend_right = lx - LEGEND_GAP
    if legend_right > X_RIGHT:
        raise SystemExit(f"图例超出右边界：{legend_right:.1f} mm > {X_RIGHT} mm")

    # ── 输入 ────────────────────────────────────────────────────────────────
    in_bottom = INPUT_TOP - INPUT_H
    ax.add_patch(FancyBboxPatch((X_LEFT, in_bottom), BOX_W, INPUT_H,
                                boxstyle="round,pad=0,rounding_size=1.2",
                                facecolor=C_NEUTRAL_FILL, edgecolor=C_NEUTRAL_EDGE,
                                linewidth=0.8, zorder=2))
    ax.add_patch(Rectangle((BAR_X, in_bottom + 0.6), BAR_W, INPUT_H - 1.2,
                           facecolor=C_NEUTRAL, edgecolor="none", zorder=3))
    put(TEXT_X, INPUT_TOP - 2.6, "输入：issue 文本 ＋ 修复前仓库快照", 8, C_TEXT, "bold")

    # ── 七个阶段 ────────────────────────────────────────────────────────────
    cursor = in_bottom - GAP
    tops: list[float] = []
    for stage in STAGES:
        top = cursor
        bottom = top - stage["height"]
        bar, fill, edge, ls = style_of(stage["kind"])
        lw = 1.3 if stage["kind"] == "center" else 0.8
        ax.add_patch(FancyBboxPatch((X_LEFT, bottom), BOX_W, stage["height"],
                                    boxstyle="round,pad=0,rounding_size=1.2",
                                    facecolor=fill, edgecolor=edge, linewidth=lw,
                                    linestyle=ls, zorder=2))
        ax.add_patch(Rectangle((BAR_X, bottom + 0.6), BAR_W, stage["height"] - 1.2,
                               facecolor=bar, edgecolor="none", zorder=3))
        put(TEXT_X, top - 2.0, f"{stage['no']} {stage['name']}", 8, bar, "bold")

        chip_top = top - 2.2
        chip_bottom = top - 8.2
        ax.add_patch(FancyBboxPatch((CHIP_X0, chip_bottom), CHIP_X1 - CHIP_X0, chip_top - chip_bottom,
                                    boxstyle="round,pad=0,rounding_size=1.0",
                                    facecolor=bar, edgecolor="none", zorder=3))
        put((CHIP_X0 + CHIP_X1) / 2.0, (chip_top + chip_bottom) / 2.0, stage["chip"],
            7, "#FFFFFF", "bold", va="center", ha="center")

        line_y = top - 9.5
        for text, role in stage["lines"]:
            color = C_MUTED if role == "read" else (C_WARN if role == "warn" else C_TEXT)
            weight = "bold" if role == "warn" else "normal"
            put(TEXT_X, line_y, text, 7, color, weight, max_w=TEXT_MAX_W)
            line_y -= 4.0
        tops.append(top)
        cursor = bottom - GAP

    # ── 输出 ────────────────────────────────────────────────────────────────
    out_bottom = OUTPUT_TOP - OUTPUT_H
    ax.add_patch(FancyBboxPatch((X_LEFT, out_bottom), BOX_W, OUTPUT_H,
                                boxstyle="round,pad=0,rounding_size=1.2",
                                facecolor="#EAF0F7", edgecolor=C_CENTER,
                                linewidth=1.3, zorder=2))
    ax.add_patch(Rectangle((BAR_X, out_bottom + 0.6), BAR_W, OUTPUT_H - 1.2,
                           facecolor=C_CENTER, edgecolor="none", zorder=3))
    put(TEXT_X, OUTPUT_TOP - 3.0,
        "输出：10 个互异函数 · 函数 Recall@10 ＝ 208/321（64.80%）", 8, C_CENTER, "bold")

    # ── 总账 ────────────────────────────────────────────────────────────────
    ledger_bottom = LEDGER_TOP - LEDGER_H
    ax.add_patch(FancyBboxPatch((X_LEFT, ledger_bottom), BOX_W, LEDGER_H,
                                boxstyle="round,pad=0,rounding_size=1.2",
                                facecolor="#FAFAFA", edgecolor=C_NEUTRAL_EDGE,
                                linewidth=0.8, zorder=2))
    ax.add_patch(Rectangle((BAR_X, ledger_bottom + 0.6), BAR_W, LEDGER_H - 1.2,
                           facecolor=C_NEUTRAL, edgecolor="none", zorder=3))
    line_y = LEDGER_TOP - 2.2
    for text, role in LEDGER_LINES:
        color = C_WARN if role == "warn" else C_MUTED
        put(TEXT_X, line_y, text, 7, color, max_w=TEXT_MAX_W)
        line_y -= 4.0

    # ── 脊柱箭头 ────────────────────────────────────────────────────────────
    anchors = [in_bottom] + [t - s["height"] for t, s in zip(tops, STAGES)] + [out_bottom]
    targets = [tops[0]] + tops[1:] + [OUTPUT_TOP]
    for y_from, y_to in zip(anchors, targets):
        ax.annotate("", xy=(SPINE_X, y_to), xytext=(SPINE_X, y_from),
                    arrowprops=dict(arrowstyle="-|>", color=C_SPINE, linewidth=0.9,
                                    shrinkA=0, shrinkB=0, mutation_scale=7))

    # ── 宽度自检（渲染后量真实文本框） ──────────────────────────────────────
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    px_per_mm = fig.get_size_inches()[0] * fig.dpi / width_mm
    overflow = []
    for obj, max_w, text in checks:
        bbox = obj.get_window_extent(renderer)
        width = bbox.width / px_per_mm
        if width > max_w:
            overflow.append((round(width, 1), round(max_w, 1), text))
    if overflow:
        raise SystemExit("文本超出可用宽度：\n" + "\n".join(
            f"  {w} mm > {m} mm  {t}" for w, m, t in overflow))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    base = OUT_DIR / STEM
    fig.savefig(base.with_suffix(".svg"))
    fig.savefig(base.with_suffix(".pdf"))
    fig.savefig(base.with_suffix(".png"), dpi=600)
    plt.close(fig)
    for suffix in (".svg", ".pdf", ".png"):
        path = base.with_suffix(suffix)
        print(f"写出 {path}  {path.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
