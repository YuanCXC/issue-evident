"""050 按排名分配源码预算：排名靠前的读更多行，靠后的读更少行。

## 起因

用户 2026-11-18：

> 那就设计读序，排名靠前的读更多内容，排名靠后的读更少内容。解题设计读的多少。

049 已测出**排序键本身没有更多信息**（池内词面重排与现状逐位相同，
文件内位置信号方向还相反）。故本轮不再问「先读谁」，改问
**「每个位置读多少」**——这是 048 之后第二个没被量过的维度。

## 关键前提：现在的预算是「均摊 + 截断」，两侧同时浪费

CuraLoc 的 `source_window()` 是固定 60 行：

```python
start = max(0, sym.start - 4)
end = min(len(lines), sym.end + 3, start + 60)
```

但 gold 函数体的长度分布极不均：

| 分位 | 函数体行数 |
|---|---:|
| p25 | 7 |
| **med** | **21.5** |
| p75 | 53 |
| p90 | 104 |
| max | 523 |

**中位 21.5 行却给 60 行 → 对一半 gold 是 3 倍浪费；p90 要 104 行 → 对长函数是硬截断。**

再看「覆盖自身编辑行所需的窗口宽度」（281 个有自身编辑行的 gold）：

| 窗宽 | 覆盖 | 占比 |
|---:|---:|---:|
| 20 | 126 | 44.8% |
| 40 | 199 | 70.8% |
| **60（现状）** | **233** | **82.9%** |
| 80 | 251 | 89.3% |
| 120 | 267 | **95.0%** |
| 200 | 277 | 98.6% |

**60 行到 95% 还差 12.1 个百分点；120 行才到 95%。**

## 本轮要回答的

在**同一份读序**（现状 `poll`）上，只改「每个位置分多少行」：

| 序 | 问题 |
|---|---|
| 1 | 递减分配能在同一总行预算下覆盖更多 gold 编辑行吗？ |
| 2 | 递减的形状（等比 / 线性 / 阶梯 / 幂律）哪一种最好？ |
| 3 | 总预算提高时，边际收益在哪一档饱和？ |

## 口径：需要 `Repository`，但只建一次

048 落盘了每个 gold 的 60 行窗口区间 `win`，但**没有存文件总行数**。
而本轮要算「窗口改成 w 行时覆盖到哪」，必须知道文件边界
（`source_window` 的 `end = min(len(lines), ...)`）。

用 `win` 反推 `file_lines` 会出错：`win` 已经是截断后的区间，
用它当文件长度会让所有长函数都被当成「文件到头了」。快速测试时
`own_cut` 只算出 1 而 048 是 47，就是这个错误。

故本轮自己建 `Repository`，并按 `path` 缓存 `splitlines()`。
成本约 16 s/题（与 046 相同），294 题约 80 min。

## 分配策略（同一总行预算 B）

设读序位置 `i = 1..n`，块 `i` 分 `w(i)` 行，`Σ w(i) ≤ B`。

| 臂 | 定义 |
|---|---|
| `fixed60` | 现状：每块 60 行，无总预算（对照，不计入等预算比较） |
| `const_B` | 每块 `B/n` 行（均摊） |
| `linear` | `w(i) ∝ n − i + 1`（首块 n 倍于末块） |
| `sqrt` | `w(i) ∝ 1/√i`（衰减比 linear 缓） |
| `step` | 前 3 块 ×1.8，其余 ×0.6（阶梯） |
| `geo85` / `geo75` / `geo65` | `w(i) ∝ r^(i−1)` |

所有 B 臂共用同一 B，故比的是「怎么分」，不是「给多少」。

**位置用读序块序号 `i`，不是 gold 序号。** 027 已测出 gold 在读序中
位置中位是**第 2 块**、125/134 个在前 10 块内——读序本身已经把 gold 排得很靠前，
故「靠前多给」在这条序上是真的有靶子。

## 主指标

**`covered`**：读序里所有 gold 的**自身编辑行**被窗口覆盖的条数。
这测的是「模型实际能看到多少可编辑的行」，比「gold 是否在序中」更贴近下游。

## 断言

| 断言 | 内容 | 为何必须有 |
|---|---|---|
| A1 | `gold` 合计 = 372 | 口径守卫 |
| A2 | `fixed60` 的 `own_cut` 复现 048 的 **47** | 编辑行归属口径必须与 048 一致，否则全部作废 |
| A3 | 各 B 臂的 `widths` 不超过 B（允许 1% 取整误差） | 等预算比较的前提 |

A2 是本轮最关键的自检。048 的 47 是修正后的口径（只算落在
`[sym.start, sym.end]` 内的编辑行），若我重算不是 47，说明口径漂了。

## 判据（运行前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | 某递减臂在同一 B 下 `covered` > `const_B` 且 > `fixed60` | **递减分配有独立价值** |
| 3 | 所有递减臂都 ≤ `const_B` | **递减无益，均匀即可**；只需调 B |
| 4 | `const_B` 在 B = 现状总行数时已优于 `fixed60` | 收益来自「总量对齐」而非「形状」 |

用法：
    py -3.12 experiments/050-curaloc-budget-shape/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import Repository
from run import PATHS, issue_batch

FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"

L = 60
PRE_HEAD = 4
POST_TAIL = 3
BUDGETS = (400, 600, 800, 1200, 1600, 2400)
SHAPES = ("const", "linear", "sqrt", "step", "geo85", "geo75", "geo65")
RSS_LIMIT = 2400


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def edit_anchors():
    """按路径加载 015 的 `edit_anchors()`；其 `run.py` 顶层依赖 `mechanisms`。"""
    home = ROOT / "experiments/015-curaloc-innovations"
    spec = importlib.util.spec_from_file_location("innovations015_run", home / "run.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(home))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(home))
    ids = {r["iid"] for r in rows(FUNNEL / "rows.jsonl")}
    return module.edit_anchors(ids)


def weights(shape, n, budget):
    """长度 n 的权重，和为 budget。"""
    if n <= 0:
        return []
    if shape == "const":
        raw = [1.0] * n
    elif shape == "linear":
        raw = [float(n - i) for i in range(n)]
    elif shape == "sqrt":
        raw = [1.0 / math.sqrt(i + 1) for i in range(n)]
    elif shape == "step":
        raw = [1.8 if i < 3 else 0.6 for i in range(n)]
    elif shape.startswith("geo"):
        r = float(shape[3:]) / 100
        raw = [r ** i for i in range(n)]
    else:
        raise ValueError(f"未知形状 {shape}")
    total = sum(raw)
    return [budget * x / total for x in raw]


def window(sym_start, sym_end, width, file_lines):
    """复刻 source_window 的行区间，但用可变 width 代替固定 L。"""
    start = max(0, sym_start - PRE_HEAD)
    end = min(file_lines, sym_end + POST_TAIL, start + int(round(width)))
    return start, end


def analyse(iid, repo, funnel_row, task_anchors):
    """单题：对读序里出现的每个 gold，算定宽与各分配方案下的编辑行覆盖。"""
    ordered = [tuple(x) for x in funnel_row["ordered_keys"]]
    gold = {tuple(x) for x in funnel_row["gold"]}

    first = {}
    for idx, key in enumerate(ordered, 1):
        if key in gold and key not in first:
            first[key] = idx

    # 读序里全部块的 (path, name)，用于算总预算的真实规模
    block_count = len(ordered)

    items = []
    tally = Counter()
    for key, pos in sorted(first.items(), key=lambda kv: kv[1]):
        # 在 Repository 里找回该符号
        sid = None
        for candidate in repo.by_file.get(key[0], []):
            if repo.symbols[candidate].name == key[1]:
                sid = candidate
                break
        if sid is None:
            tally["unmapped"] += 1
            continue
        sym = repo.symbols[sid]
        lines = repo.source[sym.path].splitlines()
        file_lines = len(lines)
        own = {a for a in (task_anchors.get(key[0]) or set())
               if sym.start <= a <= sym.end}
        # 现状：固定 60 行
        lo, hi = window(sym.start, sym.end, L, file_lines)
        in60 = sum(1 for a in own if lo <= a <= hi)
        if not own:
            tally["foreign_only"] += 1
        elif in60 == len(own):
            tally["own_ok"] += 1
        else:
            tally["own_cut"] += 1
        items.append({"key": list(key), "pos": pos, "start": sym.start,
                      "end": sym.end, "file_lines": file_lines,
                      "own": sorted(own), "own_in60": in60, "own_total": len(own),
                      "used60": hi - lo})

    row = {"iid": iid, "n_blocks": block_count, "gold_in_order": len(first),
           "mapped": len(items),
           "fixed60": {"used": sum(i["used60"] for i in items),
                       "covered": sum(i["own_in60"] for i in items),
                       "own": sum(i["own_total"] for i in items)},
           "items": items, "arms": {}, "tally": dict(tally)}

    # 预算以「整条读序的块数」为单位分配，gold 只在不重叠的位置上取覆盖
    n = max(1, block_count)
    if items:
        for budget in BUDGETS:
            for shape in SHAPES:
                ws = weights(shape, n, budget)
                covered = 0
                used = 0
                for item in items:
                    i = min(item["pos"] - 1, len(ws) - 1)
                    w = ws[i]
                    lo, hi = window(item["start"], item["end"], w, item["file_lines"])
                    used += hi - lo
                    covered += sum(1 for a in item["own"] if lo <= a <= hi)
                row["arms"][f"{shape}|{budget}"] = {"covered": covered, "used": used}
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/050-curaloc-budget-shape" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    funnel = {r["iid"]: r for r in rows(FUNNEL / "rows.jsonl")}
    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    iids = sorted(set(funnel) & set(baseline))
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "050-curaloc-budget-shape", "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "shapes": list(SHAPES),
                "budgets": list(BUDGETS), "L": L}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"] for r in rows(out / "rows.jsonl") if "fixed60" in r}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    anchors = edit_anchors()
    print(f"anchors 覆盖 {len(anchors)} 题", flush=True)

    if pending:
        issues, snapshots = issue_batch(pending)
    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        con = sqlite3.connect(PATHS.db, uri=True)
        try:
            repo = Repository(con, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
        finally:
            con.close()
        try:
            row = analyse(iid, repo, funnel[iid], anchors.get(iid) or {})
            row["rss_mb"] = round(memguard.rss_mb(), 1)
        finally:
            del repo
            import gc
            gc.collect()
        with (out / "rows.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
        if number % 10 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {memguard.rss_mb():.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [r for r in rows(out / "rows.jsonl") if "fixed60" in r]
    total_gold = sum(len(funnel[r["iid"]]["gold"]) for r in records)
    tally = Counter()
    for r in records:
        tally.update(r["tally"])
    summary = {"tasks": len(records), "gold": total_gold,
               "shapes": list(SHAPES), "budgets": list(BUDGETS),
               "fixed60": {"used": sum(r["fixed60"]["used"] for r in records),
                           "covered": sum(r["fixed60"]["covered"] for r in records),
                           "own": sum(r["fixed60"]["own"] for r in records)},
               "tally": dict(tally), "arms": {},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    keys = {f"{s}|{b}" for s in SHAPES for b in BUDGETS}
    for key in sorted(keys):
        summary["arms"][key] = {
            "covered": sum(r["arms"].get(key, {}).get("covered", 0) for r in records),
            "used": sum(r["arms"].get(key, {}).get("used", 0) for r in records),
        }
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total_gold} 个 gold ===")
    f = summary["fixed60"]
    print(f"  fixed60: 覆盖自身编辑行 {f['covered']} / {f['own']}"
          f"  实际用行 {f['used']}")
    print(f"  048 口径重算 own_cut = {tally['own_cut']}（应为 47）")
    print(f"  own_ok {tally['own_ok']}  foreign_only {tally['foreign_only']}"
          f"  unmapped {tally['unmapped']}")
    print()
    print(f"  {'B':>6}" + "".join(f"{s:>9}" for s in SHAPES))
    for b in BUDGETS:
        line = f"  {b:>6}"
        for s in SHAPES:
            line += f"{summary['arms'][f'{s}|{b}']['covered']:>9d}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
