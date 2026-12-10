# -*- coding: utf-8 -*-
"""当前最强流程图（判定节点版）：按 Visual Paradigm 流程图样式重画。

样式取自 https://online.visual-paradigm.com/cn/diagrams/features/flowchart-tool/
页面上的模板图例：
  矩形 ＝ 处理，白底黑边；六边形 ＝ 判定，浅橙平涂；
  圆 ＝ 起止，浅粉平涂；正交折线 ＋ 实心三角箭头；判定分支贴「是 / 否」。

与 2026-12-10-pipeline-flowchart.py 的差别：把三处程序侧判定显式画成六边形
节点，并补上判定两侧的读数分支。判定条件逐条取自下列报告的原文规则。

数据源（只读，不重跑、不调模型）：
  docs/archive/2026-12-09-S3按issue线索排序候选补位.md      214 D 终判、换位闸门与预算
  docs/archive/2026-12-07-S3同宽候选准入.md                 205 / 206 / 208 候选表
  docs/archive/2026-12-07-S3模型查阅计划与源码关系核对.md    200 规划与关系核对
  docs/archive/2026-12-07-S3候选骨架辅助模型规划.md         199 骨架与规划
  docs/archive/2026-12-03-S3字符串候选编号试跑.md            168 冻结接口与输出校验
  docs/design/2026-11-18-S1检索方案.md                      四路 RRF 与单列表提示
  docs/design/2026-11-19-S2至S5跨文件搜索设计.md            有向前向导入与第 11–300 位池

用法：python scripts/2026-12-10-pipeline-flowchart-vp.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Ellipse, Polygon, Rectangle

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "design"
STEM = "2026-12-10-当前最强流程图-判定节点版"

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
TOP_MARGIN = 9.0
BOTTOM_MARGIN = 7.0
X_LEFT = 14.0
X_RIGHT = 196.0

SPINE_CX = 62.0
BOX_W = 92.0
BOX_X0 = SPINE_CX - BOX_W / 2.0
BOX_X1 = SPINE_CX + BOX_W / 2.0
BOX_PAD = 4.0
TEXT_MAX_W = BOX_W - 2.0 * BOX_PAD

HEX_W = 76.0
HEX_X0 = SPINE_CX - HEX_W / 2.0
HEX_X1 = SPINE_CX + HEX_W / 2.0
HEX_H = 10.0
HEX_TEXT_MAX_W = HEX_W - 12.0

SIDE_X0 = 120.0
SIDE_X1 = 196.0
SIDE_CX = (SIDE_X0 + SIDE_X1) / 2.0
SIDE_TEXT_MAX_W = SIDE_X1 - SIDE_X0 - 8.0

CIRCLE_D = 9.0
GAP = 4.2
LINE_PITCH = 3.6
TITLE_ROW = 4.8
BOX_PAD_Y = 2.4

# ── 颜色：取自 VP 示例图的平涂色 ───────────────────────────────────────────
BLACK = "#000000"
C_DECISION = "#FACD9F"   # 判定六边形，浅橙
C_TERMINAL = "#F4CCCB"   # 起止圆，浅粉
C_CENTER = "#FBE69A"     # 中心机制，浅黄
C_NOTE = "#F7F7F7"       # 总账便签，浅灰
C_WARN = "#B64342"       # 零机制读数

LEGEND_ITEMS = [
    (C_CENTER, "-", "黄底粗边 ＝ 中心机制"),
    ("#FFFFFF", "--", "虚线框 ＝ 零机制读数"),
    (C_DECISION, "-", "六边形 ＝ 程序判定"),
]

NODES = [
    dict(id="start", kind="circle", text="开始"),
    dict(
        id="s0", kind="box", no="①", name="仓库静态预处理", chip="程序 · 0 调用",
        style="plain",
        lines=[
            ("AST 符号表 · 五类关系边 · 四路倒排 · 两档结构清单 · 标记测试文件", "spec"),
            ("读数 导入解析 62%–89% · 调用边 8%–20% · 测试文件内金标 1/6,630", "read"),
        ],
    ),
    dict(
        id="s1", kind="box", no="②", name="文件定位", chip="模型 · 1 调用",
        style="plain",
        lines=[
            ("规则侧四路等权 RRF（k = 60）→ 模型单列表重排 → 五路 RRF", "spec"),
            ("模型只返回候选池内路径，不要求 consumer / reason", "spec"),
            ("读数 冻结前 10 覆盖 257/299 个目标文件 · 322/372 个目标函数所在文件", "read"),
        ],
    ),
    dict(
        id="s2", kind="box", no="③", name="导入扩展", chip="程序 · 0 调用",
        style="plain",
        lines=[
            ("前 10 个文件沿有向前向导入取邻居，按冻结 S1 名次取前 5 → 窗口 15", "spec"),
            ("读数 42 道漏题补回 10/42 · 299 题文件覆盖 257 → 267", "read"),
        ],
    ),
    dict(
        id="d1", kind="hex", text="邻居在冻结 S1 第 11–300 位？",
        yes="是", side=dict(text="丢弃，不进窗口", rejoin=None),
    ),
    dict(
        id="s3", kind="box", no="④", name="查阅规划", chip="模型 · 1 调用",
        style="plain",
        lines=[
            ("输入 issue ＋ 15 个文件 ＋ ≤8 个额外索引文件 ＋ 候选骨架", "spec"),
            ("输出 ≤3 条计划：路径 / 符号 / 触发条件 / 行为 / 两端操作 / 关系类型", "spec"),
            ("读数 299 条回复全部可解析 · 897 条计划 · 898,297 token", "read"),
        ],
    ),
    dict(
        id="d2", kind="hex", text="路径 / 符号可绑定到真实范围？",
        yes="是", side=dict(text="该计划不参与检索（897 → 882）", rejoin=None),
    ),
    dict(
        id="s4", kind="box", no="⑤", name="候选表构造 ★", chip="程序 · 0 调用",
        style="center",
        lines=[
            ("宽索引按计划检索，命中片段须同时含「条件」与「结果」词项", "spec"),
            ("填满 25–26 席，逐席附证据：定义行 ＋ ≤2 条行为原句 ＋ ≤1 张关系卡", "spec"),
            ("无新增核验线索 → 整表不动；每题至多换 1 席", "spec"),
            ("读数 覆盖 236/321 · 换位 45 题 · 挤掉 0 个金标", "read"),
        ],
    ),
    dict(
        id="d3", kind="hex", text="换入后不降级且至少一项更强？",
        yes="是 · 换入 1 席（45 题 · 挤掉 0 金标）",
        side=dict(text="整表不动 · 保留 208 原表（254 题）", rejoin="s5"),
    ),
    dict(
        id="s5", kind="box", no="⑥", name="读预算分配", chip="程序 · 0 调用",
        style="dashed",
        lines=[
            ("25–26 席全部装入源码，顺序 ＝ 候选表顺序", "spec"),
            ("每席 ＝ 定义行 ＋ ≤2 条行为原句 ＋ ≤1 张关系卡 ＋ 补位文本", "spec"),
            ("零机制读数：席位选择、顺序、每席行数三项均无读数 · 约 4,659 token/题", "warn"),
        ],
    ),
    dict(
        id="s6", kind="box", no="⑦", name="终判", chip="模型 · 1 调用",
        style="plain",
        lines=[
            ("168 冻结接口：字符串 ID LOC_A–LOC_T，恰好 10 个互异 ID", "spec"),
            ("读数 functions 为 visible_functions 子集 300/300", "read"),
        ],
    ),
    dict(
        id="d4", kind="hex", text="10 个 ID 合法且互异？",
        yes="是 · 299/299 题交满",
        side=dict(text="越界 / 重复 / 短回复 → 空槽按候选序补齐", rejoin="end"),
    ),
    dict(id="end", kind="circle", text="结束", gap_before=10.0),
]

LEDGER_LINES = [
    ("总账 299 道有效题 · 159 核验金标 321 个 · 每题 3 次模型调用 · Qwen/Qwen3-8B · issue 代码执行 0 次 · 训练 0", "spec"),
    ("S3 token 2,308,944（规划 898,297 ＋ 终判 1,410,647）· 终判输入上限 28,672", "spec"),
    ("逐轮 Recall@10（分母 321）规则 169 → 199 201 → 200 204 → 205 205 → 208 206 → 214 D 208", "spec"),
    ("缺口 S1 token 未记录 · 199–214 全部在同 299 题上开发，无留出验证", "warn"),
]


def box_height(n_lines: int) -> float:
    return TITLE_ROW + LINE_PITCH * n_lines + BOX_PAD_Y


def main() -> None:
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, W)
    ax.set_ylim(0.0, H)
    ax.set_axis_off()

    checks: list[tuple[object, float, str]] = []

    def put(x, y, s, fontsize, color=BLACK, weight="normal",
            va="top", ha="left", max_w=None):
        obj = ax.text(x, y, s, fontsize=fontsize, color=color,
                      fontweight=weight, va=va, ha=ha)
        if max_w is not None:
            checks.append((obj, max_w, s))
        return obj

    def polyline(points) -> None:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        ax.plot(xs, ys, color=BLACK, linewidth=0.8,
                solid_capstyle="butt", solid_joinstyle="miter", zorder=1)

    def arrow_head(p_from, p_to) -> None:
        ax.annotate("", xy=p_to, xytext=p_from,
                    arrowprops=dict(arrowstyle="-|>", color=BLACK, linewidth=0.8,
                                    shrinkA=0, shrinkB=0, mutation_scale=8),
                    zorder=1)

    def ortho(points) -> None:
        polyline(points)
        arrow_head(points[-2], points[-1])

    # ── 标题 ────────────────────────────────────────────────────────────────
    cur = H - TOP_MARGIN
    put(X_LEFT, cur, "当前最强流程：四路检索 ＋ 模型规划 ＋ 证据闸门候选表",
        9, BLACK, "bold", va="top", max_w=X_RIGHT - X_LEFT)
    cur -= 5.4
    put(X_LEFT, cur, "299 道有效题 · 159 核验金标 321 个 · 每题 3 次模型调用 · 训练 0",
        7, BLACK, va="top", max_w=X_RIGHT - X_LEFT)
    cur -= 4.6

    # ── 图例：先量真实标签宽度，再按实测宽度排布 ────────────────────────────
    ly = cur - 1.6
    labels = [put(X_LEFT, ly, label, 6.5, BLACK, va="center") for _, _, label in LEGEND_ITEMS]
    fig.canvas.draw()
    px_per_mm = fig.get_size_inches()[0] * fig.dpi / W
    label_w = [obj.get_window_extent(fig.canvas.get_renderer()).width / px_per_mm
               for obj in labels]
    lx = X_LEFT
    for (fill, ls, _), obj, w in zip(LEGEND_ITEMS, labels, label_w):
        ax.add_patch(Rectangle((lx, ly - 1.5), 3.0, 3.0, facecolor=fill,
                               edgecolor=BLACK, linewidth=0.8, linestyle=ls, zorder=3))
        obj.set_position((lx + 4.4, ly))
        lx += 4.4 + w + 8.0
    legend_right = lx - 8.0
    if legend_right > X_RIGHT:
        raise SystemExit(f"图例超出右边界：{legend_right:.1f} mm > {X_RIGHT} mm")
    cur = ly - 3.2

    # ── 节点 ────────────────────────────────────────────────────────────────
    pos: dict[str, tuple[float, float]] = {}
    order: list[str] = []

    for node in NODES:
        kind = node["kind"]
        if kind == "circle":
            top = cur
            bottom = top - CIRCLE_D
            mid = (top + bottom) / 2.0
            ax.add_patch(Ellipse((SPINE_CX, mid), CIRCLE_D, CIRCLE_D,
                                 facecolor=C_TERMINAL, edgecolor=BLACK,
                                 linewidth=0.8, zorder=2))
            put(SPINE_CX, mid, node["text"], 7, BLACK, va="center", ha="center")
        elif kind == "box":
            n = len(node["lines"])
            top = cur
            bottom = top - box_height(n)
            style = node["style"]
            face = C_CENTER if style == "center" else "#FFFFFF"
            lw = 1.4 if style == "center" else 0.8
            ls = "--" if style == "dashed" else "-"
            ax.add_patch(Rectangle((BOX_X0, bottom), BOX_W, top - bottom,
                                   facecolor=face, edgecolor=BLACK,
                                   linewidth=lw, linestyle=ls, zorder=2))
            put(BOX_X0 + BOX_PAD, top - 1.0, f"{node['no']} {node['name']}",
                7.5, BLACK, "bold", max_w=BOX_W - 2.0 * BOX_PAD - 24.0)
            put(BOX_X1 - BOX_PAD, top - 1.2, node["chip"], 6.5, BLACK,
                va="top", ha="right")
            y = top - 1.0 - TITLE_ROW - 0.4
            for text, role in node["lines"]:
                color = C_WARN if role == "warn" else BLACK
                weight = "bold" if role == "warn" else "normal"
                put(BOX_X0 + BOX_PAD, y, text, 7, color, weight, max_w=TEXT_MAX_W)
                y -= LINE_PITCH
        else:  # hex
            top = cur
            bottom = top - HEX_H
            mid = (top + bottom) / 2.0
            inset = HEX_H * 0.45
            ax.add_patch(Polygon([
                (HEX_X0 + inset, top), (HEX_X1 - inset, top), (HEX_X1, mid),
                (HEX_X1 - inset, bottom), (HEX_X0 + inset, bottom), (HEX_X0, mid),
            ], closed=True, facecolor=C_DECISION, edgecolor=BLACK,
                linewidth=0.8, zorder=2))
            put(SPINE_CX, mid, node["text"], 7, BLACK, va="center", ha="center",
                max_w=HEX_TEXT_MAX_W)
            side = node["side"]
            s_lines = side["text"].split("\n")
            s_h = 4.0 + LINE_PITCH * len(s_lines)
            s_top = mid + s_h / 2.0
            s_bottom = mid - s_h / 2.0
            ax.add_patch(Rectangle((SIDE_X0, s_bottom), SIDE_X1 - SIDE_X0, s_h,
                                   facecolor="#FFFFFF", edgecolor=BLACK,
                                   linewidth=0.8, zorder=2))
            sy = s_top - 2.0
            for line in s_lines:
                put(SIDE_CX, sy, line, 6.5, BLACK, va="top", ha="center",
                    max_w=SIDE_TEXT_MAX_W)
                sy -= LINE_PITCH
            pos[node["id"] + "_side"] = (s_top, s_bottom)
        pos[node["id"]] = (top, bottom)
        order.append(node["id"])
        cur = bottom - node.get("gap_before", GAP)

    # ── 脊柱箭头与判定分支 ──────────────────────────────────────────────────
    for prev, nxt in zip(order, order[1:]):
        y_from = pos[prev][1]
        y_to = pos[nxt][0]
        arrow_head((SPINE_CX, y_from), (SPINE_CX, y_to))
        polyline([(SPINE_CX, y_from), (SPINE_CX, y_to)])

    put(SPINE_CX + 2.0, (pos["start"][1] + pos["s0"][0]) / 2.0,
        "issue 文本 ＋ 修复前仓库快照", 6.5, BLACK, va="center",
        max_w=SIDE_X0 - SPINE_CX - 4.0)
    end_mid = (pos["end"][0] + pos["end"][1]) / 2.0
    put(SPINE_CX - CIRCLE_D / 2.0 - 3.0, end_mid,
        "输出 10 个互异函数\nRecall@10 ＝ 208/321（64.80%）", 6.5, BLACK,
        va="center", ha="right", max_w=SPINE_CX - CIRCLE_D / 2.0 - 3.0 - X_LEFT)

    for node in NODES:
        if node["kind"] != "hex":
            continue
        top, bottom = pos[node["id"]]
        mid = (top + bottom) / 2.0
        s_top, s_bottom = pos[node["id"] + "_side"]
        arrow_head((HEX_X1, mid), (SIDE_X0, mid))
        polyline([(HEX_X1, mid), (SIDE_X0, mid)])
        put((HEX_X1 + SIDE_X0) / 2.0, mid + 1.1, "否", 6.5, BLACK,
            va="bottom", ha="center")
        yes = node["yes"]
        nxt = order[order.index(node["id"]) + 1]
        if yes:
            y_yes = (bottom - 2.8 if nxt == "end"
                     else (bottom + pos[nxt][0]) / 2.0)
            put(SPINE_CX + 2.0, y_yes, yes, 6.5, BLACK, va="center",
                max_w=SIDE_X0 - SPINE_CX - 4.0)
        rejoin = node["side"]["rejoin"]
        if rejoin is None:
            continue
        r_top, r_bottom = pos[rejoin]
        if rejoin == "end":
            r_mid = (r_top + r_bottom) / 2.0
            ortho([(SIDE_CX, s_bottom), (SIDE_CX, r_mid),
                   (SPINE_CX + CIRCLE_D / 2.0, r_mid)])
        else:
            r_mid = (r_top + r_bottom) / 2.0
            ortho([(SIDE_CX, s_bottom), (SIDE_CX, r_mid), (BOX_X1, r_mid)])

    # ── 总账便签 ────────────────────────────────────────────────────────────
    n = len(LEDGER_LINES)
    l_top = cur
    l_bottom = l_top - box_height(n)
    fold = 4.0
    ax.add_patch(Polygon([
        (X_LEFT, l_bottom), (X_RIGHT, l_bottom), (X_RIGHT, l_top - fold),
        (X_RIGHT - fold, l_top), (X_LEFT, l_top),
    ], closed=True, facecolor=C_NOTE, edgecolor=BLACK, linewidth=0.8, zorder=2))
    ax.add_patch(Polygon([
        (X_RIGHT - fold, l_top), (X_RIGHT - fold, l_top - fold), (X_RIGHT, l_top - fold),
    ], closed=True, facecolor="#FFFFFF", edgecolor=BLACK, linewidth=0.8, zorder=3))
    put(X_LEFT + BOX_PAD, l_top - 1.0, "总账与缺口", 7.5, BLACK, "bold")
    y = l_top - 1.0 - TITLE_ROW - 0.4
    for text, role in LEDGER_LINES:
        color = C_WARN if role == "warn" else BLACK
        weight = "bold" if role == "warn" else "normal"
        put(X_LEFT + BOX_PAD, y, text, 7, color, weight,
            max_w=X_RIGHT - X_LEFT - 2.0 * BOX_PAD)
        y -= LINE_PITCH

    if l_bottom < BOTTOM_MARGIN:
        raise SystemExit(f"版面超出下边界：{l_bottom:.1f} mm < {BOTTOM_MARGIN} mm")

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
    print(f"版面余量 {l_bottom - BOTTOM_MARGIN:.1f} mm")


if __name__ == "__main__":
    main()
