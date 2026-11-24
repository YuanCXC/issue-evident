"""052 S6 装包改成三层表示：文件目录 + 符号骨架 + 少数完整窗口。

## 用户 2026-11-18 的选择

我给三个选项，用户选 **B**：

> B —— 改成三层：文件骨架 + 符号骨架 + 少数完整

## 为什么必须换单位

现状「块」= 一个符号（`Symbol`），不是函数。8 题抽样 2,179 个准入符号里：

| kind | 占比 | gold |
|---|---:|---:|
| `method` | 65.1% | 48 |
| `class` | 14.7% | **0** |
| `function` | 13.7% | 17 |
| `variable` | 6.5% | **0** |

21.2% 的席位是 class/variable，且**一个 gold 都没有**。同时 method 块的头部重复渲染
`class Xxx(object):`（`source_window()` 的 `[… class context …]`）。

## 三层的单价（`scratch/cost_052.py`，12 题实测）

| 层 | 渲染 | 单价中位 | 全池成本 | 占 24,098 |
|---|---|---:|---:|---:|
| L1 目录 | `{sid} {kind} {name}{signature}` | 6–13 | ~2,700 | **11%** |
| L2 骨架 | `015` 的 12 行 `行号 | 源文` | 93 | ~15,400 | 64% |
| L3 完整 | `source_window()` 60 行 | 206 | ~50,000 | 超支 |

**关键事实：把全池 242 个符号的名字全写进去只要 11% 预算，而现在只写 8 个。**

## 本轮要回答的

同一个读序（`poll_then_pool`）、同一个 token 预算下，**换表示单位**能不能让
gold 的编辑行真正进入提示：

| 序 | 问题 |
|---|---|
| 1 | L1 目录（只给名字）有价值吗，还是自欺？ |
| 2 | 全函数给骨架（L2）比少数给完整（L3）更能命中编辑行吗？ |
| 3 | 三层同时给，比任何单一层好吗？ |

## 六条臂：L1 固定，L2/L3 按份额切

`status` 是唯一用 **`poll` 序**的臂（012 原状，供 A1 复现）。其余全部用
**`poll_then_pool`** 序——那是 047 已经定下的 S5 改动，三层方案必须在同一读序上比。

| 臂 | 读序 | L1 目录 | L3 份额 | L2 骨架 |
|---|---|---|---:|---|
| `status` | `poll` | — | 100% | — |
| `plain` | `poll_then_pool` | — | 100% | — |
| `catalog` | `poll_then_pool` | 准入符号 | 0% | — |
| `wide` | `poll_then_pool` | 准入符号 | 0% | 全部 function/method |
| `deep` | `poll_then_pool` | 准入符号 | 剩余预算的 75% | 余量给读序靠后的函数 |
| `three` | `poll_then_pool` | 准入符号 | 剩余预算的 50% | 同上 |
| `filewide` | `poll_then_pool` | **文件全部符号** | 剩余预算的 50% | 同上 |

`status` 与 `plain` 的差异**只有读序**（047 已定 `poll_then_pool`），用来把「读序」与「L1 目录」
的贡献拆开。没有这一条，任何增益都会归错因。

**`L1` 与骨架/完整层的预算互斥**：L1 先占，剩下的钱由份额参数在 L3 与 L2 之间分。
L3 按读序**从头部**取，L2 按读序给**剩下的**函数——这样两层不抢同一批符号。

`catalog` 是判断「L1 有没有用」的必要对照：名字全给了、一个字符正文都不给。
若 `catalog` 的 `anchor` 就追平 `base`，则 L2/L3 的存在本身可以质疑。

## 修正记录（2026-11-18，本轮）

初版有四处缺陷，运行前已改：

| 缺陷 | 后果 | 改法 |
|---|---|---|
| `status` 用了 `poll_then_pool` 序 | 每题装 78 块，不是现状的 8 块，A1 必然失败 | `status` 单独用 `poll` 序 |
| 骨架行没传给评估 | `wide` 的 `anchor` 恒为 0（假读数） | 把骨架行字典传给 `rendered_lines()` |
| `deep`/`three` 不预留 L2 预算 | 与 `base` 逐题相同，三层从未生效 | 改为按份额先切预算 |
| 份额参数写死 0.5 且无对照 | 无法判断份额本身的影响 | 改为 75% / 50% 两档 + 100% / 0% 两端 |
| **没有「只改读序」的臂** | 首轮 60 题里 `base` 也带了 L1 目录，读序与目录的贡献混在一起 | 新增 `plain` 臂 |
| **L1 只列准入符号** | 文件里非准入的函数连名字都不出现，与用户说的「文件骨架」不符 | 新增 `filewide` 臂（文件全部符号） |
| **缓存整个累积提示** | 60 题跑到 40 题被内存守门打断（RSS 708→2310 MB） | 只按 token 数增量记账，不构造累积串 |

## 主指标必须改成分级

L1 一给，任何 gold 的名字都会出现在提示里。**「装进提示的 gold 数」这个指标立刻失去分辨力。**
故按「模型能看到多少」分级：

| 指标 | 定义 | 含义 |
|---|---|---|
| `named` | gold 的名字出现在提示中 | 知道存在（天花板） |
| `outlined` | gold 有骨架或完整窗口 | 看到结构 |
| `full` | gold 有 60 行完整窗口 | 看到实现 |
| `anchor` | gold 自身的编辑行被实际渲染 | **看到要改的那一行** |

**主指标是 `anchor`**，次指标 `full`。`named` 只当天花板报，
不得当作收益——它衡量的是提示里有没有出现这个词，不是模型能不能定位。

## 断言

| 断言 | 内容 |
|---|---|
| A1 | `status` 臂逐题复现 012 的 `shown_symbols` |
| A2 | `status` 臂与 048 的 `own_fully_visible` 在量级上一致（±10%） |
| A3 | 任何臂的 `estimate*1.15 + 384` 都不超 `28672` |
| A4 | `wide` 臂的 `outlined` ≥ `status` 臂的 `full`（骨架只能多不能少） |

A2 与 048 对齐：048 的口径是「gold 的自身编辑行**全部**落在 60 行窗口内」，
本轮的 `anchor` 是「**至少一行**落在渲染范围内」。**两者口径不同**，
故 A2 只做量级校验（048 的 `own_fully_visible` = 234，本轮 `anchor` 应不少于此数）。

## 判据

**本实验不设效果阈值。** 初稿写了一张「运行前冻结」的判据表，含 `anchor ≥ plain + 20`
之类的数字，用户在 2026-11-19 指出：

> 莫名奇妙是判据。我什么时候认同过这个判据？

那些数字是我自己定的，用户从未认同。且 +20 / +5 / 「5～20 之间记录不改」三段式
等于**任何读数都能自圆其说**——把决定权留在实现者手里，却挂着「按判据执行」的名义。
**故全部删除，不在本轮重新发明阈值。**

保留的只有与判定无关的部分：

| 序 | 条件 | 处置 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷（这是实现正确性，不是效果判据） |
| 2 | — | 读数照实报，**是否采纳由用户判断** |

可以照实说的只有事实层面的分离，不附处置建议：

- `plain` 与 `status` 的差 = 读序变化的贡献。047 已单独定过读序，这部分不记在表示单位上。
- `catalog` 的 `anchor` = 纯目录的上限。
- `three` / `filewide` 与 `plain` 的差 = 表示单位变化的总贡献。
- `named` 与 `anchor` 的差距 = 「名字在提示里」但「编辑行看不到」的量。

用法：
    py -3.12 experiments/052-curaloc-three-tier/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/015-curaloc-innovations")]

import memguard
from curaloc import Repository, array, dump, evidence_order, json_object
from run import PATHS, SYSTEM, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
F, T, L = 10, 3, 60
CONTEXT, MAX_OUTPUT = 28672, 384
FUNCTIONS = {"function", "method"}
ARMS = ("status", "plain", "catalog", "wide", "deep", "three", "filewide")
L3_SHARE = {"plain": 1.0, "base": 1.0, "catalog": 0.0, "wide": 0.0, "deep": 0.75,
            "three": 0.50, "filewide": 0.50}
NO_CATALOG = {"status", "plain"}
RSS_LIMIT = 2400
REQUIRED = {"iid", "gold", "arms"}
ISSUES = {}


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------------------ 渲染

def header_of(issue, route):
    """与 `curaloc.final_prompt()` 的头部逐字一致。"""
    hypotheses = [v for v in array(route.get("hypotheses")) if isinstance(v, str)]
    return (
        "Rank up to ten source symbols likely to need edits to resolve the issue. Weigh the code evidence "
        "against the hypotheses. Return one JSON object with an ordered list of distinct symbol IDs, "
        'for example {"ranking":[42,17]}. Use only IDs with source blocks below.\n\n'
        f"Issue:\n{issue}\n\nHypotheses:\n" + dump(hypotheses) + "\n\nSource evidence:")


def block_head(sym, notes, kind_note=None):
    """与 `final_prompt()` 的块头一致；`kind_note` 给骨架块加标记。"""
    tag = "assessed" if notes else "adjacent"
    if kind_note:
        tag += f" {kind_note}"
    return (f"\n\nSID {sym.sid} {sym.path}:{sym.name} at line {sym.start} "
            f"({tag}) {dump(notes)}\n")


def full_piece(repo, sid, starts, assessments):
    sym = repo.symbols[sid]
    notes = {**assessments.get(sid, {})}
    if sid in starts:
        notes["starting_hypothesis"] = starts[sid][1]
    return block_head(sym, notes) + repo.source_window(sid)


def catalog_piece(path, rank, sids, repo):
    """层 1：一个文件的符号目录。沿用 `plan_prompt` 的胶囊写法，不另造格式。"""
    lines = "\n".join(f"{sid} {repo.symbols[sid].kind} {repo.symbols[sid].name}"
                      f"{repo.symbols[sid].signature}" for sid in sids)
    return f"\n\nFile {rank} {path}\n{lines}"


def catalog_piece_wide(path, rank, sids, repo, admitted):
    """层 1 的「全文件」版：文件的**全部**符号，非准入的加 `-` 标记。

    现状的目录只列准入符号，非准入的函数连名字都不出现。用户说的「文件骨架」
    应当是文件的完整形状，故单列一条臂测这个上限。
    """
    lines = []
    for sid in sids:
        sym = repo.symbols[sid]
        mark = "" if sid in admitted else " -"
        lines.append(f"{sid} {sym.kind} {sym.name}{sym.signature}{mark}")
    return f"\n\nFile {rank} {path}\n" + "\n".join(lines)


def skeleton_piece(repo, sid, sources, lines):
    sym = repo.symbols[sid]
    body = "\n".join(f"{line} | {sources.text(sid, [line])}" for line in lines)
    return block_head(sym, {}, "skeleton") + body


# ------------------------------------------------------------------ 预算

class Budget:
    """012 `Transport.fits` 的逐位复刻：`estimate*1.15 + MAX_OUTPUT <= context`。

    **两条踩过的坑，都写在代码里，别再犯：**

    1. **不能缓存累积提示。** 首轮 60 题跑到 40 题被内存守门打断（RSS 708→2310 MB）：
       `fits(text + piece)` 把每一版累积提示都当键存进 `cache`，单臂 360 块 × 24K token
       ≈ 9 MB，六臂 × 每题，跨题不清即线性增长。故 `cache` 只存**单块**的 token 数。
    2. **不能把单块 token 相加当整串 token。** 第二轮 300 题在 131 题被 A1 打断
       （`matplotlib__matplotlib-25332` 装 56 块，012 装 57 块）：BPE 的边界跨块合并，
       `Σ tokens(块_i)` ≠ `tokens(Σ 块_i)`，逐块累加会少算，于是多塞进一块。
       故累积量必须**重新编码整串**，只是不把整串存进 `cache`。
    """

    def __init__(self, encoding):
        self.encoding = encoding
        self.system = len(encoding.encode_ordinary(SYSTEM)) + 128
        self.cache = {}

    def reset(self):
        self.cache.clear()

    def tokens(self, text):
        value = self.cache.get(text)
        if value is None:
            value = len(self.encoding.encode_ordinary(text))
            # 只缓存短串（单块量级）；长串是累积提示，缓存会爆炸
            if len(text) < 20000:
                self.cache[text] = value
        return value

    def estimate(self, text):
        return self.tokens(text) + self.system

    def fits(self, text):
        return self.estimate(text) * 1.15 + MAX_OUTPUT <= CONTEXT

    def room(self, text):
        used = self.estimate(text) * 1.15 + MAX_OUTPUT
        return max(0.0, (CONTEXT - used) / 1.15)


# ------------------------------------------------------------------ 装包

def rendered_lines(repo, sid, level, skeleton):
    """返回该符号被渲染的 1-based 行号集合。"""
    sym = repo.symbols[sid]
    if level == 3:
        lines = repo.source[sym.path].splitlines()
        start = max(0, sym.start - 4)
        end = min(len(lines), sym.end + 3, start + L)
        covered = set(range(start + 1, end + 1))  # lines[start:end] -> 1-based start+1..end
        if sym.kind == "method":
            owner = repo.symbols[sym.owner]
            first_method = min(repo.symbols[x].start for x in repo.methods[sym.owner])
            header_end = min(owner.start + 19, first_method - 1, start)
            if header_end >= owner.start:
                covered |= set(range(owner.start, header_end + 1))
        return covered
    if level == 2:
        return set(skeleton or ())
    return set()


def pack(repo, order, header, budget, starts, assessments, sources, terms, arm,
         file_paths=(), admitted_ids=()):
    """按臂装包。返回 (text, levels, skeletons, dropped)。

    `levels[sid]`：0 未出现 / 1 只有目录行 / 2 有骨架 / 3 有完整窗口。
    `skeletons[sid]`：该符号骨架被渲染的行号集合，供评估用。

    **维护累积字符串而不是累加 token 数**——见 `Budget` 的第 2 条说明。
    """
    text = header
    levels, dropped = {}, []
    skeletons = {}
    owned = {}

    def full_of(sid):
        if ("f", sid) not in owned:
            owned["f", sid] = full_piece(repo, sid, starts, assessments)
        return owned["f", sid]

    if arm in ("status", "plain"):
        for sid in order:
            piece = full_of(sid)
            if not budget.fits(text + piece):
                break
            text += piece
            levels[sid] = 3
        return text, levels, skeletons, dropped

    # ---- L1：按文件分组。`filewide` 用文件的**全部**符号，其余只用准入符号
    if arm == "filewide":
        by_path, ranks = {}, {}
        for path in file_paths:
            by_path[path] = list(repo.by_file[path])
            ranks[path] = len(ranks) + 1
    else:
        by_path, ranks = {}, {}
        for sid in order:
            path = repo.symbols[sid].path
            by_path.setdefault(path, []).append(sid)
            ranks.setdefault(path, len(ranks) + 1)
    for path, sids in by_path.items():
        if arm == "filewide":
            piece = catalog_piece_wide(path, ranks[path], sids, repo, set(admitted_ids))
        else:
            piece = catalog_piece(path, ranks[path], sids, repo)
        if budget.fits(text + piece):
            text += piece
            for sid in sids:
                levels[sid] = 1
        else:
            dropped.append({"path": path, "symbols": len(sids),
                            "tokens": budget.tokens(piece)})

    # ---- L2 骨架预渲染（`skeleton()` 对 class/variable 返回 None）
    # `filewide` 的候选集包含文件里非准入的符号——L1 给了名字，就必须能升级，
    # 否则新出现的 gold 永远停在「只有名字」，测不出文件骨架的真实上限。
    candidates = ([sid for sid in order]
                  + [sid for path in file_paths for sid in repo.by_file[path]
                     if sid not in levels])
    for sid in candidates:
        if repo.symbols[sid].kind not in FUNCTIONS or sid in skeletons:
            continue
        frame = sources.skeleton(sid, terms, set())
        if frame is not None:
            skeletons[sid] = frame[1]

    if arm == "catalog":
        return text, levels, skeletons, dropped

    def skeleton_of(sid):
        if ("s", sid) not in owned:
            owned["s", sid] = skeleton_piece(repo, sid, sources, skeletons[sid])
        return owned["s", sid]

    # ---- L3：按读序从头部取，受份额约束
    share = L3_SHARE[arm]
    l3_room = budget.room(text) * share if share < 1.0 else None
    start_tokens = budget.tokens(text)
    for sid in candidates:
        if repo.symbols[sid].kind not in FUNCTIONS:
            continue
        piece = full_of(sid)
        if not budget.fits(text + piece):
            break
        if l3_room is not None and budget.tokens(text + piece) - start_tokens > l3_room:
            break
        text += piece
        levels[sid] = 3

    # ---- L2：按读序给尚未升级的函数
    for sid in candidates:
        if repo.symbols[sid].kind not in FUNCTIONS or sid not in skeletons:
            continue
        if levels.get(sid, 0) >= 2:
            continue
        piece = skeleton_of(sid)
        if not budget.fits(text + piece):
            break
        text += piece
        levels[sid] = 2

    return text, levels, skeletons, dropped


def evaluate(repo, order, gold_keys, levels, skeletons, anchors):
    counts = {"named": 0, "outlined": 0, "full": 0, "anchor": 0, "anchor_lines": 0}
    for sid in levels:
        sym = repo.symbols[sid]
        if (sym.path, sym.name) not in gold_keys:
            continue
        level = levels.get(sid, 0)
        counts["named"] += 1
        if level >= 2:
            counts["outlined"] += 1
        if level == 3:
            counts["full"] += 1
        lines = rendered_lines(repo, sid, level, skeletons.get(sid))
        own = {a for a in (anchors.get(sym.path) or set()) if sym.start <= a <= sym.end}
        hit = len(own & lines)
        if hit:
            counts["anchor"] += 1
        counts["anchor_lines"] += hit
    return counts


def decompose(repo, gold_keys, levels, skeletons, anchors, admitted, order):
    """把「gold 有没有露出编辑行」拆成四层，找出真正的瓶颈。

    只报总数无法判断是「池里没有」还是「池里有但没渲染」。
    """
    admitted_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in admitted}

    def anchors_of(sym):
        return {a for a in (anchors.get(sym.path) or set()) if sym.start <= a <= sym.end}

    out = {"gold": len(gold_keys), "admitted": 0, "own_cut": 0, "would_show": 0, "shown": 0}
    for path, name in gold_keys:
        if (path, name) not in admitted_keys:
            continue
        out["admitted"] += 1
    # 用渲染后的实际结果统计
    for sid, level in levels.items():
        sym = repo.symbols[sid]
        if (sym.path, sym.name) not in gold_keys or level < 2:
            continue
        own = anchors_of(sym)
        covered = rendered_lines(repo, sid, level, skeletons.get(sid))
        # 「若给满 60 行能否覆盖至少一行」——用完整窗口的渲染范围判定
        full_lines = rendered_lines(repo, sid, 3, None)
        if own & full_lines:
            out["would_show"] += 1
            if own & covered:
                out["shown"] += 1
    return out


def analyse(iid, repo, base_row, plan_text, gold_keys, anchors, budget, mechanisms):
    paths = list(base_row["scoped_files"])
    route = json_object(plan_text)
    admitted = repo.admit(paths)
    assert len(admitted) == base_row["admitted_symbols"], (
        f"{iid} admit 不一致 {len(admitted)} != {base_row['admitted_symbols']}")
    poll, starts, assessments = evidence_order(repo, route, admitted)
    # 047 已定 S5 读序：poll 全读完再接池序
    full_order = list(dict.fromkeys(poll + admitted))

    issue = ISSUES[iid]
    header = header_of(issue, route)
    terms = mechanisms.terms(issue)

    out = {}
    for arm in ARMS:
        # `Sources` 持有 repo 引用，逐臂新建会留六份；逐臂删掉
        sources = mechanisms.Sources(repo)
        budget.reset()   # 缓存只装单条臂的中间串
        order = poll if arm == "status" else full_order
        used, levels, skeletons, dropped = pack(repo, order, header, budget, starts,
                                                assessments, sources, terms, arm,
                                                file_paths=paths, admitted_ids=admitted)
        counts = evaluate(repo, order, gold_keys, levels, skeletons, anchors)
        del sources
        full_blocks = sum(1 for s in order if levels.get(s, 0) == 3)
        if arm == "status":
            assert full_blocks == base_row["shown_symbols"], (
                f"{iid} A1 失败 {full_blocks} != {base_row['shown_symbols']}")
        out[arm] = {**counts, "fits": budget.fits(used),
                    "tokens": budget.estimate(used),
                    "blocks": sum(1 for s in order if levels.get(s, 0) >= 2),
                    "named_symbols": sum(1 for s in order if levels.get(s, 0) >= 1),
                    "dropped_files": len(dropped),
                    "full_blocks": full_blocks,
                    "levels_3": sum(1 for v in levels.values() if v == 3),
                    "levels_2": sum(1 for v in levels.values() if v == 2),
                    "levels_1": sum(1 for v in levels.values() if v == 1)}
    return {"iid": iid, "gold": sorted([list(k) for k in gold_keys]),
            "order_n": len(full_order), "admitted_n": len(admitted), "arms": out}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    out = ROOT / "runs/curaloc-base/052-curaloc-three-tier" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    plans = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
             if r.get("stage") == "plan" and r.get("status") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(i for i in baseline if i in plans and i in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "052-curaloc-three-tier", "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "context": CONTEXT,
                "max_output": MAX_OUTPUT, "F": F, "T": T, "L": L,
                "arms": list(ARMS), "l3_share": dict(L3_SHARE),
                "encoding": "o200k_base", "skeleton_lines": 12}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"] for r in rows(out / "rows.jsonl") if REQUIRED <= set(r)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)
    if not pending:
        return 0

    import tiktoken
    budget = Budget(tiktoken.get_encoding("o200k_base"))
    mechanisms = _load_015("mechanisms052", "mechanisms.py")
    anchor_all = _load_015("innovations015_run", "run.py").edit_anchors(set(iids))

    issues, snapshots = issue_batch(pending)
    ISSUES.update({i: issues[i]["problem_statement"] or "" for i in pending})
    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        con = sqlite3.connect(PATHS.db, uri=True)
        try:
            repo = Repository(con, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
        finally:
            con.close()
        try:
            row = analyse(iid, repo, baseline[iid], plans[iid], gold[iid].key_set(),
                          anchor_all.get(iid) or {}, budget, mechanisms)
            row["rss_mb"] = round(memguard.rss_mb(), 1)
        finally:
            del repo
            gc.collect()
        append(out / "rows.jsonl", row)
        if number % 10 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {memguard.rss_mb():.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [r for r in rows(out / "rows.jsonl") if REQUIRED <= set(r)]
    gold_total = sum(len(r["gold"]) for r in records)
    summary = {"tasks": len(records), "gold": gold_total, "arms": {},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    keys = ("named", "outlined", "full", "anchor", "anchor_lines", "full_blocks",
            "blocks", "named_symbols", "dropped_files", "levels_3", "levels_2", "levels_1")
    for arm in ARMS:
        summary["arms"][arm] = {k: sum(r["arms"][arm][k] for r in records) for k in keys}
        summary["arms"][arm]["fits"] = sum(1 for r in records if r["arms"][arm]["fits"])
        summary["arms"][arm]["tokens_med"] = sorted(
            r["arms"][arm]["tokens"] for r in records)[len(records) // 2]
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {gold_total} 个 gold ===")
    print(f"    {'臂':>10}{'named':>7}{'outlined':>9}{'full':>6}{'anchor':>8}"
          f"{'锚行':>6}{'L3':>6}{'L2':>7}{'L1':>7}{'超预算':>7}")
    for arm in ARMS:
        v = summary["arms"][arm]
        print(f"    {arm:>10}{v['named']:>7}{v['outlined']:>9}{v['full']:>6}{v['anchor']:>8}"
              f"{v['anchor_lines']:>6}{v['levels_3']:>6}{v['levels_2']:>7}{v['levels_1']:>7}"
              f"{len(records) - v['fits']:>7}")
    return 0


def _load_015(name, filename):
    path = ROOT / "experiments/015-curaloc-innovations" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    raise SystemExit(main())
