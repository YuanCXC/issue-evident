# -*- coding: utf-8 -*-
"""当前最强流程图（规范版）：按流程图规范区分步骤类型，不照搬手绘草图。

与前四版的差别：
  · 2026-12-10-pipeline-flowchart.py（色带卡片版）、-vp.py（判定节点版）、
    -glyph.py（图形版）都是三栏容器版；
  · -spine.py（脊柱版）照用户手绘草图的结构语言画，把「一条计划的字段」和
    「候选表构造的三个顺序步骤」也画成了分叉汇合，语义不对；
  · 这一版按流程图规范重画，每种步骤只用一种形状：
      终端 = 跑道形；程序步骤 = 细线圆角矩形；模型调用 = 双线圆角矩形；
      程序判定 = 菱形；数据交接 = 平行四边形；并行路 = 分叉横杠 + 汇合横杠；
      一条计划的字段 = 卡片内的一排小标签；席位 = 一排单元格。
    阶段名与代号写在左侧一列，图形区不再放阶段名。

数据源（只读，不重跑、不调模型）：
  docs/design/2026-11-18-S1检索方案.md                      四路 RRF 与单列表提示
  docs/design/2026-11-19-S2至S5跨文件搜索设计.md             有向前向导入与第 11–300 位池
  docs/archive/2026-12-07-S3模型编写查阅计划.md               198 规划输入与 897 条计划
  docs/archive/2026-12-07-S3候选骨架辅助模型规划.md          199 骨架与规划 token
  docs/archive/2026-12-07-S3模型查阅计划与源码关系核对.md     200 计划字段与关系核对
  docs/archive/2026-12-07-S3同宽候选准入.md                  205 / 206 / 208 候选表
  docs/archive/2026-12-09-S3按issue线索排序候选补位.md       214 D 换位闸门与终判
  docs/archive/2026-12-03-S3字符串候选编号试跑.md            168 冻结接口

用法：python scripts/2026-12-10-pipeline-flowchart-standard.py
"""
from __future__ import annotations

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "design"
STEM = "2026-12-10-当前最强流程图-规范版"

W = 210.0
H = 297.0

matplotlib.rcParams.update({
    "font.family": ["Arial", "Microsoft YaHei"],
    "font.sans-serif": ["Arial", "Microsoft YaHei", "DejaVu Sans"],
    "font.size": 7.0,
    "axes.unicode_minus": False,
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
})

# ── 版式常量（单位 mm；整张画布即 A4 纵向 210 × 297；y 轴向下） ─────────────
X_LEFT = 14.0
X_RIGHT = 196.0
RULE_X = 44.0          # 左侧阶段列与图形区的分界细线
SPINE = 105.0

TITLE_Y = 11.0
SUB_Y = 16.6

BAND_X0, BAND_X1 = 52.0, 158.0
XS4 = [64.0, 91.33, 118.67, 146.0]
ROUTE_W = 24.0

# 纵向游标：每个元素占 [top, bot]，箭头占相邻元素之间的空隙
IN_TOP, IN_BOT = 23.0, 32.0
S0_TOP, S0_BOT = 36.0, 50.0
S1_FORK = 54.0
S1_CHIP_CY, S1_CHIP_H = 60.5, 7.0
S1_MERGE = 69.0
S1_POOL_CY = 75.0
S1_MODEL_TOP, S1_MODEL_BOT = 81.0, 90.0
S1_OUT_CY = 96.0
S2_TOP, S2_BOT = 103.0, 114.0
S2_OUT_CY = 120.0
S3A_MODEL_TOP, S3A_MODEL_BOT = 127.0, 136.0
S3A_CARD_TOP, S3A_CARD_BOT = 139.0, 151.0
S3A_FILTER_CY = 157.0
S3B_LABEL_CY = 166.0
S3B_STRIP_CY = 173.5
S3B_DIAM_TOP, S3B_DIAM_BOT = 181.0, 193.0
S3B_OUT_CY = 202.0
S3C_TOP, S3C_BOT = 209.0, 223.0
S3C_CHIP_CY = 229.0
S3D_MODEL_TOP, S3D_MODEL_BOT = 235.0, 244.0
S3D_DIAM_TOP, S3D_DIAM_BOT = 247.0, 259.0
OUT_TOP, OUT_BOT = 265.0, 274.0
LEGEND_Y = 281.0
NOTE_Y = 286.5

# ── 颜色 ────────────────────────────────────────────────────────────────────
BLACK = "#000000"
C_MUTED = "#8A8A8A"
C_RULE = "#D8D8D8"
C_BAND = "#FAFAFA"
C_BAND_EDGE = "#C8C8C8"
C_MODEL = "#EDEDED"
C_DATA = "#EAF0F4"
C_DATA_EDGE = "#5B7C99"
C_DIAMOND = "#FACD9F"
C_WARN = "#B64342"
C_CENTER = "#8A6A00"
C_SEAT_CORE = "#3A3A3A"
C_SEAT_FILL = "#C3D0DB"
C_ACCENT = "#5B7C99"


def main() -> None:
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, W)
    ax.set_ylim(H, 0.0)
    ax.set_axis_off()

    checks: list[tuple[object, float, str]] = []

    # ── 基础绘图 ────────────────────────────────────────────────────────────
    def put(x, y, s, size=7.0, color=BLACK, weight="normal", va="center",
            ha="center", max_w=None, z=6):
        obj = ax.text(x, y, s, fontsize=size, color=color, fontweight=weight,
                      va=va, ha=ha, zorder=z)
        if max_w is not None:
            checks.append((obj, max_w, s))
        return obj

    def measure():
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        px_per_mm = fig.get_size_inches()[0] * fig.dpi / W
        return renderer, px_per_mm

    def width_of(obj):
        renderer, px_per_mm = measure()
        return obj.get_window_extent(renderer).width / px_per_mm

    def poly(pts, fc="none", ec=BLACK, lw=0.6, ls="-", z=3):
        ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec,
                             linewidth=lw, linestyle=ls, zorder=z))

    def line(points, color=BLACK, lw=0.7, ls="-", z=2):
        ax.plot([p[0] for p in points], [p[1] for p in points], color=color,
                linewidth=lw, linestyle=ls, solid_capstyle="butt",
                solid_joinstyle="miter", zorder=z)

    def head(p_from, p_to, color=BLACK, lw=0.7, z=4):
        ax.annotate("", xy=p_to, xytext=p_from,
                    arrowprops=dict(arrowstyle="-|>", color=color, linewidth=lw,
                                    shrinkA=0, shrinkB=0, mutation_scale=7),
                    zorder=z)

    def arrow(p_from, p_to, color=BLACK, lw=0.7):
        line([p_from, p_to], color=color, lw=lw, z=2)
        head(p_from, p_to, color=color, lw=lw, z=4)

    # ── 形状 ────────────────────────────────────────────────────────────────
    def rrect_pts(cx, cy, w, h, r, n=6):
        x0, x1 = cx - w / 2.0, cx + w / 2.0
        y0, y1 = cy - h / 2.0, cy + h / 2.0
        r = min(r, w / 2.0, h / 2.0)
        pts = []
        for ccx, ccy, a0, a1 in ((x0 + r, y0 + r, 180.0, 270.0),
                                 (x1 - r, y0 + r, 270.0, 360.0),
                                 (x1 - r, y1 - r, 0.0, 90.0),
                                 (x0 + r, y1 - r, 90.0, 180.0)):
            for i in range(n + 1):
                a = math.radians(a0 + (a1 - a0) * i / n)
                pts.append((ccx + r * math.cos(a), ccy + r * math.sin(a)))
        return pts

    def terminal(cx, cy, w, h, text, size=8.0):
        poly(rrect_pts(cx, cy, w, h, h / 2.0, n=10), fc="white", ec=BLACK, lw=1.0)
        put(cx, cy, text, size, BLACK, "bold", max_w=w - 8.0)

    def proc(cx, cy, w, h, text, size=7.0, fill="white"):
        poly(rrect_pts(cx, cy, w, h, 1.2), fc=fill, ec=BLACK, lw=0.6)
        put(cx, cy, text, size, max_w=w - 4.0)

    def model_box(cx, cy, w, h, text, size=7.0):
        poly(rrect_pts(cx, cy, w, h, 2.2), fc=C_MODEL, ec=BLACK, lw=1.1)
        poly(rrect_pts(cx, cy, w - 2.2, h - 2.2, 1.3), fc="none", ec=BLACK, lw=0.45)
        put(cx, cy, text, size, max_w=w - 7.0)

    def data_chip(cx, cy, w, h, text, size=6.8):
        s = h * 0.42
        x0, x1 = cx - w / 2.0, cx + w / 2.0
        y0, y1 = cy - h / 2.0, cy + h / 2.0
        poly([(x0 + s, y0), (x1, y0), (x1 - s, y1), (x0, y1)],
             fc=C_DATA, ec=C_DATA_EDGE, lw=0.6, z=5)
        put(cx, cy, text, size, max_w=w - s - 2.4, z=7)

    def diamond(cx, cy, w, h, text, size=7.0):
        poly([(cx, cy - h / 2.0), (cx + w / 2.0, cy), (cx, cy + h / 2.0),
              (cx - w / 2.0, cy)], fc=C_DIAMOND, ec=BLACK, lw=0.7)
        put(cx, cy, text, size, max_w=w * 0.62)

    def band(x0, x1, y0, y1):
        poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
             fc=C_BAND, ec=C_BAND_EDGE, lw=0.5, z=1)

    # ── 图标 ────────────────────────────────────────────────────────────────
    def icon_table(cx, cy, s=6.0):
        cell = s / 3.0
        for i in range(3):
            for j in range(3):
                x = cx - s / 2.0 + i * cell
                y = cy - s / 2.0 + j * cell
                poly([(x + 0.2, y + 0.2), (x + cell - 0.2, y + 0.2),
                      (x + cell - 0.2, y + cell - 0.2), (x + 0.2, y + cell - 0.2)],
                     fc="white", ec=BLACK, lw=0.4, z=4)

    def icon_graph(cx, cy, s=6.0):
        nodes = [(cx - s / 2.0 + 0.9, cy + s / 2.0 - 0.9),
                 (cx + s / 2.0 - 0.9, cy + s / 2.0 - 0.9),
                 (cx, cy - s / 2.0 + 0.9)]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            line([nodes[a], nodes[b]], lw=0.4, z=3)
        for x, y in nodes:
            ax.add_patch(Circle((x, y), 0.9, facecolor=BLACK, edgecolor="none",
                                zorder=4))

    def icon_lists(cx, cy, s=6.0):
        for k, frac in enumerate((1.0, 0.8, 0.6, 0.9)):
            y = cy - s / 2.0 + 0.6 + k * (s - 1.2) / 3.0
            line([(cx - s / 2.0, y), (cx - s / 2.0 + s * frac, y)], lw=0.9, z=4)

    def seat_strip(x0, cy, n_core, n_fill, cw=3.2, gap=0.8, h=5.0, swap_at=22):
        for i in range(n_core + n_fill):
            x = x0 + i * (cw + gap)
            fc = C_SEAT_CORE if i < n_core else C_SEAT_FILL
            poly([(x, cy - h / 2.0), (x + cw, cy - h / 2.0),
                  (x + cw, cy + h / 2.0), (x, cy + h / 2.0)],
                 fc=fc, ec="none", lw=0.0, z=4)
            if i == swap_at:
                poly([(x, cy - h / 2.0), (x + cw, cy - h / 2.0),
                      (x + cw, cy + h / 2.0), (x, cy + h / 2.0)],
                     fc="none", ec=C_CENTER, lw=0.9, z=5)

    # ── 标题 ────────────────────────────────────────────────────────────────
    put(X_LEFT, TITLE_Y, "当前最强流程：四路检索 → 模型规划 → 证据闸门候选表",
        9.5, BLACK, "bold", va="top", ha="left", max_w=X_RIGHT - X_LEFT)
    put(X_LEFT, SUB_Y,
        "299 道有效题 · 金标 321 · 每题 3 次模型调用 · issue 代码执行 0 · 训练 0",
        7.0, C_MUTED, va="top", ha="left", max_w=X_RIGHT - X_LEFT)

    line([(RULE_X, 21.0), (RULE_X, 276.0)], color=C_RULE, lw=0.5, z=1)

    # ── 左侧阶段列 ──────────────────────────────────────────────────────────
    def stage(cy, name, code=None, star=False):
        x = X_LEFT
        if star:
            put(x + 1.5, cy - 2.2, "★", 8.0, C_CENTER, ha="left")
            x += 4.2
        put(x, cy - 2.2, name, 8.0, BLACK, "bold", ha="left",
            max_w=RULE_X - x - 2.0)
        if code:
            put(X_LEFT, cy + 2.6, code, 6.2, C_MUTED, ha="left",
                max_w=RULE_X - X_LEFT - 2.0)

    stage((IN_TOP + IN_BOT) / 2.0, "输入")
    stage((S0_TOP + S0_BOT) / 2.0, "静态预处理", "S0 · 程序 · 0 调用")
    stage(76.0, "文件定位", "S1 · 1 次模型调用")
    stage((S2_TOP + S2_BOT) / 2.0, "导入扩展", "S2 · 程序 · 0 调用")
    stage(143.0, "查阅规划", "S3-a · 1 次模型调用")
    stage(185.0, "候选表构造", "S3-b · 程序 · 0 调用", star=True)
    stage((S3C_TOP + S3C_BOT) / 2.0, "读预算分配", "S3-c · 程序 · 0 调用")
    stage(247.0, "终判", "S3-d · 1 次模型调用")
    stage((OUT_TOP + OUT_BOT) / 2.0, "输出")

    # ── 输入终端 ────────────────────────────────────────────────────────────
    terminal(SPINE, (IN_TOP + IN_BOT) / 2.0, 62.0, IN_BOT - IN_TOP,
             "Issue ＋ 修复前仓库", 8.5)
    arrow((SPINE, IN_BOT), (SPINE, S0_TOP))

    # ── S0 静态预处理 ───────────────────────────────────────────────────────
    band(BAND_X0, BAND_X1, S0_TOP, S0_BOT)
    s0_cy = (S0_TOP + S0_BOT) / 2.0
    for x, icon, text in ((70.0, icon_table, "符号表"),
                          (SPINE, icon_graph, "五类关系边"),
                          (140.0, icon_lists, "四路倒排")):
        icon(x, s0_cy - 2.2)
        put(x, s0_cy + 3.9, text, 7.0, max_w=34.0)
    arrow((SPINE, S0_BOT), (SPINE, S1_FORK))

    # ── S1 文件定位：四路规则 → 候选池 → 模型单列表 → 五榜 RRF ──────────────
    line([(XS4[0], S1_FORK), (XS4[-1], S1_FORK)], lw=0.7)
    for x, text in zip(XS4, ("全文 BM25", "路径 BM25", "符号交集", "PRF 扩展")):
        line([(x, S1_FORK), (x, S1_CHIP_CY - S1_CHIP_H / 2.0)], lw=0.7)
        proc(x, S1_CHIP_CY, ROUTE_W, S1_CHIP_H, text, 7.0)
        line([(x, S1_CHIP_CY + S1_CHIP_H / 2.0), (x, S1_MERGE)], lw=0.7)
    line([(XS4[0], S1_MERGE), (XS4[-1], S1_MERGE)], lw=0.7)
    put(XS4[-1] + 3.0, S1_MERGE, "四路 RRF", 6.6, ha="left",
        max_w=X_RIGHT - XS4[-1] - 3.0)
    arrow((SPINE, S1_MERGE), (SPINE, S1_POOL_CY - 3.0))
    data_chip(SPINE, S1_POOL_CY, 26.0, 6.0, "规则候选池")
    put(SPINE + 16.0, S1_POOL_CY, "剔除测试文件 · 0 调用", 6.2, C_MUTED, ha="left",
        max_w=X_RIGHT - SPINE - 16.0)
    arrow((SPINE, S1_POOL_CY + 3.0), (SPINE, S1_MODEL_TOP))
    model_box(SPINE, (S1_MODEL_TOP + S1_MODEL_BOT) / 2.0, 62.0,
              S1_MODEL_BOT - S1_MODEL_TOP, "模型 ① 在候选池内给出单列表顺序", 7.0)
    arrow((SPINE, S1_MODEL_BOT), (SPINE, S1_OUT_CY - 3.0))
    data_chip(SPINE, S1_OUT_CY, 24.0, 6.0, "前 10 文件")
    put(SPINE + 15.0, S1_OUT_CY, "四路 ＋ 模型列表 RRF · 覆盖 257/299 目标文件",
        6.2, C_MUTED, ha="left", max_w=X_RIGHT - SPINE - 15.0)
    arrow((SPINE, S1_OUT_CY + 3.0), (SPINE, S2_TOP))

    # ── S2 导入扩展 ─────────────────────────────────────────────────────────
    band(BAND_X0, BAND_X1, S2_TOP, S2_BOT)
    s2_cy = (S2_TOP + S2_BOT) / 2.0
    dot_x = 58.0
    for i in range(10):
        ax.add_patch(Circle((dot_x + i * 3.2, s2_cy), 1.1, facecolor=C_SEAT_CORE,
                            edgecolor="none", zorder=4))
    arrow((dot_x + 31.0, s2_cy), (dot_x + 38.0, s2_cy), lw=0.6)
    for i in range(5):
        ax.add_patch(Circle((dot_x + 41.0 + i * 3.2, s2_cy), 1.1,
                            facecolor="white", edgecolor=C_SEAT_CORE,
                            linewidth=0.6, zorder=4))
    put(119.0, s2_cy - 2.2, "＋5 个有向前向导入邻居", 7.0, ha="left",
        max_w=BAND_X1 - 119.0 - 3.0)
    put(119.0, s2_cy + 2.8, "限 S1 第 11–300 位 · 按 S1 名次", 6.2, C_MUTED,
        ha="left", max_w=BAND_X1 - 119.0 - 3.0)
    arrow((SPINE, S2_BOT), (SPINE, S2_OUT_CY - 3.0))
    data_chip(SPINE, S2_OUT_CY, 24.0, 6.0, "15 文件")
    put(SPINE + 15.0, S2_OUT_CY, "42 道漏题补回 10", 6.2, C_MUTED, ha="left",
        max_w=X_RIGHT - SPINE - 15.0)
    arrow((SPINE, S2_OUT_CY + 3.0), (SPINE, S3A_MODEL_TOP))

    # ── S3-a 查阅规划：模型写计划 → 计划卡 → 程序核对范围 ───────────────────
    model_box(SPINE, (S3A_MODEL_TOP + S3A_MODEL_BOT) / 2.0, 64.0,
              S3A_MODEL_BOT - S3A_MODEL_TOP, "模型 ② 写出至多 3 条查阅计划", 7.0)
    put(SPINE + 33.0, S3A_MODEL_TOP + 2.8, "＋ ≤8 个额外索引文件", 6.2, C_MUTED,
        ha="left", max_w=X_RIGHT - SPINE - 33.0)
    put(SPINE + 33.0, S3A_MODEL_BOT - 2.8, "＋ 候选骨架（定义行 ＋ 行为原句）", 6.2,
        C_MUTED, ha="left", max_w=X_RIGHT - SPINE - 33.0)
    arrow((SPINE, S3A_MODEL_BOT), (SPINE, S3A_CARD_TOP))
    card_x0, card_x1 = 50.0, 160.0
    poly([(card_x0, S3A_CARD_TOP), (card_x1 - 4.0, S3A_CARD_TOP),
          (card_x1, S3A_CARD_TOP + 4.0), (card_x1, S3A_CARD_BOT),
          (card_x0, S3A_CARD_BOT)], fc="white", ec=BLACK, lw=0.6)
    line([(card_x1 - 4.0, S3A_CARD_TOP), (card_x1 - 4.0, S3A_CARD_TOP + 4.0),
          (card_x1, S3A_CARD_TOP + 4.0)], lw=0.5)
    put(card_x0 + 3.0, S3A_CARD_TOP + 2.6, "每条计划", 6.2, C_MUTED, ha="left")
    fields = ["路径", "符号", "触发条件", "行为", "两端操作", "关系类型", "可排除操作"]
    chip_w = [w * 2.3 + 4.4 for w in (2, 2, 4, 2, 4, 4, 5)]
    gap = 1.6
    total = sum(chip_w) + gap * (len(fields) - 1)
    x = SPINE - total / 2.0
    field_cy = S3A_CARD_TOP + 7.6
    for text, w in zip(fields, chip_w):
        cx = x + w / 2.0
        poly(rrect_pts(cx, field_cy, w, 6.4, 1.0), fc=C_BAND, ec=C_BAND_EDGE, lw=0.5)
        put(cx, field_cy, text, 6.5, max_w=w - 1.6)
        x += w + gap
    arrow((SPINE, S3A_CARD_BOT), (SPINE, S3A_FILTER_CY - 3.0))
    data_chip(SPINE, S3A_FILTER_CY, 44.0, 6.0, "299 题 → 897 条查阅计划", 6.5)
    put(SPINE + 25.0, S3A_FILTER_CY, "882 条可绑定到实际文件范围", 6.2, C_MUTED,
        ha="left", max_w=X_RIGHT - SPINE - 25.0)
    arrow((SPINE, S3A_FILTER_CY + 3.0), (SPINE, S3B_LABEL_CY - 4.0))

    # ── S3-b 候选表构造（中心机制）：两路来源 → 席位条 → 换位闸门 ───────────
    put(93.0, S3B_LABEL_CY, "原候选 19–20 席", 6.8, max_w=44.0)
    put(145.0, S3B_LABEL_CY, "宽索引检索 → 补 6 席", 6.8, max_w=44.0)
    for x in (93.0, 145.0):
        line([(x, S3B_LABEL_CY + 2.2), (x, S3B_STRIP_CY - 2.6)], lw=0.6)
        head((x, S3B_LABEL_CY + 2.2), (x, S3B_STRIP_CY - 2.6), lw=0.6)
    seat_strip(53.4, S3B_STRIP_CY, 20, 6)
    put(161.0, S3B_STRIP_CY, "每席附源码证据记录", 6.6, C_MUTED, ha="left",
        max_w=X_RIGHT - 161.0)
    arrow((SPINE, S3B_STRIP_CY + 2.5), (SPINE, S3B_DIAM_TOP))
    d_cy = (S3B_DIAM_TOP + S3B_DIAM_BOT) / 2.0
    diamond(SPINE, d_cy, 70.0, S3B_DIAM_BOT - S3B_DIAM_TOP,
            "有可装入的新增核验线索？")
    xr = SPINE + 35.0
    line([(xr, d_cy), (xr + 9.0, d_cy)], lw=0.7)
    head((xr, d_cy), (xr + 9.0, d_cy))
    put(xr + 4.5, d_cy - 1.8, "否", 6.4)
    data_chip(xr + 9.0 + 22.0, d_cy, 42.0, 8.0, "保留 208 原表 · 254 题", 6.8)
    arrow((SPINE, S3B_DIAM_BOT), (SPINE, S3B_OUT_CY - 3.0))
    put(SPINE + 2.6, (S3B_DIAM_BOT + S3B_OUT_CY - 3.0) / 2.0,
        "是 · 换 1 席 · 45 题", 6.6, ha="left", max_w=X_RIGHT - SPINE - 2.6)
    data_chip(SPINE, S3B_OUT_CY, 34.0, 6.0, "25–26 席候选表")
    put(SPINE + 20.0, S3B_OUT_CY, "覆盖 236/321 金标", 6.2, C_MUTED, ha="left",
        max_w=X_RIGHT - SPINE - 20.0)
    arrow((SPINE, S3B_OUT_CY + 3.0), (SPINE, S3C_TOP))

    # ── S3-c 读预算分配（零机制读数） ───────────────────────────────────────
    band(BAND_X0, BAND_X1, S3C_TOP, S3C_BOT)
    for x, text in ((72.0, "哪些席位"), (SPINE, "先后顺序"), (138.0, "每席行数")):
        proc(x, S3C_TOP + 5.0, 28.0, 7.0, text, 6.8)
    warn = put(SPINE, S3C_BOT - 3.6, "三项均 0 读数 · 源码预算沿用 208", 6.2, C_WARN,
               max_w=BAND_X1 - BAND_X0 - 6.0)
    warn_w = width_of(warn)
    line([(SPINE - warn_w / 2.0, S3C_BOT - 1.8),
          (SPINE + warn_w / 2.0, S3C_BOT - 1.8)], color=C_WARN, lw=0.7, ls="--",
         z=4)
    arrow((SPINE, S3C_BOT), (SPINE, S3C_CHIP_CY - 3.0))
    data_chip(SPINE, S3C_CHIP_CY, 22.0, 6.0, "源码卡")

    # ── S3-d 终判：模型交付 → 程序校验 ──────────────────────────────────────
    arrow((SPINE, S3C_CHIP_CY + 3.0), (SPINE, S3D_MODEL_TOP))
    model_box(SPINE, (S3D_MODEL_TOP + S3D_MODEL_BOT) / 2.0, 76.0,
              S3D_MODEL_BOT - S3D_MODEL_TOP,
              "模型 ③ 交付 10 个互异函数（299/299 交满）", 7.0)
    arrow((SPINE, S3D_MODEL_BOT), (SPINE, S3D_DIAM_TOP))
    t_cy = (S3D_DIAM_TOP + S3D_DIAM_BOT) / 2.0
    diamond(SPINE, t_cy, 64.0, S3D_DIAM_BOT - S3D_DIAM_TOP, "10 个 ID 合法互异？")
    xr = SPINE + 32.0
    line([(xr, t_cy), (xr + 9.0, t_cy)], lw=0.7)
    head((xr, t_cy), (xr + 9.0, t_cy))
    put(xr + 4.5, t_cy - 1.8, "否", 6.4)
    data_chip(xr + 9.0 + 22.0, t_cy, 42.0, 8.0, "按候选序补齐 · 0 次触发", 6.8)
    arrow((SPINE, S3D_DIAM_BOT), (SPINE, OUT_TOP))
    put(SPINE + 2.6, (S3D_DIAM_BOT + OUT_TOP) / 2.0, "是", 6.4, ha="left")

    # ── 输出终端 ────────────────────────────────────────────────────────────
    terminal(SPINE, (OUT_TOP + OUT_BOT) / 2.0, 62.0, OUT_BOT - OUT_TOP,
             "输出 10 个互异函数", 8.0)
    put(SPINE + 35.0, (OUT_TOP + OUT_BOT) / 2.0, "Recall@10 208/321 · 64.80%",
        8.0, C_ACCENT, "bold", ha="left", max_w=X_RIGHT - SPINE - 35.0)

    # ── 图例一行（按实测文本宽度排布） ──────────────────────────────────────
    def legend_item(lx, draw_icon, text, icon_w):
        draw_icon(lx)
        obj = put(lx + icon_w + 1.6, LEGEND_Y, text, 6.2, ha="left")
        return lx + icon_w + 1.6 + width_of(obj) + 5.0

    def li_proc(lx):
        poly(rrect_pts(lx + 2.5, LEGEND_Y, 5.0, 3.2, 0.8), fc="white", ec=BLACK, lw=0.6)

    def li_model(lx):
        poly(rrect_pts(lx + 2.5, LEGEND_Y, 5.0, 3.6, 1.0), fc=C_MODEL, ec=BLACK, lw=0.9)
        poly(rrect_pts(lx + 2.5, LEGEND_Y, 3.4, 2.0, 0.6), fc="none", ec=BLACK, lw=0.4)

    def li_diamond(lx):
        poly([(lx + 2.5, LEGEND_Y - 1.9), (lx + 5.0, LEGEND_Y),
              (lx + 2.5, LEGEND_Y + 1.9), (lx, LEGEND_Y)],
             fc=C_DIAMOND, ec=BLACK, lw=0.6)

    def li_data(lx):
        poly([(lx + 1.2, LEGEND_Y - 1.6), (lx + 5.0, LEGEND_Y - 1.6),
              (lx + 3.8, LEGEND_Y + 1.6), (lx, LEGEND_Y + 1.6)],
             fc=C_DATA, ec=C_DATA_EDGE, lw=0.6)

    def li_star(lx):
        put(lx + 1.5, LEGEND_Y, "★", 7.0, C_CENTER, ha="left")

    def li_warn(lx):
        line([(lx, LEGEND_Y), (lx + 5.0, LEGEND_Y)], color=C_WARN, lw=0.7, ls="--", z=4)

    def li_seat(lx):
        poly([(lx + 0.6, LEGEND_Y - 1.6), (lx + 3.8, LEGEND_Y - 1.6),
              (lx + 3.8, LEGEND_Y + 1.6), (lx + 0.6, LEGEND_Y + 1.6)],
             fc=C_SEAT_FILL, ec=C_CENTER, lw=0.9)

    lx = X_LEFT
    for draw_icon, text, icon_w in (
        (li_proc, "程序步骤", 5.0),
        (li_model, "模型调用", 5.0),
        (li_diamond, "程序判定", 5.0),
        (li_data, "数据交接", 5.0),
        (li_star, "中心机制", 3.0),
        (li_warn, "零机制读数", 5.0),
        (li_seat, "换位席", 4.0),
    ):
        lx = legend_item(lx, draw_icon, text, icon_w)
    legend_right = lx - 5.0

    # ── 缺口一行 ────────────────────────────────────────────────────────────
    put(X_LEFT, NOTE_Y,
        "S3 token 2,308,944（规划 898,297 ＋ 终判 1,410,647）· S1 token 未记录 · "
        "开发集 299 题 · 留出验证 0",
        6.2, C_MUTED, ha="left", max_w=X_RIGHT - X_LEFT)

    # ── 自检 ────────────────────────────────────────────────────────────────
    if OUT_BOT + 2.0 > LEGEND_Y - 2.2:
        raise SystemExit(f"流程超出可用高度：输出底 {OUT_BOT:.1f} mm，"
                         f"图例 {LEGEND_Y:.1f} mm")
    if legend_right > X_RIGHT:
        raise SystemExit(f"图例超出右边界：{legend_right:.1f} mm > {X_RIGHT} mm")
    if NOTE_Y + 1.6 > H - 8.0:
        raise SystemExit(f"缺口行超出下边界：{NOTE_Y + 1.6:.1f} mm")

    renderer, px_per_mm = measure()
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
    print(f"输出底 {OUT_BOT:.1f} mm · 图例 {LEGEND_Y:.1f} mm · "
          f"图例右 {legend_right:.1f} mm · 缺口行 {NOTE_Y:.1f} mm")


if __name__ == "__main__":
    main()
