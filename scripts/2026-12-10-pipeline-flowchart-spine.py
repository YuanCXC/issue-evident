# -*- coding: utf-8 -*-
"""当前最强流程图（脊柱版）：一条主脊柱 + 分叉/汇合 + 短标签，不加容器框。

样式参照用户手绘草图的结构语言：
  · 阶段只写短名词，不加矩形框；箭头直接从上一个标签落到下一个标签；
  · 并行的工作画成「分叉横杠 → 若干并列项 → 汇合横杠」；
  · 旁支画成从列线向左引出的一条 L 形箭头 + 一句短注；
  · 归为一组的三项用右花括号括起来，右侧写组名；
  · 判定只保留三个关键的，画成菱形，否分支向右引出短注；
  · 读数只作为分支上的短注出现，不单独成列。

与前三版的差别：2026-12-10-pipeline-flowchart.py（色带卡片版）、
2026-12-10-pipeline-flowchart-vp.py（判定节点版）、
2026-12-10-pipeline-flowchart-glyph.py（图形版）都是三栏容器版，
这一版去掉全部容器与读数列。

数据源（只读，不重跑、不调模型）：
  docs/archive/2026-12-09-S3按issue线索排序候选补位.md      214 D 终判、换位闸门与预算
  docs/archive/2026-12-07-S3同宽候选准入.md                 205 / 206 / 208 候选表
  docs/archive/2026-12-07-S3模型查阅计划与源码关系核对.md    200 规划与关系核对
  docs/archive/2026-12-07-S3候选骨架辅助模型规划.md         199 骨架与规划
  docs/archive/2026-12-03-S3字符串候选编号试跑.md            168 冻结接口与输出校验
  docs/design/2026-11-18-S1检索方案.md                      四路 RRF 与单列表提示
  docs/design/2026-11-19-S2至S5跨文件搜索设计.md            有向前向导入与第 11–300 位池

用法：python scripts/2026-12-10-pipeline-flowchart-spine.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "design"
STEM = "2026-12-10-当前最强流程图-脊柱版"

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

# ── 版式常量（单位 mm；整张画布即 A4 纵向 210 × 297） ───────────────────────
X_LEFT = 12.0
X_RIGHT = 198.0
TOP_MARGIN = 11.0
BOTTOM_MARGIN = 10.0

SPINE = 105.0
CODE_X = 62.0

PITCH = 10.4         # 主脊柱相邻标签的行距
LABEL_HALF = 2.4     # 标签半高，箭头让开这一段
BAR_DY = 5.0         # 标签 → 分叉横杠
FORK_TO_ITEM = 5.6   # 分叉横杠 → 并列项标签
ITEM_TO_JOIN = 6.4   # 并列项标签 → 汇合横杠
JOIN_TO_LABEL = 5.0  # 汇合横杠 → 下一个标签
SIDE_ROW = 7.0       # 旁注独占的一行
GROUP_PITCH = 7.2    # S0 三项的行距
DIAMOND_W = 62.0
DIAMOND_H = 12.5
DIAMOND_PAD = 3.2

XS4 = [73.0, 94.0, 115.0, 136.0]
XS3 = [79.0, 105.0, 131.0]

# ── 颜色 ────────────────────────────────────────────────────────────────────
BLACK = "#000000"
C_MUTED = "#8A8A8A"
C_WARN = "#B64342"
C_CENTER = "#8A6A00"   # 中心机制标签
C_DIAMOND = "#FACD9F"
C_ACCENT = "#5B7C99"


def main() -> None:
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, W)
    ax.set_ylim(0.0, H)
    ax.set_axis_off()

    checks: list[tuple[object, float, str]] = []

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

    def line(points, color=BLACK, lw=0.8, ls="-", z=4):
        ax.plot([p[0] for p in points], [p[1] for p in points], color=color,
                linewidth=lw, linestyle=ls, solid_capstyle="butt",
                solid_joinstyle="miter", zorder=z)

    def head(p_from, p_to, color=BLACK, lw=0.8, z=4):
        ax.annotate("", xy=p_to, xytext=p_from,
                    arrowprops=dict(arrowstyle="-|>", color=color, linewidth=lw,
                                    shrinkA=0, shrinkB=0, mutation_scale=8),
                    zorder=z)

    def brace_right(x, y_top, y_bot, c=1.6):
        ym = (y_top + y_bot) / 2.0
        line([(x, y_top), (x + c, y_top - c), (x + c, ym + c), (x + 2 * c, ym),
              (x + c, ym - c), (x + c, y_bot + c), (x, y_bot)], lw=0.7)

    def diamond(x, y, text):
        w, h = DIAMOND_W, DIAMOND_H
        ax.add_patch(Polygon([
            (x - w / 2.0, y), (x, y + h / 2.0), (x + w / 2.0, y), (x, y - h / 2.0),
        ], closed=True, facecolor=C_DIAMOND, edgecolor=BLACK, linewidth=0.8,
            zorder=4))
        put(x, y, text, 7.0, max_w=w - 10.0)

    # ── 游标模型：y 永远是「下一个标签的中心高度」 ──────────────────────────
    y = 0.0

    def label(text, code=None, color=BLACK, weight="bold", size=8.0,
              underline=None):
        nonlocal y
        obj = put(SPINE, y, text, size, color, weight)
        renderer, px_per_mm = measure()
        bb = obj.get_window_extent(renderer)
        if code:
            put(CODE_X, y, code, 6.2, C_MUTED, ha="right")
            line([(CODE_X + 1.2, y), (bb.x0 / px_per_mm - 1.2, y)],
                 color=C_MUTED, lw=0.5, ls=":", z=3)
        if underline:
            line([(bb.x0 / px_per_mm, y - 2.4), (bb.x1 / px_per_mm, y - 2.4)],
                 color=underline, lw=0.7, ls="--", z=5)
        return obj

    def step(dy=PITCH):
        """从一个标签画竖直箭头到下一个标签。"""
        nonlocal y
        line([(SPINE, y - LABEL_HALF), (SPINE, y - dy + LABEL_HALF)])
        head((SPINE, y - LABEL_HALF), (SPINE, y - dy + LABEL_HALF))
        y -= dy

    def fork(xs, texts, side=None):
        """从当前标签下落到分叉横杠，画并列项，汇合，再落到下一个标签。"""
        nonlocal y
        bar_y = y - BAR_DY
        line([(SPINE, y - LABEL_HALF), (SPINE, bar_y)])
        head((SPINE, y - LABEL_HALF), (SPINE, bar_y))
        line([(xs[0], bar_y), (xs[-1], bar_y)])
        item_y = bar_y - FORK_TO_ITEM
        for x, t in zip(xs, texts):
            line([(x, bar_y), (x, item_y + LABEL_HALF)])
            put(x, item_y, t, 7.0)
        if side:
            col, note = side
            side_y = item_y - SIDE_ROW
            join_y = side_y - SIDE_ROW
            for x in xs:
                line([(x, item_y - LABEL_HALF), (x, join_y)])
            line([(col, side_y), (col - 4.4, side_y)])
            head((col, side_y), (col - 4.4, side_y))
            put(col - 5.4, side_y, note, 7.0, ha="right",
                max_w=col - 5.4 - X_LEFT)
        else:
            join_y = item_y - ITEM_TO_JOIN
            for x in xs:
                line([(x, item_y - LABEL_HALF), (x, join_y)])
        line([(xs[0], join_y), (xs[-1], join_y)])
        y = join_y - JOIN_TO_LABEL
        line([(SPINE, join_y), (SPINE, y + LABEL_HALF)])
        head((SPINE, join_y), (SPINE, y + LABEL_HALF))

    def judge(text, no_text, yes_text):
        nonlocal y
        d_top = y - DIAMOND_PAD
        line([(SPINE, y - LABEL_HALF), (SPINE, d_top)])
        head((SPINE, y - LABEL_HALF), (SPINE, d_top))
        dy = d_top - DIAMOND_H / 2.0
        diamond(SPINE, dy, text)
        xr = SPINE + DIAMOND_W / 2.0
        line([(xr, dy), (xr + 11.0, dy)])
        head((xr, dy), (xr + 11.0, dy))
        put(xr + 5.0, dy + 1.6, "否", 6.6)
        put(xr + 12.0, dy, no_text, 7.0, ha="left",
            max_w=X_RIGHT - xr - 12.0)
        d_bot = dy - DIAMOND_H / 2.0
        y = d_bot - DIAMOND_PAD - LABEL_HALF
        line([(SPINE, d_bot), (SPINE, y)])
        head((SPINE, d_bot), (SPINE, y))
        put(SPINE + 2.4, (d_bot + y) / 2.0, yes_text, 6.6, ha="left")
        y -= LABEL_HALF

    # ── 标题 ────────────────────────────────────────────────────────────────
    cur = H - TOP_MARGIN
    put(X_LEFT, cur, "当前最强流程：四路检索 → 模型规划 → 证据闸门候选表",
        9.5, BLACK, "bold", va="top", ha="left", max_w=X_RIGHT - X_LEFT)
    cur -= 5.6
    put(X_LEFT, cur, "299 道有效题 · 金标 321 · 每题 3 次模型调用 · 训练 0",
        7.0, C_MUTED, va="top", ha="left", max_w=X_RIGHT - X_LEFT)
    cur -= 9.0

    # ── 输入 ────────────────────────────────────────────────────────────────
    y = cur
    label("Issue ＋ 修复前仓库", size=8.5)
    step()

    # ── S0：静态图（三项 + 右花括号） ──────────────────────────────────────
    g_top = y
    for i, t in enumerate(["符号表", "五类关系边", "四路倒排"]):
        put(SPINE, g_top - i * GROUP_PITCH, t, 7.5)
    g_bot = g_top - 2 * GROUP_PITCH
    brace_right(SPINE + 13.5, g_top + 2.6, g_bot - 2.6)
    put(SPINE + 19.2, (g_top + g_bot) / 2.0, "静态图", 7.5, ha="left")
    put(CODE_X, g_top, "S0", 6.2, C_MUTED, ha="right")
    y = g_bot - 3.0 - LABEL_HALF
    line([(SPINE, g_bot - 3.0), (SPINE, y)])
    head((SPINE, g_bot - 3.0), (SPINE, y))
    y -= LABEL_HALF

    # ── S1：文件定位（四路分叉 + 全文旁支） ────────────────────────────────
    label("文件定位", code="S1")
    fork(XS4, ["全文", "路径", "符号", "模型提名"],
         side=(XS4[0], "扩展 → 10 个高 idf 词项"))

    label("五路 RRF → 取前 10", weight="normal", size=7.5)
    step()

    # ── S2：导入扩展 ───────────────────────────────────────────────────────
    obj = label("有向前向导入 → 扩展 15", code="S2", weight="normal", size=7.5)
    renderer, px_per_mm = measure()
    right = obj.get_window_extent(renderer).x1 / px_per_mm
    line([(right + 1.4, y), (right + 4.8, y)], color=C_MUTED, lw=0.6)
    put(right + 5.8, y, "邻居限 S1 第 11–300 位", 6.6, C_MUTED, ha="left",
        max_w=X_RIGHT - right - 5.8)
    step()

    label("issue ＋ 15 文件 ＋ 最多 8 文件", weight="normal", size=7.5)
    step()

    # ── S3-a：查阅规划 ─────────────────────────────────────────────────────
    label("查阅规划", code="S3-a")
    fork(XS4, ["路径", "符号", "条件", "行为"])

    label("≤3 条计划", weight="normal", size=7.5)
    judge("路径 / 符号可绑定？", "不参与检索（897 → 882）", "是")

    # ── S3-b：候选表构造（中心机制） ───────────────────────────────────────
    label("候选表构造 ★", code="S3-b", color=C_CENTER)
    fork(XS3, ["宽索引检索", "填满 25–26 席", "证据闸门"])

    label("逐席附证据", weight="normal", size=7.5)
    judge("不降级且 ≥1 项更强？", "整表不动（254 题）", "换 1 席")

    # ── S3-c：读预算分配（零机制读数） ─────────────────────────────────────
    label("读预算分配", code="S3-c", underline=C_WARN)
    fork(XS3, ["席位", "顺序", "每席行数"])

    label("三项均 0 读数", weight="normal", size=7.5, color=C_WARN)
    step()

    # ── S3-d：终判 ─────────────────────────────────────────────────────────
    label("终判", code="S3-d")
    judge("10 个 ID 合法互异？", "按候选序补齐", "是")

    # ── 输出 ────────────────────────────────────────────────────────────────
    obj = label("输出 10 个互异函数", size=8.5)
    renderer, px_per_mm = measure()
    right = obj.get_window_extent(renderer).x1 / px_per_mm
    put(right + 2.6, y, "Recall@10 208/321", 7.0, C_ACCENT, weight="bold",
        ha="left", max_w=X_RIGHT - right - 2.6)
    flow_bottom = y - 3.0

    # ── 底部：图例一行 + 缺口一行 ──────────────────────────────────────────
    ly = BOTTOM_MARGIN + 9.0
    lx = X_LEFT
    ax.add_patch(Polygon([
        (lx, ly), (lx + 1.9, ly + 1.5), (lx + 3.8, ly), (lx + 1.9, ly - 1.5),
    ], closed=True, facecolor=C_DIAMOND, edgecolor=BLACK, linewidth=0.6,
        zorder=4))
    put(lx + 5.0, ly, "程序判定", 6.5, ha="left")
    lx += 18.0
    put(lx, ly, "★", 7.0, C_CENTER, ha="left")
    put(lx + 4.0, ly, "中心机制", 6.5, ha="left")
    lx += 17.0
    line([(lx, ly), (lx + 4.6, ly)], color=C_WARN, lw=0.7, ls="--", z=4)
    put(lx + 5.6, ly, "零机制读数", 6.5, ha="left")
    lx += 21.0
    line([(lx, ly), (lx + 4.6, ly)], color=C_MUTED, lw=0.5, ls=":", z=4)
    put(lx + 5.6, ly, "阶段代号", 6.5, ha="left")

    gy = BOTTOM_MARGIN + 3.4
    put(X_LEFT, gy, "S3 token 2,308,944（规划 898,297 ＋ 终判 1,410,647）· "
                    "S1 token 未记录 · 开发集 299 题，留出验证 0",
        6.5, C_MUTED, ha="left", max_w=X_RIGHT - X_LEFT)

    if flow_bottom < gy + 4.0:
        raise SystemExit(f"流程超出可用高度：底边 {flow_bottom:.1f} mm，"
                         f"图例顶 {gy + 4.0:.1f} mm")

    # ── 宽度自检（渲染后量真实文本框） ──────────────────────────────────────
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
    print(f"流程底边 {flow_bottom:.1f} mm · 图例 {ly:.1f} mm · 下边界 {BOTTOM_MARGIN} mm")


if __name__ == "__main__":
    main()
