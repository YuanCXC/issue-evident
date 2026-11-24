"""036 找不回的那批题，issue 长什么样。

## 为什么重做

035 用 BM25 的分数结构做门控（`gap_5_6` / `score_top1` 等），七个信号里只有一个勉强过线，
且只有两级区分力。**这说明门控该看的不是"分数长什么样"，而是"题目长什么样"。**

本轮不问分数，只问：**规则@50 覆盖 0 个 gold 的那 142 题，issue 有什么共同特征？**

## 特征（全部只读 issue 文本，不读 gold、不读 patch）

| 类 | 特征 |
|---|---|
| 有靶子 | traceback、`File "...", line N`、反引号里的标识符、`foo()` 调用、`path/to.py` |
| 无靶子 | 纯行为描述、期望/实际对照、特性请求、长散文 |
| 结构 | issue 长度、代码块数、小节标题数 |

## 口径

- 分组：`rules50 == 0`（找不回）vs `rules50 == gold`（全找到）vs 中间
- `rules50` 来自 035 落盘，`gold` 同
- 零模型调用，不需要 `Pool`/`Repository`
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

GATE = ROOT / "runs/curaloc-base/035-curaloc-rule-gate/20261118-gate300/rows.jsonl"
SYNC = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300/rows.jsonl"
FUNNEL = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300/rows.jsonl"
from src.config.paths import PATHS  # noqa: E402

TRACEBACK = re.compile(r"Traceback \(most recent call last\)")
FILELINE = re.compile(r'File "([^"]+)", line (\d+)')
BACKTICK = re.compile(r"`([^`\n]{1,120})`")
PY_PATH = re.compile(r"[A-Za-z0-9_./-]+\.py\b")
CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
ERROR = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Warning))\b")
HEADER = re.compile(r"^\s*#{1,6}\s+\S", re.M)
FENCE = re.compile(r"^\s*```", re.M)
EXPECTED = re.compile(r"(?i)\b(expected|actual)\b")


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    gate = {r["iid"]: r for r in rows(GATE)}
    sync = {r["iid"]: r for r in rows(SYNC)}
    funnel = {}
    for r in rows(FUNNEL):
        funnel.setdefault(r["iid"], []).append(r["stage"])

    issues = {}
    wanted = set(gate)
    with PATHS.issues_jsonl.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            if record["instance_id"] in wanted:
                issues[record["instance_id"]] = record.get("problem_statement") or ""

    iids = sorted(i for i in gate if i in issues and i in sync)
    print(f"tasks {len(iids)}")

    features = {}
    for iid in iids:
        text = issues[iid]
        files = FILELINE.findall(text)
        py_paths = set(PY_PATH.findall(text))
        features[iid] = {
            "len": len(text),
            "has_traceback": bool(TRACEBACK.search(text)),
            "n_fileline": len(files),
            "n_fileline_py": sum(1 for p, _ in files if p.endswith(".py")),
            "n_backtick": len(BACKTICK.findall(text)),
            "n_py_path": len(py_paths),
            "n_call": len(CALL.findall(text)),
            "n_error_type": len(set(ERROR.findall(text))),
            "n_header": len(HEADER.findall(text)),
            "n_fence": len(FENCE.findall(text)),
            "has_expected": bool(EXPECTED.search(text)),
        }

    def rules_at(iid, k):
        return gate[iid]["covered"][str(k)]

    gold = {iid: gate[iid]["gold"] for iid in iids}
    groups = {
        "A 找不回 (rules50=0)": [i for i in iids if rules_at(i, 50) == 0],
        "B 部分 (0<rules50<gold)": [i for i in iids if 0 < rules_at(i, 50) < gold[i]],
        "C 全找到 (rules50=gold)": [i for i in iids if gold[i] and rules_at(i, 50) == gold[i]],
    }
    for name, group in groups.items():
        print(f"  {name:24s} {len(group):3d} 题  gold {sum(gold[i] for i in group):3d}")

    print("\n=== 特征均值对比 ===")
    keys = ("len", "n_fileline", "n_fileline_py", "n_backtick", "n_py_path",
            "n_call", "n_error_type", "n_header", "n_fence")
    head = "  {:<18s}".format("特征") + "".join(f"{n.split()[0]:>10s}" for n in groups)
    print(head + "{:>10s}".format("A−C"))
    rows_out = {}
    for key in keys:
        cells = [statistics.mean(features[i][key] for i in g) if g else 0
                 for g in groups.values()]
        rows_out[key] = cells
        print(f"  {key:<18s}" + "".join(f"{c:>10.2f}" for c in cells)
              + f"{cells[0] - cells[2]:>+10.2f}")

    print("\n=== 比例型特征 ===")
    print("  {:<18s}{:>10s}{:>10s}{:>10s}".format("特征", "A", "B", "C"))
    for key in ("has_traceback", "has_expected"):
        cells = [sum(1 for i in g if features[i][key]) / len(g) if g else 0
                 for g in groups.values()]
        print(f"  {key:<18s}" + "".join(f"{c:>10.1%}" for c in cells))

    print("\n=== A 组（找不回）的 030 分层构成 ===")
    a = groups["A 找不回 (rules50=0)"]
    stage = Counter()
    for iid in a:
        stages = funnel.get(iid, [])
        stage["有L1" if "L1_not_admitted" in stages else ""] += 0
        if "L1_not_admitted" in stages:
            stage["L1_not_admitted"] += 1
        if "L2_not_ordered" in stages:
            stage["L2_not_ordered"] += 1
        if "L4_reaches_prompt" in stages:
            stage["L4_reaches_prompt"] += 1
    print(f"  {dict(stage)}")

    print("\n=== A 组按仓库 ===")
    repo = Counter(i.split("__")[0] for i in a)
    repo_all = Counter(i.split("__")[0] for i in iids)
    for name, count in repo.most_common():
        print(f"  {name:16s} {count:3d}/{repo_all[name]:3d} = {count/repo_all[name]:.0%}")

    print("\n=== 交叉：有 traceback 的题目，规则找得回吗 ===")
    for label, pred in (("有 traceback", lambda i: features[i]["has_traceback"]),
                        ("无 traceback", lambda i: not features[i]["has_traceback"]),
                        ("含 .py 路径", lambda i: features[i]["n_py_path"] > 0),
                        ("无 .py 路径", lambda i: features[i]["n_py_path"] == 0),
                        ("有 `foo()` 调用", lambda i: features[i]["n_call"] > 0),
                        ("无任何调用形态", lambda i: features[i]["n_call"] == 0)):
        sel = [i for i in iids if pred(i)]
        if not sel:
            continue
        cov = sum(rules_at(i, 50) for i in sel)
        tot = sum(gold[i] for i in sel)
        zero = sum(1 for i in sel if rules_at(i, 50) == 0)
        print(f"  {label:18s} {len(sel):3d} 题  gold {tot:3d}  覆盖 {cov:3d} = "
              f"{cov/max(1,tot):.3f}   完全找不回 {zero:3d} 题 ({zero/len(sel):.0%})")

    out = ROOT / "runs/curaloc-base/036-curaloc-issue-types" / "20261118-types300"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(
        {"tasks": len(iids),
         "groups": {name: len(g) for name, g in groups.items()},
         "features": rows_out,
         "per_task": {iid: {**features[iid], "gold": gold[iid],
                            "rules10": rules_at(iid, 10), "rules20": rules_at(iid, 20),
                            "rules50": rules_at(iid, 50)} for iid in iids}},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}/summary.json")


if __name__ == "__main__":
    main()
