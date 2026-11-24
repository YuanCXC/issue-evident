"""045 模型一路的提示词形态：三视角合成一条 vs 单列表直接给一条。

## 用户 2026-11-19 的方案

> 四路 + 模型一路，模型一路可以用类似三视角合一的方式。

其中「四路 + 模型一路」已由 **043 的 `M1_nom_union` 证实**：

| | 纯四路 | 四路 + 模型三路并集 1 榜 |
|---|---:|---:|
| `gold_admitted` | 268 | **297**（+29，p<0.0001） |
| `complete` | 210 | 233 |
| @10 | 241 | 261 |

**但 043 的模型提名来自 CuraLoc 的三视角回复**（012 落盘），
提示词里明确写着 `ownership` / `execution` / `enforcement`。
这三个词本身就是 CuraLoc 的创新。

故本轮要回答：**把三视角提示词换成「一条列表」，效果会不会掉？**

## 两条臂（本轮只做模型侧，零检索改动）

| 臂 | 提示词形态 | 来源 |
|---|---|---|
| `T_perspectives` | 三视角，各 6–10 个 + `consumer` + `reason` | 012 已落盘，**零新调用** |
| `S_single` | 一条列表，不限分组，只要 `path` + `reason` | **本轮新跑 300 次调用** |

**`S_single` 的提示词不出现 `ownership` / `execution` / `enforcement` 任何一个词。**

## 判据（读数之前冻结，含检验）

主指标：把两条臂各自的提名作为「第 5 路」并入四路 RRF 后，
`gold_admitted` 与 `complete` 的对比（复用 043 的框架）。

配对比较用 **McNemar 精确检验**（逐 gold）。

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | `S_single` vs `T_perspectives` 的 p < 0.05 且 `S` 更好 | 单列表更好，直接采用 |
| 2 | p < 0.05 且 `S` 更差 | 三视角有价值，需要换别的替代方式 |
| 3 | p ≥ 0.05 | **两者等效**：单列表可用，且它不属 CuraLoc 创新 |

判据 3 是本轮最可能的结果——043 已测「模型路内部怎么排几乎无差别」
（并集序 vs 票数序 p=1.0000，三视角并集 vs 仅 ownership p=0.2891）。
若提示词形态也等效，则**没有任何理由保留三视角的措辞**。

## 成本与预算

- 300 次生成调用，模型 `Qwen/Qwen3-8B`，`temperature=0.3`
- 上下文：与 012 相同的 `28672`（保持可比）
- 预计 2–3 小时（含硅基流动限流退避）
- 逐题落盘，可断点续跑

## 一个必须写明的可比性前提

012 的 `file_prompt` 会按 `transport.estimate` 选更短的那份仓库视图
（含符号清单 vs 纯路径清单 vs 按目录分组）。本轮**沿用同一个选择逻辑**，
否则提示词的输入规模不同，`S` 与 `T` 的对比就不成立。

用法：
    py -3.12 experiments/045-curaloc-model-prompt/run.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
import run as _run_module
from curaloc import InvalidOutput, Repository, grouped_paths
from run import MODEL, SYSTEM, Transport, issue_batch
from src.config.paths import PATHS

# **只在本进程内加大 files 阶段的输出上限，不改 012 的源文件。**
# `Transport` 在两处读模块级 `MAX_OUTPUT`：`fits()` 的预算判断与 `max_tokens`。
# 二者必须一起变，否则 `fits()` 会按 2304 判定并提前 raise。
_run_module.MAX_OUTPUT["files"] = 4096
from src.evaluation.gold import load_gold
from src.faithful.bridge import load_env

import openai

RSS_LIMIT = 2400
CONTEXT = 28672
# 单列表的 reason 比三视角长：012 的 2304 是按「每个视角 6–10 条短理由」定的，
# 实测单列表 10 条就需要 2304 且被截断（finish_reason=length）。
# 拉到 4096，并把 reason 限制在 12 词以内。
MAX_OUTPUT_FILES = 4096
REQUIRED_FIELDS = {"iid", "status"}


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


def single_prompt(issue, view):
    """单列表提示词。**不出现任何视角词汇。**

    与 012 的 `file_prompt` 的三点差别，逐条写明：

    1. 不再分 `ownership`/`execution`/`enforcement` 三组，只要一条有序列表
    2. 不再要 `consumer` 概率（040 已证它是位置的重新编码，无独立信息）
    3. 不再要求每个视角 6–10 个，只要求整体 10 个

    **reason 限 12 词以内**：012 的 `MAX_OUTPUT["files"] = 2304` 是按三视角设计的，
    单列表若每条形如「This file handles the writing interface for ASCII formats ...」
    会在 10 条时就被截断（实测 finish_reason=length）。
    """
    return (
        "Find the files most likely to need edits for this issue. "
        "List them in order, most likely first. Base each choice on what the issue says "
        "and what the repository inventory shows. Give exactly 10 paths. "
        "Each reason must be 12 words or fewer. "
        "Return JSON only, for example "
        '{"files":[{"path":"pkg/file.py","reason":"one short reason"}]}.\n\n'
        f"Issue:\n{issue}\n\nRepository inventory:\n{view}"
    )


def nominations(parsed):
    """从单列表回复里取有序去重路径。"""
    out, seen = [], set()
    for vote in (parsed.get("files") or []):
        if isinstance(vote, dict) and isinstance(vote.get("path"), str):
            path = vote["path"]
            if path not in seen:
                seen.add(path)
                out.append(path)
    return out


def run_one(repo, iid, issue, transport):
    """与 012 的 `localize` 相同的视图选择逻辑，只替换提示词。"""
    prompt = min((single_prompt(issue, view) for view in repo.views()),
                 key=transport.estimate)
    if transport.full and not transport.fits("files", prompt):
        prompt = single_prompt(issue, "\n".join(repo.source))
        if not transport.fits("files", prompt):
            prompt = single_prompt(issue, grouped_paths(repo.source))
    estimate = transport.estimate(prompt)
    # 输入 + 本轮的输出上限必须放进上下文；单列表的输出上限已提到 4096
    if estimate * 1.15 + MAX_OUTPUT_FILES > CONTEXT:
        return {"iid": iid, "status": "context_overflow", "prompt_estimate": estimate,
                "latency_s": 0.0}

    def validate(parsed):
        paths = nominations(parsed)
        if not paths:
            raise InvalidOutput("No files in the reply")
        return paths

    started = time.monotonic()
    try:
        paths = transport.request(iid, "files", prompt, validate)
        return {"iid": iid, "status": "ok", "files": paths,
                "n_files": len(paths), "prompt_estimate": estimate,
                "latency_s": round(time.monotonic() - started, 3)}
    except Exception as exc:                      # noqa: BLE001 - 逐题记录，不中断
        return {"iid": iid, "status": type(exc).__name__, "error": str(exc)[:400],
                "prompt_estimate": estimate,
                "latency_s": round(time.monotonic() - started, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--interval", type=float, default=0.0)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    out = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in
                rows(ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300/rows.jsonl")
                if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "045-curaloc-model-prompt", "model": MODEL,
                "context_estimate": CONTEXT, "temperature": 0.3,
                "prompt_form": "single_list", "iids": iids,
                "arm": "S_single", "compare_to": "T_perspectives (012 落盘)"}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl") if REQUIRED_FIELDS <= set(row)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | model {MODEL}", flush=True)

    env = load_env()
    client = openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"],
                           max_retries=0)
    transport = Transport(out, CONTEXT, args.interval, client, full=True)

    memguard.watch(RSS_LIMIT)
    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    started_count = 0
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                row = run_one(repo, iid, issues[iid]["problem_statement"], transport)
            finally:
                del repo
                gc.collect()
            append(out / "rows.jsonl", row)
            done[iid] = row
            if row["status"] == "ok":
                started_count += 1
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} {row['status']} "
                  f"files={row.get('n_files', 0)} elapsed {elapsed:.0f}s "
                  f"rss {memguard.rss_mb():.0f}MB", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    ok = [r for r in records if r["status"] == "ok"]
    summary = {"tasks": len(records), "ok": len(ok),
               "model": MODEL, "context_estimate": CONTEXT,
               "mean_files": round(sum(r["n_files"] for r in ok) / max(1, len(ok)), 2),
               "failures": {s: sum(1 for r in records if r["status"] == s)
                            for s in {r["status"] for r in records}},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    save(out / "summary.json", summary)
    print()
    print(f"=== {len(records)} 题：成功 {len(ok)}，失败 {len(records) - len(ok)} ===")
    print(f"  每题平均提名 {summary['mean_files']} 个文件")
    print(f"  失败类型：{summary['failures']}")
    print(f"  peaks rss {summary['peak_rss_mb']}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
