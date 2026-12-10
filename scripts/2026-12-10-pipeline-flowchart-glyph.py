# -*- coding: utf-8 -*-
"""当前最强流程图（图形版）：以箭头、形状、线条为主，文字压到标签级。

与 2026-12-10-pipeline-flowchart-vp.py 的差别：
  1. 每个阶段只留「编号 + 名称 + 调用标签」，机制说明改用图形表示
     （文档图标、节点图、倒排条、路径链、席位格、ID 框）。
  2. 读数不再写成句子，改成迷你条形（区间条 / 占比条）＋ 一个短数字标签。
  3. 总账改成三块图：逐轮 Recall@10 折线、S3 token 分段条、终判预算占比条。
  4. 判定节点的「否」分支进右侧图形列：✗ 收尾表示丢弃，锁形图标表示冻结；
     需要接回主干的用一条折线在间隙处并回脊柱。

数据源（只读，不重跑、不调模型）：
  docs/archive/2026-12-09-S3按issue线索排序候选补位.md      214 D 终判、换位闸门与预算
  docs/archive/2026-12-07-S3同宽候选准入.md                 205 / 206 / 208 候选表
  docs/archive/2026-12-07-S3模型查阅计划与源码关系核对.md    200 规划与关系核对
  docs/archive/2026-12-07-S3候选骨架辅助模型规划.md         199 骨架与规划
  docs/archive/2026-12-03-S3字符串候选编号试跑.md            168 冻结接口与输出校验
  docs/design/2026-11-18-S1检索方案.md                      四路 RRF 与单列表提示
  docs/design/2026-11-19-S2至S5跨文件搜索设计.md            有向前向导入与第 11–300 位池

用法：python scripts/2026-12-10-pipeline-flowchart-glyph.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "design"
STEM = "2026-12-10-当前最强流程图-图形版"

W = 210.0
H = 297.0

matplotlib.rcParams.update({
    "font.family": ["Arial", "Microsoft YaHei"],
    "font.sans-serif": ["Arial", "Microsoft YaHei", "DejaVu Sans"],
    "font.size": 6.5,
    "axes.unicode_minus": False,
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
})

# ── 版式常量（单位 mm；整张画布即 A4 纵向 210 × 297） ───────────────────────
X_LEFT = 12.0
X_RIGHT = 198.0
TOP_MARGIN = 10.0
BOTTOM_MARGIN = 9.0

STAGE_X0 = 12.0
STAGE_X1 = 62.0
STAGE_CX = (STAGE_X0 + STAGE_X1) / 2.0

GLYPH_X0 = 74.0
GLYPH_X1 = 146.0
GLYPH_CX = (GLYPH_X0 + GLYPH_X1) / 2.0

READ_X0 = 152.0
READ_X1 = 198.0

STAGE_H = 14.5
CIRCLE_ROW_H = 13.5
CIRCLE_D = 9.0
HEX_H = 9.5
GAP = 3.0
REJOIN_GAP = 7.5

GLYPH_TOP_PAD = 1.2
GLYPH_H = 8.0
GLYPH_LABEL_DY = 1.0

# ── 颜色 ────────────────────────────────────────────────────────────────────
BLACK = "#000000"
C_TERMINAL = "#F4CCCB"   # 起止圆，浅粉
C_DECISION = "#FACD9F"   # 判定六边形，浅橙
C_CENTER = "#FBE69A"     # 中心机制，浅黄
C_PANEL = "#FAFAFA"      # 图形列 / 读数列底
C_LEDGER = "#F7F7F7"     # 总账底
C_TRACK = "#E2E2E2"      # 条形轨道
C_MODEL = "#3A3A3A"      # 模型调用标签
C_PROGRAM = "#9A9A9A"    # 程序标签
C_WARN = "#B64342"       # 零机制读数
C_DOC = "#5B7C99"        # 文档图标
C_DOC_LIGHT = "#C3D0DB"  # 扩展进来的文档
C_DOC_PALE = "#9FB6C6"   # 终判 token 段
C_EDGE = "#CCCCCC"
C_MUTED = "#8A8A8A"

CHIP_W = 15.0
CHIP_H = 5.0

LEGEND_ITEMS = [
    ("circle", C_TERMINAL, "-", "圆 ＝ 起止"),
    ("rect", "#FFFFFF", "-", "矩形 ＝ 阶段"),
    ("hex", C_DECISION, "-", "六边形 ＝ 程序判定"),
    ("rect", C_CENTER, "-", "黄底粗边 ＝ 中心机制"),
    ("rect", "#FFFFFF", "--", "虚线 ＝ 零机制读数"),
    ("chip", C_MODEL, "-", "深标签 ＝ 模型调用"),
    ("chip", C_PROGRAM, "-", "灰标签 ＝ 程序"),
]

SUBTITLE_CHIPS = [
    "299 道有效题",
    "金标 321",
    "每题 3 次模型调用",
    "训练 0",
    "issue 代码执行 0",
    "Qwen/Qwen3-8B",
]

# ── 行定义 ──────────────────────────────────────────────────────────────────
ROWS = [
    dict(kind="circle", id="start", text="开始", glyph="input",
         label="issue 文本 ＋ 修复前仓库快照"),
    dict(kind="stage", id="s0", no="1", name="仓库静态预处理", chip=("程序 ×0", C_PROGRAM),
         style="plain", glyph="graph_index",
         label="符号表 · 5 类关系边 · 4 路倒排",
         reads=[("range", "导入解析 62%–89%", 0.62, 0.89),
                ("range", "调用边 8%–20%", 0.08, 0.20)]),
    dict(kind="stage", id="s1", no="2", name="文件定位", chip=("模型 ×1", C_MODEL),
         style="plain", glyph="rrf_docs",
         label="五路 RRF → 冻结前 10 文件",
         reads=[("frac", "文件覆盖 257/299", 257 / 299, None)]),
    dict(kind="stage", id="s2", no="3", name="导入扩展", chip=("程序 ×0", C_PROGRAM),
         style="plain", glyph="expand_docs",
         label="10 ＋ 5 ＝ 15 文件窗口",
         reads=[("frac", "文件覆盖 257 → 267", 267 / 299, None)]),
    dict(kind="hex", id="d1", text="邻居 ∈ S1 第 11–300 位？", yes="是",
         side="cross", label="丢弃 · 不进窗口"),
    dict(kind="stage", id="s3a", no="4", name="查阅规划", chip=("模型 ×1", C_MODEL),
         style="plain", glyph="routes",
         label="≤3 条计划：路径·符号·条件·行为",
         reads=[("frac", "897 条 · 882 可绑", 882 / 897, None)]),
    dict(kind="hex", id="d2", text="路径 / 符号可绑定？", yes="是",
         side="cross", label="该计划不参与检索"),
    dict(kind="stage", id="s3b", no="5", name="候选表构造 ★", chip=("程序 ×0", C_PROGRAM),
         style="center", glyph="seats",
         label="25–26 席 · 每席附证据",
         reads=[("frac", "覆盖 236/321", 236 / 321, None),
                ("frac", "换位 45 题 · 挤掉 0", 45 / 299, None)]),
    dict(kind="hex", id="d3", text="不降级且 ≥1 项更强？", yes="换 1 席",
         side="lock", label="整表不动 · 254 题", rejoin=True),
    dict(kind="stage", id="s3c", no="6", name="读预算分配 ★", chip=("程序 ×0", C_PROGRAM),
         style="dashed", glyph="seats_lines",
         label="席位 · 顺序 · 每席行数",
         reads=[("zero", "三项均 0 读数", None, None),
                ("frac", "输入 4,659 / 28,672", 4659 / 28672, None)]),
    dict(kind="stage", id="s3d", no="7", name="终判", chip=("模型 ×1", C_MODEL),
         style="plain", glyph="ids",
         label="10 个互异 ID（168 冻结接口）",
         reads=[("frac", "交满 299/299", 1.0, None)]),
    dict(kind="hex", id="d4", text="10 个 ID 合法且互异？", yes="299/299",
         side="lock", label="按候选序补齐", rejoin=True),
    dict(kind="circle", id="end", text="结束", glyph="output",
         label="输出 10 个互异函数",
         reads=[("frac", "Recall@10 208/321", 208 / 321, None)]),
]

# ── 总账（相对 LEDGER_TOP 的偏移） ──────────────────────────────────────────
STEP_LABELS = ["规则", "199", "200", "205", "208", "214 D"]
STEP_VALUES = [169, 201, 204, 205, 206, 208]
STEP_Y_MIN = 160.0
STEP_Y_MAX = 215.0

TOKEN_PLAN = 898_297
TOKEN_TERMINAL = 1_410_647
TOKEN_TOTAL = TOKEN_PLAN + TOKEN_TERMINAL

BUDGET_USED = 4_659
BUDGET_CAP = 28_672

LEDGER_DY_PLOT_TOP = 8.0
LEDGER_DY_PLOT_BOTTOM = 34.0
LEDGER_DY_TOKEN_BAR = 10.5
LEDGER_DY_BUDGET_TITLE = 19.0
LEDGER_DY_BUDGET_BAR = 26.3
LEDGER_DY_GAP_NOTE = 37.0
LEDGER_DY_MAX = 38.6


def main() -> None:
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, W)
    ax.set_ylim(0.0, H)
    ax.set_axis_off()

    checks: list[tuple[object, float, str]] = []

    def put(x, y, s, fontsize=6.5, color=BLACK, weight="normal",
            va="top", ha="left", max_w=None, z=6):
        obj = ax.text(x, y, s, fontsize=fontsize, color=color,
                      fontweight=weight, va=va, ha=ha, zorder=z)
        if max_w is not None:
            checks.append((obj, max_w, s))
        return obj

    def line(points, color=BLACK, lw=0.7, z=3):
        ax.plot([p[0] for p in points], [p[1] for p in points], color=color,
                linewidth=lw, solid_capstyle="butt", solid_joinstyle="miter", zorder=z)

    def head(p_from, p_to, color=BLACK, lw=0.7, z=3):
        ax.annotate("", xy=p_to, xytext=p_from,
                    arrowprops=dict(arrowstyle="-|>", color=color, linewidth=lw,
                                    shrinkA=0, shrinkB=0, mutation_scale=7),
                    zorder=z)

    def ortho(points, color=BLACK, lw=0.7):
        line(points, color=color, lw=lw)
        head(points[-2], points[-1], color=color, lw=lw)

    def rrect(x, y_top, w, h, fill, edge=BLACK, lw=0.7, ls="-", z=4, r=1.0):
        ax.add_patch(FancyBboxPatch(
            (x + r, y_top - h + r), w - 2 * r, h - 2 * r,
            boxstyle=f"round,pad={r},rounding_size={r}",
            facecolor=fill, edgecolor=edge, linewidth=lw, linestyle=ls, zorder=z))

    # ── 图形元件 ────────────────────────────────────────────────────────────
    def doc_icon(x, y_top, w, h, fill, lw=0.6):
        fold = min(w, h) * 0.34
        ax.add_patch(Polygon([
            (x, y_top), (x + w - fold, y_top), (x + w, y_top - fold),
            (x + w, y_top - h), (x, y_top - h),
        ], closed=True, facecolor=fill, edgecolor=BLACK, linewidth=lw, zorder=5))
        ax.add_patch(Polygon([
            (x + w - fold, y_top), (x + w - fold, y_top - fold), (x + w, y_top - fold),
        ], closed=True, facecolor="#FFFFFF", edgecolor=BLACK, linewidth=lw, zorder=6))

    def cross(x, y, size, color=C_WARN, lw=1.0):
        line([(x - size, y - size), (x + size, y + size)], color=color, lw=lw, z=6)
        line([(x - size, y + size), (x + size, y - size)], color=color, lw=lw, z=6)

    def lock(x, y_top, w, h):
        body = h * 0.58
        ax.add_patch(Rectangle((x, y_top - h), w, body, facecolor="#FFFFFF",
                               edgecolor=BLACK, linewidth=0.7, zorder=5))
        r = w * 0.28
        cx = x + w / 2.0
        cy = y_top - h + body
        ax.add_patch(FancyArrowPatch(
            (cx - r, cy), (cx + r, cy), connectionstyle="arc3,rad=-1.15",
            arrowstyle="-", color=BLACK, linewidth=0.7, zorder=5))
        ax.add_patch(Circle((cx, y_top - h + body * 0.5), 0.5,
                            facecolor=BLACK, edgecolor="none", zorder=6))

    def glyph_input(x, y_top, w, h):
        doc_icon(x + 2.0, y_top - 0.6, 5.0, 6.2, C_DOC)
        ax.add_patch(Rectangle((x + 9.0, y_top - 6.8), 9.0, 6.2, facecolor="#FFFFFF",
                               edgecolor=BLACK, linewidth=0.7, zorder=5))
        for i in range(3):
            line([(x + 10.2, y_top - 2.0 - i * 1.7), (x + 16.6, y_top - 2.0 - i * 1.7)],
                 color=C_MUTED, lw=0.5, z=6)
        line([(x + 20.0, y_top - 3.7), (x + 25.0, y_top - 3.7)])
        head((x + 20.0, y_top - 3.7), (x + 25.0, y_top - 3.7))
        doc_icon(x + 26.5, y_top - 0.6, 5.0, 6.2, C_DOC_LIGHT)

    def glyph_output(x, y_top, w, h):
        for i in range(10):
            doc_icon(x + 2.0 + i * 4.6, y_top - 1.4, 3.4, 5.0, C_DOC)

    def glyph_graph_index(x, y_top, w, h):
        pts = [(x + 2.0, y_top - 2.0), (x + 11.0, y_top - 0.9), (x + 11.0, y_top - 5.4),
               (x + 21.0, y_top - 3.0), (x + 28.5, y_top - 6.3), (x + 4.5, y_top - 6.8)]
        for a, b in [(0, 1), (0, 2), (1, 3), (2, 3), (3, 4), (2, 5)]:
            line([pts[a], pts[b]], lw=0.6, z=5)
        for px, py in pts:
            ax.add_patch(Circle((px, py), 0.95, facecolor=C_DOC, edgecolor=BLACK,
                                linewidth=0.6, zorder=6))
        bx = x + 34.0
        ax.add_patch(Rectangle((bx - 1.4, y_top - 7.4), 15.6, 7.8, facecolor="#FFFFFF",
                               edgecolor=BLACK, linewidth=0.6, zorder=5))
        for i in range(4):
            bxx = bx + i * 3.4
            ax.add_patch(Rectangle((bxx, y_top - 7.0), 1.5, 7.0, facecolor=C_TRACK,
                                   edgecolor="none", zorder=5))
            for j in range(4 - i):
                line([(bxx, y_top - 1.0 - j * 1.6), (bxx + 1.5, y_top - 1.0 - j * 1.6)],
                     color=BLACK, lw=0.5, z=6)

    def glyph_rrf_docs(x, y_top, w, h):
        for i in range(4):
            ax.add_patch(Rectangle((x + 2.0, y_top - 1.4 - i * 1.7), 2.6, 1.2,
                                   facecolor=C_TRACK, edgecolor=BLACK,
                                   linewidth=0.5, zorder=5))
        hub = (x + 9.5, y_top - 3.8)
        for i in range(4):
            line([(x + 4.6, y_top - 0.8 - i * 1.7), hub], lw=0.5, z=5)
        ax.add_patch(Circle(hub, 0.8, facecolor=BLACK, edgecolor="none", zorder=6))
        line([hub, (x + 14.5, y_top - 3.8)])
        head(hub, (x + 14.5, y_top - 3.8))
        for i in range(10):
            doc_icon(x + 16.0 + i * 4.6, y_top - 1.3, 3.4, 5.0, C_DOC)

    def glyph_expand_docs(x, y_top, w, h):
        for i in range(10):
            doc_icon(x + 2.0 + i * 4.2, y_top - 0.4, 3.2, 4.6, C_DOC)
        for i in range(5):
            doc_icon(x + 46.0 + i * 4.2, y_top - 0.4, 3.2, 4.6, C_DOC_LIGHT)
        for i in range(5):
            x0 = x + 3.6 + i * 8.4
            x1 = x + 47.6 + i * 4.2
            line([(x0, y_top - 5.2), (x0, y_top - 6.9), (x1, y_top - 6.9),
                  (x1, y_top - 5.6)], lw=0.5, z=5)
            head((x1, y_top - 6.0), (x1, y_top - 5.3), lw=0.5)

    def glyph_routes(x, y_top, w, h):
        for k in range(3):
            bx = x + 2.0 + k * 21.5
            pts = [(bx, y_top - 1.6), (bx + 5.4, y_top - 5.6), (bx + 10.8, y_top - 1.6),
                   (bx + 16.2, y_top - 5.6)]
            line(pts, lw=0.6, z=5)
            for j, (px, py) in enumerate(pts):
                ax.add_patch(Circle((px, py), 0.9,
                                    facecolor=C_CENTER if j in (0, 3) else "#FFFFFF",
                                    edgecolor=BLACK, linewidth=0.6, zorder=6))
            ax.add_patch(Polygon([
                (bx + 16.2, y_top - 5.6), (bx + 18.4, y_top - 4.6), (bx + 16.2, y_top - 3.6),
            ], closed=True, facecolor=C_WARN, edgecolor="none", zorder=6))

    SEAT_CELL = 1.3
    SEAT_GAP = 0.35
    SEAT_PITCH = SEAT_CELL + SEAT_GAP

    def seat_grid(x, y_top, lw=0.6, ls="-"):
        for r in range(5):
            for c in range(5):
                ax.add_patch(Rectangle(
                    (x + c * SEAT_PITCH, y_top - (r + 1) * SEAT_CELL - r * SEAT_GAP),
                    SEAT_CELL, SEAT_CELL, facecolor="#FFFFFF", edgecolor=BLACK,
                    linewidth=lw, linestyle=ls, zorder=5))

    def evidence_cards(x, y_top, lw=0.6, ls="-", line_color=BLACK):
        for i in range(3):
            bx = x + 24.0 + i * 13.5
            ax.add_patch(Rectangle((bx, y_top - 6.8), 10.5, 6.0, facecolor="#FFFFFF",
                                   edgecolor=BLACK, linewidth=lw, linestyle=ls,
                                   zorder=5))
            line([(bx + 1.2, y_top - 2.2), (bx + 8.6, y_top - 2.2)],
                 color=line_color, lw=0.6, z=6)
            line([(bx + 1.2, y_top - 3.8), (bx + 6.4, y_top - 3.8)],
                 color=C_MUTED if ls == "-" else line_color, lw=0.5, z=6)
            line([(bx + 1.2, y_top - 5.4), (bx + 7.4, y_top - 5.4)],
                 color=C_MUTED if ls == "-" else line_color, lw=0.5, z=6)

    def glyph_seats(x, y_top, w, h):
        gx = x + 2.0
        seat_grid(gx, y_top - 0.1)
        sx = gx + 4 * SEAT_PITCH
        sy = y_top - 0.1 - 2 * SEAT_PITCH - SEAT_CELL
        ax.add_patch(Rectangle((sx, sy), SEAT_CELL, SEAT_CELL, facecolor=C_CENTER,
                               edgecolor=C_WARN, linewidth=0.9, zorder=6))
        yc = sy + SEAT_CELL / 2.0
        xr = gx + 5 * SEAT_PITCH - SEAT_GAP
        line([(xr + 4.2, yc), (xr + 0.9, yc)], color=C_WARN, lw=0.8, z=6)
        head((xr + 4.2, yc), (xr + 0.9, yc), color=C_WARN, lw=0.8, z=6)
        evidence_cards(x, y_top)

    def glyph_seats_lines(x, y_top, w, h):
        gx = x + 2.0
        seat_grid(gx, y_top - 0.1, lw=0.5, ls="--")
        lengths = [0.9, 0.5, 0.7, 0.4, 0.8]
        for r in range(5):
            for c in range(5):
                bx = gx + c * SEAT_PITCH + 0.25
                by = y_top - 0.1 - (r + 1) * SEAT_CELL - r * SEAT_GAP + SEAT_CELL / 2.0
                line([(bx, by), (bx + lengths[(r * 5 + c) % 5], by)],
                     color=C_WARN, lw=0.5, z=6)
        evidence_cards(x, y_top, lw=0.5, ls="--", line_color=C_WARN)

    def glyph_ids(x, y_top, w, h):
        for r in range(2):
            for c in range(5):
                bx = x + 2.0 + c * 13.2
                by = y_top - 0.6 - r * 3.8
                rrect(bx, by, 11.0, 3.0, "#FFFFFF", lw=0.6, z=5, r=0.5)
                ax.add_patch(Rectangle((bx + 1.0, by - 2.1), 2.2, 1.2,
                                       facecolor=C_DOC, edgecolor="none", zorder=6))
                line([(bx + 4.0, by - 1.5), (bx + 9.6, by - 1.5)], color=C_MUTED,
                     lw=0.5, z=6)

    GLYPHS = {
        "input": glyph_input,
        "output": glyph_output,
        "graph_index": glyph_graph_index,
        "rrf_docs": glyph_rrf_docs,
        "expand_docs": glyph_expand_docs,
        "routes": glyph_routes,
        "seats": glyph_seats,
        "seats_lines": glyph_seats_lines,
        "ids": glyph_ids,
    }

    def read_bar(x, y_top, w, h, lo, hi, color):
        ax.add_patch(Rectangle((x, y_top - h), w, h, facecolor=C_TRACK,
                               edgecolor="none", zorder=5))
        ax.add_patch(Rectangle((x + w * lo, y_top - h), w * (hi - lo), h,
                               facecolor=color, edgecolor="none", zorder=6))

    # ── 标题、副标题标签、图例 ──────────────────────────────────────────────
    cur = H - TOP_MARGIN
    put(X_LEFT, cur, "当前最强流程：四路检索 → 模型规划 → 证据闸门候选表",
        10, BLACK, "bold", max_w=X_RIGHT - X_LEFT)
    cur -= 6.0

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    px_per_mm = fig.get_size_inches()[0] * fig.dpi / W

    chip_y = cur
    cx = X_LEFT
    for text in SUBTITLE_CHIPS:
        obj = ax.text(0, 0, text, fontsize=6.5, color=BLACK, va="center",
                      ha="center", zorder=7)
        tw = obj.get_window_extent(renderer).width / px_per_mm
        w = tw + 5.0
        rrect(cx, chip_y, w, 5.4, "#FFFFFF", edge=C_EDGE, lw=0.6, z=4, r=0.8)
        obj.set_position((cx + w / 2.0, chip_y - 2.7))
        cx += w + 2.4
    if cx - 2.4 > X_RIGHT:
        raise SystemExit(f"副标题标签超出右边界：{cx - 2.4:.1f} mm > {X_RIGHT} mm")
    cur -= 7.4

    ly = cur - 2.6
    lx = X_LEFT
    for kind, fill, ls, label in LEGEND_ITEMS:
        if kind == "circle":
            ax.add_patch(Circle((lx + 1.8, ly), 1.8, facecolor=fill, edgecolor=BLACK,
                                linewidth=0.7, zorder=4))
            sw = 3.6
        elif kind == "hex":
            ax.add_patch(Polygon([
                (lx + 0.9, ly + 1.8), (lx + 3.9, ly + 1.8), (lx + 4.8, ly),
                (lx + 3.9, ly - 1.8), (lx + 0.9, ly - 1.8), (lx, ly),
            ], closed=True, facecolor=fill, edgecolor=BLACK, linewidth=0.7, zorder=4))
            sw = 4.8
        elif kind == "chip":
            rrect(lx, ly + 1.8, 5.0, 3.6, fill, edge="none", lw=0.0, z=4, r=0.6)
            sw = 5.0
        else:
            ax.add_patch(Rectangle((lx, ly - 1.8), 4.4, 3.6, facecolor=fill,
                                   edgecolor=BLACK, linewidth=0.7, linestyle=ls,
                                   zorder=4))
            sw = 4.4
        obj = ax.text(lx + sw + 1.4, ly, label, fontsize=6.5, color=BLACK,
                      va="center", zorder=7)
        tw = obj.get_window_extent(renderer).width / px_per_mm
        lx += sw + 1.4 + tw + 4.2
    if lx - 4.2 > X_RIGHT:
        raise SystemExit(f"图例超出右边界：{lx - 4.2:.1f} mm > {X_RIGHT} mm")
    cur = ly - 4.2

    # ── 主体行 ──────────────────────────────────────────────────────────────
    pos: dict[str, tuple[float, float]] = {}
    order: list[str] = []

    for row in ROWS:
        kind = row["kind"]
        top = cur
        if kind == "circle":
            bottom = top - CIRCLE_ROW_H
            mid = (top + bottom) / 2.0
            row_h = CIRCLE_ROW_H
            ax.add_patch(Circle((STAGE_CX, mid), CIRCLE_D / 2.0, facecolor=C_TERMINAL,
                                edgecolor=BLACK, linewidth=0.8, zorder=4))
            put(STAGE_CX, mid, row["text"], 7, BLACK, va="center", ha="center")
        elif kind == "stage":
            bottom = top - STAGE_H
            mid = (top + bottom) / 2.0
            row_h = STAGE_H
            style = row["style"]
            face = C_CENTER if style == "center" else "#FFFFFF"
            lw = 1.4 if style == "center" else 0.8
            ls = "--" if style == "dashed" else "-"
            ax.add_patch(Rectangle((STAGE_X0, bottom), STAGE_X1 - STAGE_X0, STAGE_H,
                                   facecolor=face, edgecolor=BLACK, linewidth=lw,
                                   linestyle=ls, zorder=4))
            ax.add_patch(Circle((STAGE_X0 + 5.2, mid), 2.8, facecolor="#FFFFFF",
                                edgecolor=BLACK, linewidth=0.7, zorder=5))
            put(STAGE_X0 + 5.2, mid, row["no"], 7, BLACK, "bold", va="center",
                ha="center", z=7)
            put(STAGE_X0 + 10.0, mid, row["name"], 7.2, BLACK, "bold", va="center",
                max_w=STAGE_X1 - CHIP_W - 3.0 - (STAGE_X0 + 10.0), z=7)
            chip_text, chip_fill = row["chip"]
            rrect(STAGE_X1 - CHIP_W - 2.0, mid + CHIP_H / 2.0, CHIP_W, CHIP_H,
                  chip_fill, edge="none", lw=0.0, z=5, r=0.7)
            put(STAGE_X1 - 2.0 - CHIP_W / 2.0, mid, chip_text, 6, "#FFFFFF",
                va="center", ha="center", max_w=CHIP_W - 2.0, z=7)
        else:  # hex
            bottom = top - HEX_H
            mid = (top + bottom) / 2.0
            row_h = HEX_H
            inset = HEX_H * 0.42
            ax.add_patch(Polygon([
                (STAGE_X0 + inset, top), (STAGE_X1 - inset, top), (STAGE_X1, mid),
                (STAGE_X1 - inset, bottom), (STAGE_X0 + inset, bottom), (STAGE_X0, mid),
            ], closed=True, facecolor=C_DECISION, edgecolor=BLACK, linewidth=0.8,
                zorder=4))
            put(STAGE_CX, mid, row["text"], 6.5, BLACK, va="center", ha="center",
                max_w=STAGE_X1 - STAGE_X0 - 2.0 * inset - 2.0, z=7)
        pos[row["id"]] = (top, bottom)

        if kind in ("circle", "stage"):
            ax.add_patch(Rectangle((GLYPH_X0, bottom), GLYPH_X1 - GLYPH_X0, row_h,
                                   facecolor=C_PANEL, edgecolor="none", zorder=2))
            gy = top - GLYPH_TOP_PAD
            GLYPHS[row["glyph"]](GLYPH_X0, gy, GLYPH_X1 - GLYPH_X0, GLYPH_H)
            put(GLYPH_X0 + 2.0, gy - GLYPH_H - GLYPH_LABEL_DY, row["label"], 6.5,
                BLACK, max_w=GLYPH_X1 - GLYPH_X0 - 4.0)

            reads = row.get("reads", [])
            if reads:
                ax.add_patch(Rectangle((READ_X0, bottom), READ_X1 - READ_X0, row_h,
                                       facecolor=C_PANEL, edgecolor="none", zorder=2))
                n = len(reads)
                block = n * 3.2 + n * 2.0 + (n - 1) * 1.4
                ry = mid + block / 2.0
                bar_w = READ_X1 - READ_X0 - 4.0
                for rkind, rtext, a, b in reads:
                    color = C_WARN if rkind == "zero" else BLACK
                    put(READ_X0 + 2.0, ry, rtext, 6.5, color,
                        "bold" if rkind == "zero" else "normal", max_w=bar_w)
                    ry -= 3.2
                    if rkind == "range":
                        read_bar(READ_X0 + 2.0, ry, bar_w, 2.0, a, b, C_DOC)
                    elif rkind == "frac":
                        read_bar(READ_X0 + 2.0, ry, bar_w, 2.0, 0.0, a, C_DOC)
                    else:
                        ax.add_patch(Rectangle(
                            (READ_X0 + 2.0, ry - 2.0), bar_w, 2.0,
                            facecolor="#FFFFFF", edgecolor=C_WARN, linewidth=0.7,
                            linestyle="--", zorder=5))
                    ry -= 2.0 + 1.4
            line([(STAGE_X1, mid), (GLYPH_X0, mid)])
            head((STAGE_X1, mid), (GLYPH_X0, mid))
        else:
            ax.add_patch(Rectangle((GLYPH_X0, bottom), GLYPH_X1 - GLYPH_X0, HEX_H,
                                   facecolor=C_PANEL, edgecolor="none", zorder=2))
            if row["side"] == "cross":
                cross(GLYPH_X0 + 6.0, mid, 2.0)
                lx0 = GLYPH_X0 + 11.0
            else:
                lock(GLYPH_X0 + 3.0, mid + 2.6, 4.6, 5.2)
                lx0 = GLYPH_X0 + 10.5
            put(lx0, mid, row["label"], 6.5, BLACK, va="center",
                max_w=GLYPH_X1 - lx0 - 2.0)
            line([(STAGE_X1, mid), (GLYPH_X0, mid)])
            head((STAGE_X1, mid), (GLYPH_X0, mid))
            put((STAGE_X1 + GLYPH_X0) / 2.0, mid + 1.0, "否", 6.5, BLACK,
                va="bottom", ha="center")

        order.append(row["id"])
        cur = bottom - (REJOIN_GAP if (kind == "hex" and row.get("rejoin")) else GAP)

    # ── 脊柱箭头与「否」分支并回 ────────────────────────────────────────────
    for prev, nxt in zip(order, order[1:]):
        y_from = pos[prev][1]
        y_to = pos[nxt][0]
        line([(STAGE_CX, y_from), (STAGE_CX, y_to)])
        head((STAGE_CX, y_from), (STAGE_CX, y_to))

    for row in ROWS:
        if row["kind"] != "hex":
            continue
        _, bottom = pos[row["id"]]
        nxt = order[order.index(row["id"]) + 1]
        nxt_top = pos[nxt][0]
        yes = row.get("yes")
        if row.get("rejoin"):
            y_yes = bottom - 1.9
            y_rejoin = nxt_top + 1.4
        else:
            y_yes = (bottom + nxt_top) / 2.0
            y_rejoin = None
        if yes:
            put(STAGE_CX + 2.4, y_yes, yes, 6.5, BLACK, va="center",
                max_w=GLYPH_X0 - STAGE_CX - 4.0)
        if y_rejoin is not None:
            ortho([(GLYPH_CX, bottom), (GLYPH_CX, y_rejoin), (STAGE_CX, y_rejoin)])

    # ── 总账 ────────────────────────────────────────────────────────────────
    LEDGER_TOP = cur - 2.0
    LEDGER_BOTTOM = LEDGER_TOP - LEDGER_DY_MAX
    if LEDGER_BOTTOM < BOTTOM_MARGIN:
        raise SystemExit(
            f"总账超出下边界：{LEDGER_BOTTOM:.1f} mm < {BOTTOM_MARGIN} mm")

    rrect(X_LEFT, LEDGER_TOP, X_RIGHT - X_LEFT, LEDGER_TOP - LEDGER_BOTTOM,
          C_LEDGER, edge=C_EDGE, lw=0.6, z=2, r=1.2)

    put(X_LEFT + 2.5, LEDGER_TOP - 3.2, "逐轮 Recall@10（分母 321）", 7, BLACK, "bold",
        max_w=98.0)
    plot_x0 = X_LEFT + 10.0
    plot_x1 = X_LEFT + 100.0
    plot_y1 = LEDGER_TOP - LEDGER_DY_PLOT_TOP
    plot_y0 = LEDGER_TOP - LEDGER_DY_PLOT_BOTTOM
    line([(plot_x0 - 2.0, plot_y0), (plot_x1 + 2.0, plot_y0)], color=C_MUTED, lw=0.6)
    n = len(STEP_VALUES)
    pts = []
    for i, v in enumerate(STEP_VALUES):
        px = plot_x0 + (plot_x1 - plot_x0) * i / (n - 1)
        py = plot_y0 + (v - STEP_Y_MIN) / (STEP_Y_MAX - STEP_Y_MIN) * (plot_y1 - plot_y0)
        pts.append((px, py))
    line(pts, lw=0.9, z=5)
    for i, (px, py) in enumerate(pts):
        ax.add_patch(Circle((px, py), 1.0, facecolor=C_DOC if i < n - 1 else C_WARN,
                            edgecolor=BLACK, linewidth=0.6, zorder=6))
        put(px, py + 1.5, str(STEP_VALUES[i]), 6.5, BLACK,
            "bold" if i == n - 1 else "normal", va="bottom", ha="center")
        put(px, plot_y0 - 1.4, STEP_LABELS[i], 6.5, BLACK, va="top", ha="center")

    bx0 = X_LEFT + 108.0
    bx1 = X_RIGHT - 4.0
    bw = bx1 - bx0
    bar_h = 4.4

    put(bx0, LEDGER_TOP - 3.2, "S3 token 2,308,944 ＋ S1 未记录", 7, BLACK, "bold",
        max_w=bw)
    bar_y = LEDGER_TOP - LEDGER_DY_TOKEN_BAR
    w_plan = bw * TOKEN_PLAN / TOKEN_TOTAL
    ax.add_patch(Rectangle((bx0, bar_y - bar_h), w_plan, bar_h, facecolor=C_DOC,
                           edgecolor=BLACK, linewidth=0.6, zorder=5))
    ax.add_patch(Rectangle((bx0 + w_plan, bar_y - bar_h), bw - w_plan, bar_h,
                           facecolor=C_DOC_PALE, edgecolor=BLACK, linewidth=0.6,
                           zorder=5))
    put(bx0 + w_plan / 2.0, bar_y - bar_h / 2.0, "规划 898,297", 6, "#FFFFFF",
        va="center", ha="center", max_w=w_plan - 1.0)
    put(bx0 + w_plan + (bw - w_plan) / 2.0, bar_y - bar_h / 2.0, "终判 1,410,647",
        6, BLACK, va="center", ha="center", max_w=bw - w_plan - 1.0)

    put(bx0, LEDGER_TOP - LEDGER_DY_BUDGET_TITLE, "终判输入 4,659 / 28,672 token",
        7, BLACK, "bold", max_w=bw)
    bar2_y = LEDGER_TOP - LEDGER_DY_BUDGET_BAR
    ax.add_patch(Rectangle((bx0, bar2_y - bar_h), bw, bar_h, facecolor=C_TRACK,
                           edgecolor=BLACK, linewidth=0.6, zorder=5))
    w_used = bw * BUDGET_USED / BUDGET_CAP
    ax.add_patch(Rectangle((bx0, bar2_y - bar_h), w_used, bar_h, facecolor=C_DOC,
                           edgecolor=BLACK, linewidth=0.6, zorder=6))
    put(bx0 + w_used / 2.0, bar2_y - bar_h / 2.0, "4,659", 6, "#FFFFFF",
        va="center", ha="center", max_w=w_used - 0.6)
    put(bx1 - 1.2, bar2_y - bar_h / 2.0, "上限 28,672", 6, BLACK, va="center",
        ha="right", max_w=bw - w_used - 2.0)

    gap_y = LEDGER_TOP - LEDGER_DY_GAP_NOTE
    cross(bx0 + 1.8, gap_y, 1.5)
    put(bx0 + 5.0, gap_y, "开发集 299 题 · 留出验证 0", 6.5, C_WARN, "bold",
        va="center", max_w=bw - 6.0)

    # ── 宽度自检（渲染后量真实文本框） ──────────────────────────────────────
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    px_per_mm = fig.get_size_inches()[0] * fig.dpi / W
    overflow = []
    for obj, max_w, text in checks:
        width = obj.get_window_extent(renderer).width / px_per_mm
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
    print(f"主体底边 {cur:.1f} mm · 总账 {LEDGER_TOP:.1f} → {LEDGER_BOTTOM:.1f} mm")


if __name__ == "__main__":
    main()
