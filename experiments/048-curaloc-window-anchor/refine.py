"""048 修正：把「编辑行在窗口外」按**归属**拆开，零新运行。

## 048 初版的口径缺陷

初版 `probe.py` 的 `anchor_out` 是「该文件的编辑行 − 窗口内的编辑行」，
即**整个文件**在窗口外的编辑行。但一个文件有几十个函数：
一个 gold 符号的窗口外，可能全是**别的函数**的编辑行——
那与「60 行窗口切掉了这个符号的编辑位置」是两回事。

## 正确口径

只有落在**该符号自身函数体** `[sym.start, sym.end]` 内的编辑行才归它。
故按归属三重拆分：

| 类别 | 定义 | 能否靠加长窗口解决 |
|---|---|---|
| `own_fully_visible` | 自身编辑行全部在窗口内 | — |
| `own_cut` | 有自身编辑行在窗口外 | **能**（加长窗口/按锚点对齐） |
| `foreign_only` | 自身函数体内无编辑行，编辑行都在同文件别处 | **不能**（那是读序/L3 问题） |

## 为什么零运行就能算

`015.edit_anchors()` 只读 `issues_jsonl` 的 `patch`，**不建 `Repository`**。
而 048 的 `rows.jsonl` 已落盘每个 gold 符号的 `start` / `end` / `win`。
两者一交叉即可，不必重跑 300 题。

用法：
    py -3.12 experiments/048-curaloc-window-anchor/refine.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def edit_anchors():
    """按路径加载 015 的 `edit_anchors()`。

    需要临时把 015 的目录加入 `sys.path`：它的 `run.py` 顶层
    `from mechanisms import ...`，不这样做会 `ModuleNotFoundError`。
    """
    import importlib.util
    import sys

    home = ROOT / "experiments/015-curaloc-innovations"
    path = home / "run.py"
    spec = importlib.util.spec_from_file_location("innovations015_run", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(home))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(home))
    ids = {r["iid"] for r in rows(FUNNEL / "rows.jsonl")}
    return module.edit_anchors(ids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/048-curaloc-window-anchor" / args.run_id
    records = [r for r in rows(out / "rows.jsonl") if "detail" in r]
    anchors = edit_anchors()

    tally = Counter()
    per_task = Counter()
    for rec in records:
        task_anchors = anchors.get(rec["iid"]) or {}
        for d in rec["detail"]:
            win_lo, win_hi = d["win"]
            body_lo, body_hi = d["start"], d["end"]
            file_anchors = task_anchors.get(d["path"]) or set()
            own = {a for a in file_anchors if body_lo <= a <= body_hi}
            own_visible = {a for a in own if win_lo <= a <= win_hi}
            if not own:
                tally["foreign_only"] += 1
                per_task["foreign_only"] += 1
            elif own_visible == own:
                tally["own_fully_visible"] += 1
                per_task["own_fully_visible"] += 1
            else:
                tally["own_cut"] += 1
                per_task["own_cut"] += 1
                if not own_visible:
                    tally["own_cut_entirely"] += 1

    total = sum(tally[k] for k in ("foreign_only", "own_fully_visible", "own_cut"))
    print(f"tasks {len(records)}  gold 符号 {total}")
    print()
    print("按编辑行归属拆（这是 048 的正确口径）：")
    for k in ("own_fully_visible", "own_cut", "foreign_only"):
        print(f"  {k:20s}{tally[k]:>6d}  ({tally[k] / max(1, total) * 100:>5.1f}%)")
    print(f"  {'其中整段编辑都不在窗口内':20s}{tally['own_cut_entirely']:>6d}"
          f"  ({tally['own_cut_entirely'] / max(1, total) * 100:>5.1f}%)")
    print()
    cutoff = tally["own_cut"]
    print(f"  真正因 60 行窗口被切的：{cutoff}/{total} = {cutoff / max(1, total) * 100:.1f}%")
    print(f"  判据 2（阈值 20 个 → 需改 L=60）：{'需改' if cutoff >= 20 else '保留'}")
    print(f"  初版误算的「窗口外」旧读数：181（含 foreign 部分），差 {181 - cutoff}")

    payload = {"tasks": len(records), "gold_symbols": total,
               "own_fully_visible": tally["own_fully_visible"],
               "own_cut": tally["own_cut"],
               "own_cut_entirely": tally["own_cut_entirely"],
               "foreign_only": tally["foreign_only"],
               "own_cut_rate": round(cutoff / max(1, total), 4)}
    (out / "refine.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n已写 {(out / 'refine.json').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
