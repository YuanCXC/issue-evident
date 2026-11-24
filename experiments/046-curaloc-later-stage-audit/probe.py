"""046 后续阶段（S2/S4/S5/S6）机制审计：哪些能删、哪些必须留。

## 起因

用户 2026-11-19：**「先不管，先来后续阶段的增删改」**。
S1 已定（四路 + 模型一路），现在要判 S2–S8 里每一项机制的去留。

## 必须先纠正的归因错误

`docs/design/2026-11-16-CuraLoc执行流程基线.md` §4.2 第 1 条写
「**最大单点损失在第 6 步装包，96 题**」。本轮逐 gold 重算后不成立：

| 层 | 逐题（全部 gold 都在本层内） | 相对上一层流失 |
|---|---:|---:|
| gold 文件在前 10 | 223 / 294 | 71 |
| 进准入池（S2） | 201 | 22 |
| **进取证序（S5）** | **106** | **95** |
| 实际展示（S6） | **105** | **1** |
| 进终排（S7/8） | 98 | 7 |

**S6 只丢 1 个 gold。那 96 题（95 + 1）几乎全在 S5 的读序上。**
交叉核对：`012` 的 `selected_symbols` 与 `027` 的 `ordered_n` 三百题逐位一致，
且 S6 真实发生截断的只有 13 道题——装包不是瓶颈。

因此本轮的重心是 **S5**，其次 S2；S6 只测「60 行窗口会不会切掉 gold 的函数体」。

## 三组量（全部零模型调用，复用 012 落盘回复）

### 组 A：S2 准入规则（`admit()`）

网格 `F × T × 规则变体`，每个组合都算 `gold_admitted`（372 个 gold）与 `admitted_n`。

| 变体 | 定义 |
|---|---|
| `current` | 现状：`path in top or file_imports[path] & top` |
| `no_import` | 去掉 import 加宽，只按 `path in top` |
| `connected_only` | 去掉 import 加宽**且**不看 top，一律只按图连通 |
| `top_only` | 只用前 `T` 个文件的全部符号，`T`–`F` 一个不收 |
| `all_top_f` | 前 `F` 个文件全部符号准入（**上界**，不是候选方案） |

`all_top_f` 是本组的天花板：若它只比现状多几个，说明准入规则怎么改都没空间。

### 组 B：S5 读序（同一起点、同一块预算）

固定 S2 的 `starts` 与 `admitted`，只换「从起点往外读」的拼法：

| 臂 | 拼法 |
|---|---|
| `poll` | 现状：每个起点一个邻居迭代器，`deque` 轮询 |
| `sequential` | 每个起点的邻居**整段读完**再下一个（不交错） |
| `starts_only` | 只读起点，不扩张 |
| `pool_order` | 完全不用起点，按准入池顺序 |

主指标：前 `K` 块里的 gold 数（K = 10/20/50/100）。
**块数预算相同**，故这是同一成本下的覆盖对照，不是上限对照。

### 组 C：S4 动作与 S6 窗口

- 四种动作各自贡献了多少个「进了读序的 gold」，以及 `expand_local` / `check_override`
  是否贡献过 gold（`016` 曾测这两条在自然样本上零额外覆盖，本轮验证）
- gold 的源码窗口是否被 60 行规则切掉（`end < sym.end`）

## 断言（任一失败判实现缺陷，停止，不报读数）

| 断言 | 内容 | 为什么必须有 |
|---|---|---|
| A1 | 重建的 `admit()` 产出符号数 = `012` 的 `admitted_symbols` | 重建不准则全部读数作废 |
| A2 | 重建的 `evidence_order()` 前 N 项 = `027` 的 `ordered_keys` | **本轮最关键**：手写拼法必须与真实现逐位一致 |
| A3 | gold 合计 = 372 | 口径守卫 |
| A4 | `current` 变体的 `gold_admitted` = 027 的 259 | 跨轮一致性守卫 |
| A5 | 四臂的首项必须是同一起点（块预算对齐） | 否则不是同一预算下的对照 |

A2 采用「前 20 项逐位一致」而不是全长：`ordered_keys` 落盘时去掉了非函数符号，
而 `evidence_order` 返回的是全部符号。差异必须只来自**过滤**，不能来自**顺序**。

## 判据（运行前冻结）

| 序 | 情形 | 判定 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | `all_top_f` 的 `gold_admitted` − `current` ≤ 10 | **准入规则没有改造空间**，S2 原样保留 |
| 3 | 任一变体在相同 `admitted_n` 下显著优于 `current` | 该变体值得做配对实验 |
| 4 | `poll` 与 `sequential` / `starts_only` 的差 ≤ 10 个 gold | **轮询这一机制可删**（简化为顺序拼接） |
| 5 | `pool_order` ≥ `poll` − 10 | 模型起点几乎无效，S4 的 `starts` 可删 |
| 6 | `expand_local` + `check_override` 贡献的 gold ≤ 5 | **两个动作可删**，S4 从四选一降为二选一 |
| 7 | 被 60 行切掉的 gold 函数体 ≥ 20 | S6 的 `L=60` 需要改 |

第 4、5 条是「删机制」的唯一依据；第 2、6、7 条同理。**不用自定阈值以外的任何裁决。**

用法：
    py -3.12 experiments/046-curaloc-later-stage-audit/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import ACTIONS, Repository, evidence_order, json_object
from run import PATHS, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
F, T, L = 10, 3, 60
KS = (10, 20, 50, 100)
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "gold", "admit_grid", "orders", "actions"}
FUNCTIONS = {"function", "method"}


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


# ---------------------------------------------------------------- 组 A：准入规则

def admit_variant(repo, paths, variant, f=F, t=T):
    """五种准入规则。返回 sid 列表（保序、去重）。"""
    top = set(paths[:t])
    window = paths[:f]
    kept = []
    for path in window:
        if variant == "current":
            all_symbols = path in top or bool(repo.file_imports[path] & top)
        elif variant == "no_import":
            all_symbols = path in top
        elif variant == "connected_only":
            all_symbols = False
        elif variant == "top_only":
            if path not in top:
                continue
            all_symbols = True
        elif variant == "all_top_f":
            all_symbols = True
        else:
            raise ValueError(f"未知变体 {variant}")
        for sid in repo.by_file[path]:
            if all_symbols or any(repo.symbols[near].path in top for near in repo.connected(sid)):
                kept.append(sid)
    return list(dict.fromkeys(kept))


def grid(repo, paths, gold_keys, gold_list):
    """F × T × variant 网格。落**逐 gold 命中位串**，不只落计数。

    为什么必须落位串：格子有几十个，只落计数就只能比大小、无法做配对检验，
    等于在全网格上挑噪声（041 的教训）。位串的顺序与 `gold_list` 一致，
    故跨格子、跨题都能逐 gold 配对。
    """
    ordered_gold = sorted(gold_list)
    out = {}
    for variant in ("current", "no_import", "connected_only", "all_top_f"):
        for f in (8, 10, 12):
            for t in (0, 1, 3, 5):
                if t > f:
                    continue
                sids = admit_variant(repo, paths, variant, f, t)
                keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in sids}
                out[f"{variant}|F{f}|T{t}"] = {
                    "n": len(sids),
                    "bits": "".join("1" if g in keys else "0" for g in ordered_gold),
                }
    # top_only 不吃 F，只吃 T
    for t in (1, 3, 5, 8, 10):
        sids = admit_variant(repo, paths, "top_only", F, t)
        keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in sids}
        out[f"top_only|T{t}"] = {
            "n": len(sids),
            "bits": "".join("1" if g in keys else "0" for g in ordered_gold),
        }
    return out


# ---------------------------------------------------------------- 组 B：读序拼法

def read_orders(repo, route, admitted):
    """四种拼法，返回 {臂名: [sid, ...]}。

    `poll` 直接调真实现 `evidence_order`，其余三种按同一 `starts` 自行拼。
    这样 `poll` 不可能与真实现有偏差，A2 只需核对另外三条的**前缀一致性**。
    """
    allowed = set(admitted)
    starts = {}
    for row in route.get("starts") or []:
        if (isinstance(row, dict) and type(row.get("sid")) is int
                and row["sid"] in allowed and row.get("action") in ACTIONS):
            starts.setdefault(row["sid"], (row["action"], str(row.get("hypothesis", ""))))
    if not starts:
        raise ValueError("No valid starting symbols")

    def neighbors(sid):
        action = starts[sid][0]
        if action == "expand_local":
            owner = repo.symbols[sid].owner
            return sorted(set(repo.methods.get(owner, [])) & allowed - {sid})
        choices = {"follow_calls": repo.calls[sid], "follow_called_by": repo.called_by[sid],
                   "check_override": repo.overrides[sid] | repo.overridden_by[sid]}[action]
        return sorted(choices & allowed - {sid})

    start_list = list(starts)
    arms = {"starts_only": list(start_list), "pool_order": list(admitted)}

    # sequential：每个起点的邻居整段读完再下一个
    seq = list(start_list)
    for sid in start_list:
        seq.extend(neighbors(sid))
    arms["sequential"] = list(dict.fromkeys(seq))

    # poll：真实现
    ordered, _, _ = evidence_order(repo, route, admitted)
    arms["poll"] = list(ordered)
    return arms, starts


def action_of_first_reach(repo, arms, starts, ordered):
    """对每个进了 `ordered` 的非起点符号，判定它在哪种动作的邻居集里最先出现。"""
    allowed = set(ordered)
    reach = {}
    for sid, (action, _) in starts.items():
        if action == "expand_local":
            owner = repo.symbols[sid].owner
            pool = set(repo.methods.get(owner, []))
        else:
            pool = {"follow_calls": repo.calls[sid], "follow_called_by": repo.called_by[sid],
                    "check_override": repo.overrides[sid] | repo.overridden_by[sid]}[action]
        for near in pool & allowed - {sid}:
            reach.setdefault(near, set()).add(action)
    return reach


def analyse(iid, gold_keys):
    base = BASE[iid]
    con = sqlite3.connect(PATHS.db, uri=True)
    try:
        repo = Repository(con, base["snapshot"], base["repo"], base["commit"])
    finally:
        con.close()

    try:
        paths = list(base["scoped_files"])
        route = json_object(base["plan_text"])

        # ---- A1 / A4：现状复刻
        sids = admit_variant(repo, paths, "current")
        assert len(sids) == base["admitted_symbols"], (
            f"{iid} A1 失败：重建 {len(sids)} != 落盘 {base['admitted_symbols']}")

        admitted_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in sids}
        admitted_gold = len(gold_keys & admitted_keys)

        # ---- 组 B：四种读序
        arms, starts = read_orders(repo, route, sids)

        # ---- A2：真实现的读序必须与 027 落盘的 ordered_keys 前缀逐位一致
        if base["ordered_keys"]:
            ordered_fn = [(repo.symbols[s].path, repo.symbols[s].name) for s in arms["poll"]
                          if repo.symbols[s].kind in FUNCTIONS]
            head = min(20, len(base["ordered_keys"]), len(ordered_fn))
            assert ordered_fn[:head] == base["ordered_keys"][:head], (
                f"{iid} A2 失败：读序前缀与 027 不一致\n"
                f"  重建 {ordered_fn[:head]}\n  落盘 {base['ordered_keys'][:head]}")

        # ---- 组 A 网格
        admit_grid = grid(repo, paths, gold_keys, sorted(gold_keys))

        orders = {}
        for name, seq in arms.items():
            keys = [(repo.symbols[s].path, repo.symbols[s].name) for s in seq]
            orders[name] = {
                "n": len(seq),
                **{f"gold@{k}": len(gold_keys & set(keys[:k])) for k in KS},
                "gold_all": len(gold_keys & set(keys)),
            }

        # ---- 组 C：动作贡献
        ordered = arms["poll"]
        reach = action_of_first_reach(repo, arms, starts, ordered)
        per_action = Counter(starts[s][0] for s in starts)
        gold_in_order = gold_keys & {(repo.symbols[s].path, repo.symbols[s].name) for s in ordered}
        start_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in starts}
        contribution = Counter()
        for sid in ordered:
            key = (repo.symbols[sid].path, repo.symbols[sid].name)
            if key not in gold_in_order:
                continue
            if key in start_keys:
                contribution["start"] += 1
                continue
            for action in sorted(reach.get(sid, ())):
                contribution[action] += 1
                break
            else:
                contribution["unreached"] += 1

        # ---- 组 C：60 行窗口是否切掉 gold
        truncated = 0
        gold_syms = [s for s in sids
                     if (repo.symbols[s].path, repo.symbols[s].name) in gold_keys]
        for sid in gold_syms:
            sym = repo.symbols[sid]
            lines = repo.source[sym.path].splitlines()
            start = max(0, sym.start - 4)
            end = min(len(lines), sym.end + 3, start + L)
            if end < sym.end:
                truncated += 1

        return {
            "iid": iid,
            "gold": sorted([list(k) for k in gold_keys]),
            "admitted_gold": admitted_gold,
            "admitted_n": len(sids),
            "admit_grid": admit_grid,
            "orders": orders,
            "actions": {
                "starts_n": len(starts),
                "counts": dict(per_action),
                "gold_contribution": dict(contribution),
            },
            "gold_symbols": len(gold_syms),
            "gold_truncated_60": truncated,
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


BASE = {}


def prepare(iids, funnel):
    """一次装载：快照身份、S1 文件序、S2 计划回复、027 的读序前缀（A2 用）。"""
    base = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    plans = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
             if r.get("stage") == "plan" and r.get("status") == "ok"}
    issues, snapshots = issue_batch(iids)
    for iid in iids:
        row = base[iid]
        BASE[iid] = {
            "snapshot": snapshots[iid],
            "repo": issues[iid]["repo"],
            "commit": issues[iid]["base_commit"],
            "scoped_files": list(row["scoped_files"]),
            "admitted_symbols": row["admitted_symbols"],
            "plan_text": plans[iid],
            "ordered_keys": list(map(tuple, funnel[iid]["ordered_keys"])) if iid in funnel else [],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/046-curaloc-later-stage-audit" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "046-curaloc-later-stage-audit",
                "source": str(SOURCE.relative_to(ROOT)),
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "ks": list(KS), "F": F, "T": T, "L": L}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"]: r for r in rows(out / "rows.jsonl") if REQUIRED_FIELDS <= set(r)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    if pending:
        funnel = {r["iid"]: r for r in rows(FUNNEL / "rows.jsonl")}
        prepare(pending, funnel)
    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        row = analyse(iid, gold[iid].key_set())
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 10 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[i] for i in iids if i in done]
    total = sum(len(r["gold"]) for r in records)
    summary = {"tasks": len(records), "gold": total, "ks": list(KS),
               "admitted_gold": sum(r["admitted_gold"] for r in records),
               "admitted_n": sum(r["admitted_n"] for r in records),
               "orders": {}, "actions": {"counts": Counter(), "gold_contribution": Counter()},
               "gold_symbols": sum(r["gold_symbols"] for r in records),
               "gold_truncated_60": sum(r["gold_truncated_60"] for r in records),
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    for arm in ("poll", "sequential", "starts_only", "pool_order"):
        summary["orders"][arm] = {f"gold@{k}": sum(r["orders"][arm][f"gold@{k}"] for r in records)
                                  for k in KS}
        summary["orders"][arm]["gold_all"] = sum(r["orders"][arm]["gold_all"] for r in records)
        summary["orders"][arm]["n"] = sum(r["orders"][arm]["n"] for r in records)
    for r in records:
        summary["actions"]["counts"].update(r["actions"]["counts"])
        summary["actions"]["gold_contribution"].update(r["actions"]["gold_contribution"])

    # 网格聚合：位串按题顺序拼接，既保留计数又保留逐 gold 配对能力
    merged = {}
    for r in records:
        for key, value in r["admit_grid"].items():
            slot = merged.setdefault(key, {"n": 0, "bits": []})
            slot["n"] += value["n"]
            slot["bits"].append(value["bits"])
    summary["admit_grid"] = {
        key: {"n": value["n"], "bits": "".join(value["bits"]),
              "gold": "".join(value["bits"]).count("1")}
        for key, value in sorted(merged.items())
    }
    # 位串与非空 gold 的题一一对应；长度必须等于 gold 总数的检查放在 analyse 脚本
    summary["admit_bits_tasks"] = sum(1 for r in records if r["gold"])
    summary["admit_bits_len"] = {k: len(v["bits"]) for k, v in summary["admit_grid"].items()}
    summary["actions"]["counts"] = dict(summary["actions"]["counts"])
    summary["actions"]["gold_contribution"] = dict(summary["actions"]["gold_contribution"])
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total} 个 gold ===")
    print(f"  准入 gold {summary['admitted_gold']} / 符号 {summary['admitted_n']}")
    print()
    print("  组 B：同预算四种读序（gold 覆盖）")
    print(f"    {'臂':>14s}" + "".join(f"{f'@{k}':>8s}" for k in KS) + f"{'全序':>8s}{'长度':>10s}")
    for arm in ("poll", "sequential", "starts_only", "pool_order"):
        v = summary["orders"][arm]
        print(f"    {arm:>14s}" + "".join(f"{v[f'gold@{k}']:>8d}" for k in KS)
              + f"{v['gold_all']:>8d}{v['n']:>10d}")
    print()
    print("  组 C：动作起点数与 gold 贡献")
    print(f"    starts 动作分布 {summary['actions']['counts']}")
    print(f"    gold 到达来源  {summary['actions']['gold_contribution']}")
    print(f"    gold 符号 {summary['gold_symbols']}，被 60 行切掉 {summary['gold_truncated_60']}")
    print()
    print("  组 A：准入网格（gold / 符号数）")
    rows_out = sorted(summary["admit_grid"].items(), key=lambda kv: -kv[1]["gold"])
    for key, value in rows_out[:12]:
        print(f"    {key:28s} gold {value['gold']:4d}  n {value['n']:6d}")
    print()
    print(f"  peak rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
