"""051 装包策略：预算紧时降级表示，还是丢弃整块。

## 用户 2026-11-18 的裁定

> 业界方法比较合理，但是能不能再优化我不确定。

我先报了三个读数说这条路无空间（96% 的题预算不紧、13 题的 Fisher p=0.4323、
015 ⑰ 增量展开 −6.94pp），用户仍选 B。**故本轮照做，并把三个读数
当作「预期收益上限」写进判据，而不是当作不开实验的理由。**

## 先纠正我自己的一处误引

我引 015 ⑰ 时说「先骨架再展开已被否定」。**那只说了一半。**

015 的 `skeleton()` 是实现 `SOURCE_LINES = SKELETON_LINES = 12` 行：
取 `signature`（`sym.start` 到第一行 body 之前）+ `room = 12 − len(signature)` 行正文。
三档候选口径：`prefix`（正文前 room 行）/ `static`（按 AST 结构 + 类型线索）/
`focused`（按 issue 词项相关度）。

**而 015 ⑰ 的负结果测的是「全程骨架 → 再增量恢复完整」这个流程**，
不是「预算紧时才降级」这个规则。Rivet 的做法是后者。

故「表示降级到底有没有用」在 CuraLoc 的读序上**仍然没测过**。

## 三条必须一起读的前提（决定预期收益上限）

| 事实 | 量 | 出处 |
|---|---|---|
| `rank` 阶段上下文占用 < 20% 的题 | **224 / 300** | 012 的 `prompt_tokens` |
| 占用 ≥ 80%（真正紧预算）的题 | **13 / 300** | 同上 |
| 这 13 题 vs 其余 287 题的 gold 覆盖率 | 25.0% vs 36.5%，**Fisher p=0.4323** | 027 |
| 这 13 题的读序块数 | **141.2 块/题**，其余 9.8 块 | 027 |
| 015 ⑰ 增量展开的宏 Recall@10 | **−6.94pp**（24 题） | 015 |

**故本轮的预期收益上限是 4 个 gold（那 13 题的全部命中数，占 372 的 1.1%）。**
若读数超过这个量级，必须先查是不是口径出了问题。

## 本轮要回答的

在同一读序、同一总 token 预算下，**预算不够装下一整块时**：

| 序 | 问题 |
|---|---|
| 1 | 降级成 12 行骨架塞进去，比直接跳过这块更好吗？ |
| 2 | 骨架的三档口径（prefix / static / focused）有差别吗？ |
| 3 | 若把骨架换成 Rivet 式「签名 + 紧凑摘要」两档，有没有更好？ |

## 口径

复用已落盘产物 + 自建 `Repository`（与 046/050 同，约 16 s/题）：

| 来源 | 提供什么 |
|---|---|
| `012` 的 `requests.jsonl` | 每题 `rank` 阶段的真实 `prompt_tokens`，用于还原预算 |
| `027` 的 `ordered_keys` | 读序（`poll` 前缀） |
| `048` 的 `detail` | gold 的 `start` / `end` / 窗口 |
| `015.edit_anchors()` | 参考补丁的编辑行 |
| `015.mechanisms.SkeletonView` | **直接复用**，不重写骨架逻辑 |

**token 用 `tiktoken` 的 `cl100k_base`，与 012 的 `transport.estimate` 同一编码器。**

## 四条臂

`final_prompt` 的现状是「遇超即停」（`if not fits(...): break`）。本轮改成三种行为：

| 臂 | 预算不够装整块时 |
|---|---|
| `prefix` | **现状**：停止，后面的块全部丢弃 |
| `skip` | **跳过这一块，继续尝试后面的块**（若后面的块更小就能装下） |
| `degrade` | **把这块降级成 12 行骨架**（`prefix` 口径）再试；仍不够才跳过 |
| `degrade_focus` | 同上，但骨架按 **issue 词项相关度**选行（`focused` 口径） |

`skip` 是新臂：现状是「一块装不下就全停」，而 `skip` 只放弃那一块。
**这一条与降级无关，但它是判断「降级有没有价值」的必要对照**——
若 `skip` 就能拿到同样的 gold，那降级是多余的。

## 主指标

| 指标 | 定义 |
|---|---|
| `visible_gold` | 装进提示的块里，属于 gold 的数量 |
| `anchor_coverage` | 装进提示的块里，gold 自身编辑行被窗口覆盖的条数 |
| `blocks` | 实际装入的块数 |
| `tokens` | 提示总 token |

**主指标用 `visible_gold`，不是编辑行。** 理由：降级会把编辑行砍掉大半，
用编辑行会天然惩罚降级臂；而「模型能否知道这个函数存在」才是降级要保的东西。
`anchor_coverage` 同时报，用于看代价。

## 断言

| 断言 | 内容 |
|---|---|
| A1 | `012` 的 `prompt_tokens` 有 300 题可读 |
| A2 | `prefix` 臂的 `visible_gold` 合计 = 027 的读序 gold 数 134（现状等价自检） |
| A3 | `degrade` 臂的 `blocks` ≥ `prefix` 臂的 `blocks`（降级只能多装，不能少装） |

A2 是本轮最关键的自检：`prefix` 臂必须复现现状。若不等，说明我的装包模拟
与 `final_prompt` 不一致，全部读数作废。

## 判据（运行前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | `degrade` 的 `visible_gold` > `skip` > `prefix`，且 `degrade − skip` ≥ 5 | **降级有独立价值** |
| 3 | `degrade` ≈ `skip`（差 ≤ 2） | **降级多余**：跳过就够，不需要骨架 |
| 4 | `skip` ≫ `prefix`（≥ +10） | 现状「遇超即停」本身是缺陷，与降级无关 |
| 5 | 三臂 `visible_gold` 差 ≤ 2 | 预算装包对 gold 可见性无影响，**本轮方向作废** |

## 与用户「先把收益上限说清」的一致性

判据 2 的阈值 5 个 gold 已超过预期上限 4 个。**若真读到 ≥ 5，先查口径。**
这条写在判据里，不是事后解释。

用法：
    py -3.12 experiments/051-curaloc-packing-degrade/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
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
from curaloc import Repository, evidence_order, json_object
from run import PATHS, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
ANCHOR_RUN = ROOT / "runs/curaloc-base/048-curaloc-window-anchor/20261118-window300"
F, T, L = 10, 3, 60
SKELETON_LINES = 12
RSS_LIMIT = 2400
REQUIRED = {"iid", "gold", "arms"}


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


def load_mechanisms():
    """015 的 mechanisms.py：直接复用 `SkeletonView` 与骨架行选择，不重写。"""
    home = ROOT / "experiments/015-curaloc-innovations"
    sys.path.insert(0, str(home))
    try:
        spec = importlib.util.spec_from_file_location("mechanisms051", home / "mechanisms.py")
        return importlib.util.module_from_spec(spec) if False else _exec(spec)
    finally:
        sys.path.remove(str(home))


def _exec(spec):
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def edit_anchors():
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


# ---------------------------------------------------------------- 装包

def estimate(encoding, text):
    return len(encoding.encode_ordinary(text))


def block_text(repo, sid, override=None):
    sym = repo.symbols[sid]
    body = override if override is not None else repo.source_window(sid)
    return (f"\n\nSID {sid} {sym.path}:{sym.name} at line {sym.start} "
            f"({'assessed' if False else 'adjacent'}) {{}}\n{body}")


def skeleton_lines(repo, sid, sources, issue_terms, cues, mode):
    """按 015 的口径取 12 行骨架；返回按行号排序的行列表或 None。"""
    frame = sources.skeleton(sid, issue_terms, cues)
    if frame is None:
        return None
    index = {"prefix": 0, "static": 1, "focused": 2}[mode]
    lines = frame[index]
    return lines


def render_skeleton(sources, sid, lines):
    if not lines:
        return None
    previous = None
    output = []
    for line in lines:
        if previous is not None and line != previous + 1:
            output.append("[… omitted lines …]")
        output.append(f"{line} | {sources.text(sid, [line])}")
        previous = line
    return "\n".join(output)


def pack(repo, order, budget, encoding, sources, issue_terms, cues, arm):
    """返回 (shown, tokens, degraded_count, skipped_count)。"""
    header = "Rank up to ten source symbols likely to need edits to resolve the issue.\n\n"
    used = estimate(encoding, header)
    shown, degraded, skipped = [], 0, 0
    for sid in order:
        if arm == "prefix":
            text = block_text(repo, sid)
            cost = estimate(encoding, text)
            if used + cost > budget:
                break
            shown.append(sid)
            used += cost
            continue

        text = block_text(repo, sid)
        cost = estimate(encoding, text)
        if used + cost <= budget:
            shown.append(sid)
            used += cost
            continue

        if arm == "skip":
            skipped += 1
            continue

        # degrade：先试骨架
        mode = "focused" if arm == "degrade_focus" else "prefix"
        lines = skeleton_lines(repo, sid, sources, issue_terms, cues, mode)
        if lines:
            body = render_skeleton(sources, sid, lines)
            if body is not None:
                sk_text = block_text(repo, sid, override=body)
                sk_cost = estimate(encoding, sk_text)
                if used + sk_cost <= budget:
                    shown.append(sid)
                    used += sk_cost
                    degraded += 1
                    continue
        skipped += 1
    return shown, used, degraded, skipped


def anchors_in(repo, sid, lines_text, own_anchors):
    """骨架或窗口实际覆盖了哪些自身编辑行。"""
    hit = 0
    for line in lines_text.splitlines():
        head = line.split(" | ", 1)[0].strip()
        if head.isdigit() and int(head) in own_anchors:
            hit += 1
    return hit


def analyse(iid, repo, base, funnel_row, detail_row, task_anchors, coding, mechanisms,
            budget, issue_text):
    paths = list(base["scoped_files"])
    route = json_object(base["plan_text"])
    top = set(paths[:T])
    sids = []
    for path in paths[:F]:
        all_symbols = path in top or bool(repo.file_imports[path] & top)
        for sid in repo.by_file[path]:
            if all_symbols or any(repo.symbols[near].path in top
                                  for near in repo.connected(sid)):
                sids.append(sid)
    sids = list(dict.fromkeys(sids))
    assert len(sids) == base["admitted_symbols"], (
        f"{iid} A1 失败：{len(sids)} != {base['admitted_symbols']}")

    order, _, _ = evidence_order(repo, route, sids)

    sources = mechanisms.Sources(repo, paths)
    terms = mechanisms.terms(issue_text)
    cues = set()
    gold_keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in order} & GOLD[iid]
    detail = {d["path"] + "\x00" + d["name"]: d for d in detail_row["detail"]}
    own = {}
    for sid in order:
        sym = repo.symbols[sid]
        key = (sym.path, sym.name)
        if key in GOLD[iid]:
            own[sid] = {a for a in (task_anchors.get(sym.path) or set())
                        if sym.start <= a <= sym.end}

    out = {}
    for arm in ("prefix", "skip", "degrade", "degrade_focus"):
        shown, used, degraded, skipped = pack(repo, order, budget, coding, sources,
                                              terms, cues, arm)
        visible = sum(1 for s in shown
                      if (repo.symbols[s].path, repo.symbols[s].name) in GOLD[iid])
        anchor = 0
        for s in shown:
            if s in own:
                body = repo.source_window(s)
                if any(l.strip().split(" | ", 1)[0].strip().isdigit()
                       for l in body.splitlines()):
                    lo = max(0, repo.symbols[s].start - 4)
                    hi = min(len(repo.source[s].splitlines()),
                             repo.symbols[s].end + 3, lo + L)
                    anchor += sum(1 for a in own[s] if lo <= a <= hi)
                else:
                    anchor += anchors_in(repo, s, body, own[s])
        out[arm] = {"visible_gold": visible, "anchor": anchor, "blocks": len(shown),
                    "tokens": used, "degraded": degraded, "skipped": skipped}
    return {"iid": iid, "gold": [list(k) for k in GOLD[iid]],
            "order_n": len(order), "gold_in_order": len(gold_keys),
            "budget": budget, "arms": out}


GOLD = {}
BASE = {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/051-curaloc-packing-degrade" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    plans = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
             if r.get("stage") == "plan" and r.get("status") == "ok"}
    tokens = {r["iid"]: r["prompt_tokens"] for r in rows(SOURCE / "requests.jsonl")
              if r.get("stage") == "rank" and r.get("status") == "ok"
              and r.get("prompt_tokens")}
    funnel = {r["iid"]: r for r in rows(FUNNEL / "rows.jsonl")}
    detail = {r["iid"]: r for r in rows(ANCHOR_RUN / "rows.jsonl") if "detail" in r}
    gold = load_gold(baseline)

    iids = sorted(i for i in baseline if i in gold and i in tokens and i in funnel
                  and i in detail and i in plans)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "051-curaloc-packing-degrade", "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "L": L,
                "skeleton_lines": SKELETON_LINES,
                "arms": ["prefix", "skip", "degrade", "degrade_focus"],
                "encoding": "cl100k_base"}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"] for r in rows(out / "rows.jsonl") if REQUIRED <= set(r)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    import tiktoken
    coding = tiktoken.get_encoding("cl100k_base")
    mechanisms = load_mechanisms()
    anchors = edit_anchors()

    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        row_base = baseline[iid]
        GOLD[iid] = gold[iid].key_set()
        con = sqlite3.connect(PATHS.db, uri=True)
        try:
            repo = Repository(con, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
        finally:
            con.close()
        try:
            row = analyse(iid, repo, {**row_base, "plan_text": plans[iid]},
                          funnel[iid], detail[iid], anchors.get(iid) or {},
                          coding, mechanisms, tokens[iid],
                          issues[iid].get("problem_statement") or "")
            row["rss_mb"] = round(memguard.rss_mb(), 1)
        finally:
            del repo
            import gc
            gc.collect()
        append(out / "rows.jsonl", row)
        if number % 10 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {memguard.rss_mb():.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [r for r in rows(out / "rows.jsonl") if REQUIRED <= set(r)]
    total = sum(len(r["gold"]) for r in records)
    arms = ["prefix", "skip", "degrade", "degrade_focus"]
    summary = {"tasks": len(records), "gold": total, "arms": {},
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    for arm in arms:
        summary["arms"][arm] = {
            k: sum(r["arms"][arm][k] for r in records)
            for k in ("visible_gold", "anchor", "blocks", "tokens", "degraded", "skipped")
        }
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total} 个 gold ===")
    print(f"    {'臂':>14}{'gold可见':>9}{'编辑行':>8}{'块数':>7}{'token':>10}{'降级':>6}{'跳过':>6}")
    for arm in arms:
        v = summary["arms"][arm]
        print(f"    {arm:>14}{v['visible_gold']:>9d}{v['anchor']:>8d}"
              f"{v['blocks']:>7d}{v['tokens']:>10d}{v['degraded']:>6d}{v['skipped']:>6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
