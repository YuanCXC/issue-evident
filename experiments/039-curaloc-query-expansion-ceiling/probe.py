"""039 「结构化查询扩展」的天花板：如果模型把 issue 提成好查询，规则能拿到多少？

## 用户的设想（2026-11-19）

> 所有问题都调用大模型，让模型把问题对应的路径或其他信息**结构化提取**出来。
> 如果问题是纯文本，就让模型推断应该去怎么找。

这个设想与 035 / 037 的门控是**两件不同的事**，必须先分清：

| | 门控（035/037） | 查询扩展（本实验） |
|---|---|---|
| 模型做什么 | 判断「这题该不该由我处理」 | 判断「该用什么词去找」 |
| 模型输出 | 一个布尔 / 分数 | 一组查询词、路径提示 |
| 谁做检索 | 规则 **或** 模型，二选一 | 始终是规则 |

**门控的瓶颈**（038 已测）：二选一旦走错就满盘皆输，需要 78.5% 的命中率才回本。
**查询扩展没有这个问题**：模型的输出进入同一个检索器，答错只是排得差一点，
不存在「选错边」的悬崖。这是它相对门控的**结构性优势**，不是精度优势。

## 本脚本要回答的问题

在**不动检索器、只用已落盘读数**的前提下，量化「查询扩展最多能带来什么」。

做法：拿 031 已落盘的函数序，按不同条件切出子集，看 gold 的分布。
**注意边界**：本脚本不能真的做查询扩展（那需要重跑 BM25），
它只回答「如果扩展后的查询能精准命中某类符号，覆盖会是多少」。

## 三个可严格推导的量

1. **`gold_in_repo_top`**：gold 函数在**全仓函数序**里的名次。
   若模型能给出一个完美靶子词（如 `_cstack`），BM25 会把它顶到第一。
   故「gold 名次」就是该 gold 对查询扩展的**敏感度下限**。
2. **`ident_recoverable`**：gold 的 qname 分词里，是否有**罕见词**。
   若 gold 名字本身由常见词组成（`__init__` / `get` / `run`），
   即使用户把函数名原样贴进 issue，BM25 也顶不上来。
   **这类 gold 是查询扩展的天花板本身，不是查询质量问题。**
3. **`path_recoverable`**：gold 所在文件的路径段是否罕见。
   若模型能说出文件名，四路检索的 R2（路径 token ×3）会直接命中。

## 判据（读数之前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | `ident_recoverable` 覆盖的 gold < 60% | **查询扩展的天花板过低**：多数 gold 名字无区分力，扩展救不了 |
| 2 | 覆盖 ≥ 60% 且 `path_recoverable` ≥ 80% | 天花板足够，值得做 |
| 3 | 规则 @50 已覆盖的那批与 `ident_recoverable` 高度重合 | 扩展只能补已覆盖的，无增量 |

用法：
    py -3.12 experiments/039-curaloc-query-expansion-ceiling/probe.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from pool import Pool, _is_test_path, issue_terms, tokenize_text

D031 = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300"
D035 = ROOT / "runs/curaloc-base/035-curaloc-rule-gate/20261118-gate300"
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "gold", "rows"}
RARE_DF = 0.002          # 与 037 同一口径：df ≤ max(2, 0.2% · 文档数)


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


def analyse(iid, gold_keys, rules50):
    """对每个 gold，算它在三个层面的可恢复性。"""
    pool = Pool(iid)
    try:
        pool.build(issue_terms(iid)[0])
        functions = [f for f in pool.functions if not _is_test_path(f["path"])]
        # **必须取首次出现**：`Pool.functions` 里同一个 (path, qname) 会出现多次
        # （同名符号在不同位置被解析出多份）。用字典直接覆盖会取到最后一次，
        # 与 031/035 的「前 K 名里出现过就算」口径不一致 —— 已实测差 1 个 gold。
        rank = {}
        for i, f in enumerate(functions, 1):
            rank.setdefault((f["path"], f["qname"]), i)

        # 全仓文档频率：用于判断某个词是不是「罕见」
        df = Counter()
        for counter in pool.counters:
            for term in counter:
                df[term] += 1
        total_docs = max(1, len(pool.counters))
        rare_cut = max(2, int(RARE_DF * total_docs))

        # 路径段文档频率
        path_df = Counter()
        for path in pool.paths:
            for term in set(tokenize_text(path)):
                path_df[term] += 1

        out = []
        for path, qname in gold_keys:
            position = rank.get((path, qname))
            q_terms = set(tokenize_text(qname))
            p_terms = set(tokenize_text(path))
            rare_q = {t for t in q_terms if df.get(t, 0) <= rare_cut and len(t) >= 3}
            rare_p = {t for t in p_terms if path_df.get(t, 0) <= rare_cut and len(t) >= 3}
            out.append({
                "path": path, "qname": qname,
                "rank": position,
                "n_q_terms": len(q_terms),
                "rare_qname": sorted(rare_q)[:6],
                "rare_path": sorted(rare_p)[:6],
                "ident_recoverable": bool(rare_q),
                "path_recoverable": bool(rare_p),
                "in_rules50": position is not None and position <= 50,
            })
        return {"iid": iid, "gold": len(gold_keys), "rules50": rules50, "rows": out}
    finally:
        pool.close()
        del pool
        import gc
        gc.collect()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/039-curaloc-query-expansion-ceiling" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    d031 = {r["iid"]: r for r in rows(D031 / "rows.jsonl")}
    d035 = {r["iid"]: r for r in rows(D035 / "rows.jsonl")}
    iids = sorted(set(d031) & set(d035))
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "039-curaloc-query-expansion-ceiling",
                "model_calls": 0, "iids": iids, "rare_df": RARE_DF}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"]: r for r in rows(out / "rows.jsonl") if REQUIRED_FIELDS <= set(r)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    memguard.watch(RSS_LIMIT)
    for number, iid in enumerate(pending, 1):
        gold_keys = [tuple(x) for x in d031[iid]["gold"]]
        row = analyse(iid, gold_keys, d035[iid]["covered"]["50"])
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 10 == 0 or number == len(pending):
            print(f"  {number}/{len(pending)} rss {memguard.rss_mb():.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    entries = [e | {"iid": r["iid"]} for r in records for e in r["rows"]]
    total = len(entries)
    print(f"\n=== {len(records)} 题 / {total} 个 gold ===")

    if total != 372:
        print(f"  **警告**：gold 总数 {total} != 372（031 的 gold 口径可能不全）")

    def pct(n):
        return f"{n}/{total} ({n/max(1,total):.1%})"

    ident = [e for e in entries if e["ident_recoverable"]]
    pathr = [e for e in entries if e["path_recoverable"]]
    both = [e for e in entries if e["ident_recoverable"] and e["path_recoverable"]]
    rules = [e for e in entries if e["in_rules50"]]

    print(f"  qname 含罕见词（函数名可顶上来）：{pct(len(ident))}")
    print(f"  路径含罕见段（文件名可命中）  ：{pct(len(pathr))}")
    print(f"  两者都有                      ：{pct(len(both))}")
    print(f"  规则 @50 已覆盖                ：{pct(len(rules))}")

    inc = [e for e in ident if not e["in_rules50"]]
    print(f"\n  规则没覆盖、但 qname 可恢复     ：{len(inc)} 个")
    print(f"  规则没覆盖、路径也不可恢复       ："
          f"{sum(1 for e in entries if not e['in_rules50'] and not e['path_recoverable'] and not e['ident_recoverable'])} 个")

    print("\n=== 名次分布（gold 在全仓函数序里的位置）===")
    buckets = Counter()
    for e in entries:
        r = e["rank"]
        if r is None:
            buckets["不在函数序"] += 1
        elif r <= 10:
            buckets["≤10"] += 1
        elif r <= 50:
            buckets["11–50"] += 1
        elif r <= 200:
            buckets["51–200"] += 1
        elif r <= 2000:
            buckets["201–2000"] += 1
        else:
            buckets[">2000"] += 1
    for label in ("≤10", "11–50", "51–200", "201–2000", ">2000", "不在函数序"):
        if label in buckets:
            print(f"  {label:12s} {buckets[label]:3d}")

    print("\n=== 判读 ===")
    rate_ident = len(ident) / max(1, total)
    rate_path = len(pathr) / max(1, total)
    if rate_ident < 0.60:
        print(f"  按判据 1：qname 可恢复率 {rate_ident:.1%} < 60%")
        print("  → **查询扩展的天花板偏低**：多数 gold 的函数名本身没有区分力，")
        print("    即使模型把函数名原样提出来，BM25 也顶不上去。")
    elif rate_path >= 0.80:
        print(f"  按判据 2：可恢复率 {rate_ident:.1%} ≥ 60%，路径 {rate_path:.1%} ≥ 80%")
        print("  → 天花板足够，方法值得做。")
    else:
        print(f"  按判据 3：介于两者之间（qname {rate_ident:.1%} / 路径 {rate_path:.1%}）")

    summary = {
        "tasks": len(records), "gold": total,
        "ident_recoverable": len(ident), "path_recoverable": len(pathr),
        "both_recoverable": len(both), "in_rules50": len(rules),
        "gaps": dict(buckets), "incremental_ident": len(inc),
    }
    save(out / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
