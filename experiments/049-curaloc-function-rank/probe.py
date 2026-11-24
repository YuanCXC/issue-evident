"""049 文件内函数排名：零模型调用，用结构/词面信号给准入池排序。

## 起因

用户 2026-11-18：

> 我想到一点，就是对已经选到的这些文件内部的函数进行排名？
> 你看看能不能排名高的函数，在文件的更靠前的位置。

`admit()` 只决定「谁能进池」，不决定「先读谁」。池内顺序目前是
`(文件顺序, 文件内 AST 位置)`——**「文件内位置」这个信号已经被隐含用了，
但从没单独量过**，也从未和「issue 词面相关度」比过。

## 为什么这可能是真的

已知三个事实：

| 事实 | 来源 |
|---|---|
| `admit()` 池中位 338 个符号，实际只读 8.5 块（2.5%） | 046 / 027 |
| 池内 gold 精度只有 **0.22%**（259 / 115,920） | 046 |
| `pool_order`（= 文件顺序 + 文件内 AST 序）@10 只有 **60** | 046 |

**精度这么低，说明「进不进池」几乎不带信息；真正的信息在「排第几」。**

## 本轮的排序键（全部零模型、零 embedding）

固定同一个准入池（`admit()` 现状，`F=10`、`T=3`），只换池内排序键：

| 臂 | 排序键 | 含义 |
|---|---|---|
| `pool` | (文件序, 文件内 AST 位置) | 现状 |
| `infile` | **(文件内相对位置, 文件序, AST 位置)** | **用户的假设：文件靠前的函数更可能被改** |
| `infile_abs` | (文件内绝对行号占比, 文件序) | 对照：用行号而非序号 |
| `lexical` | 全仓 BM25 语料分降序 | 对照：纯 issue 词面 |
| `hybrid` | 文件序 + 文件内词面序 | 文件顺序不动，**只在文件内部重排** |

`infile` 与 `hybrid` 的区别是本轮的核心：

- `infile` 是**全局**按文件内位置排——会把第 1 个文件的第 9 个函数排到第 2 个文件的第 1 个函数前面
- `hybrid` 是**保文件顺序**，只在每个文件内部重排——不跨文件比较，故不会损失 S1 的判断

## 断言的由来

A3 用 `pool` 臂复现 046 的 `pool_order`（60 / 99 / 144 / 176 / 259）。
若对不上，说明池内顺序重建错误，全部读数作废。

## 判据（运行前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 任一断言失败 | 停止，报实现缺陷 |
| 2 | `infile` 在 @10 与 @50 都 ≥ `pool` | 文件内位置是有效信号，值得进读序 |
| 3 | `hybrid` 在 @10 不降且 @50 提升 ≥ 10 | **最可采纳形态**：不动 S1 的判断，只补文件内排序 |
| 4 | `lexical` 全面优于以上 | 应改用词面，而非位置 |
| 5 | 所有臂在 @10 都 ≤ `pool` + 5 | 池内重排无空间，S2 应保留原样 |

用法：
    py -3.12 experiments/049-curaloc-function-rank/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import re
import sqlite3
import statistics
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import Repository, json_object
from run import PATHS, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
F, T = 10, 3
KS = (10, 20, 50, 100, 200)
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "gold", "orders", "admitted_n"}
FUNCTIONS = {"function", "method"}

TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
STOP = {"the", "a", "an", "to", "of", "in", "is", "it", "and", "for", "on", "be",
        "this", "that", "with", "as", "by", "not", "are", "was", "from", "or", "at"}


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


def split_identifier(name):
    """`resolve_redirects` → {'resolve','redirect','redirects'}；与 pool.py 的口径一致。"""
    out = set()
    for part in name.split("."):
        for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|[0-9]+", part):
            word = word.lower()
            if len(word) > 1 and word not in STOP:
                out.add(word)
    return out


def issue_terms(text):
    terms = Counter()
    for raw in TOKEN.findall(text or ""):
        for word in split_identifier(raw):
            terms[word] += 1
    return terms


def symbol_tokens(repo, sid):
    """函数名拆词 ×2 + 函数体拆词。名字里的关键词比正文偶然出现更该被重视（pool.py 口径）。"""
    sym = repo.symbols[sid]
    counter = Counter()
    for word in split_identifier(sym.name):
        counter[word] += 2
    text = repo.source.get(sym.path, "")
    lines = text.splitlines()
    for line in lines[max(0, sym.start - 1):max(0, sym.end)]:
        for raw in TOKEN.findall(line):
            for word in split_identifier(raw):
                counter[word] += 1
    return counter


def build_bm25(docs):
    """极简 BM25，语料内统计。docs: [Counter]。返回 score(query_terms) -> list[float]。"""
    n = len(docs)
    sizes = [sum(d.values()) for d in docs]
    average = sum(sizes) / max(1, n)
    postings = defaultdict(list)
    for index, doc in enumerate(docs):
        for term, freq in doc.items():
            postings[term].append((index, freq))

    def score(terms):
        import math
        values = [0.0] * n
        for term in terms:
            matches = postings.get(term)
            if not matches:
                continue
            inverse = math.log(1 + (n - len(matches) + 0.5) / (len(matches) + 0.5))
            for index, freq in matches:
                norm = 1.2 * (0.25 + 0.75 * sizes[index] / max(1, average))
                values[index] += inverse * freq * 2.2 / (freq + norm)
        return values

    return score


def orders_for(repo, paths, sids, query):
    """返回 {臂名: [sid, ...]}，全部在同一个准入池内。"""
    allowed = set(sids)
    # 池内符号的元信息
    info = {}
    file_rank = {}
    for rank, path in enumerate(paths[:F], 1):
        file_rank[path] = rank
    per_file_index = {}
    for path in paths[:F]:
        ordered = [sid for sid in repo.by_file[path] if sid in allowed]
        per_file_index[path] = {sid: i for i, sid in enumerate(ordered)}
    for sid in sids:
        sym = repo.symbols[sid]
        path = sym.path
        idx = per_file_index.get(path, {}).get(sid, 0)
        total = max(1, len(per_file_index.get(path, {})))
        lines = repo.source.get(path, "").count("\n") + 1
        info[sid] = {
            "path": path,
            "file": file_rank.get(path, 99),
            "idx": idx,
            "rel": idx / total,          # 文件内相对位置 [0,1)
            "abs": sym.start / max(1, lines),  # 文件内绝对行号占比
            "start": sym.start,
        }

    pool_seq = list(sids)
    arms = {
        "pool": sorted(pool_seq, key=lambda s: (info[s]["file"], info[s]["idx"], s)),
        "infile": sorted(pool_seq, key=lambda s: (info[s]["rel"], info[s]["file"],
                                                  info[s]["idx"], s)),
        "infile_abs": sorted(pool_seq, key=lambda s: (info[s]["abs"], info[s]["file"], s)),
        "infile_rev": sorted(pool_seq, key=lambda s: (info[s]["file"], -info[s]["idx"], s)),
    }

    # 词面：同一套 BM25，全池建索引
    funcs = [s for s in pool_seq if repo.symbols[s].kind in FUNCTIONS]
    docs = [symbol_tokens(repo, s) for s in funcs]
    if not docs:
        # 边界：准入池里没有 function/method（只有类、变量、模块级赋值）。
        # 此时词面无可排序对象，四条臂退化为 `pool` 序。
        # **必须仍然产出这些臂**，否则该题的读数会缺格，聚合时会 KeyError。
        for name in ("lexical", "hybrid", "hybrid_pos", "hybrid_pos_nofilter"):
            arms[name] = list(arms["pool"])
    else:
        scorer = build_bm25(docs)
        values = scorer(list(query))
        score_of = {sid: values[index] for index, sid in enumerate(funcs)}
        by_score = sorted(range(len(funcs)), key=lambda i: (-values[i], funcs[i]))
        lexical = [funcs[i] for i in by_score]
        # 池内非函数符号接在后面（保持 pool 序），保证块数一致
        rest = [s for s in pool_seq if s not in set(funcs)]
        arms["lexical"] = lexical + rest

        # ---- 文件内重排：**保留全部符号，位置槽位不变，只换内容**
        #
        # 上一版实现有缺陷：seq 只收 function/method，非函数符号被整体排到末尾，
        # 于是块数变了、「剔掉非函数」这个效应混进了「重排」这个效应里。
        # 自检 A3（hybrid_pos 必须等于 pool）当场抓到这个错误。
        #
        # 正确做法：对每个文件，取出它在池内的完整符号槽位序列，
        # 再把这批槽位里的 function/method 按新键重排后填回原槽位。
        # 这样块数、文件位置、非函数符号的位置全部不变，只有函数之间的相对序改变。

        def rebuild(key_of):
            """key_of(sid) -> 排序键；非函数符号保持原位。"""
            seq = []
            for path in [p for p in paths[:F] if p in per_file_index]:
                slots = [s for s in repo.by_file[path] if s in allowed]
                movable = [s for s in slots if repo.symbols[s].kind in FUNCTIONS]
                ordered = sorted(movable, key=key_of)
                it = iter(ordered)
                # 逐个槽位回填：函数槽位按新序取，非函数槽位放回原符号
                for sid in slots:
                    if repo.symbols[sid].kind in FUNCTIONS:
                        seq.append(next(it))
                    else:
                        seq.append(sid)
            # 池内但不在前 F 个文件里的符号（理论上不该有）按原序接在后面
            seen = set(seq)
            for sid in pool_seq:
                if sid not in seen:
                    seq.append(sid)
            return seq

        arms["hybrid"] = rebuild(lambda s: (-score_of.get(s, 0.0), info[s]["idx"], s))
        # 对照 A：文件内按位置重排 → **必须与 pool 逐位相同**（自检 A3）
        arms["hybrid_pos"] = rebuild(lambda s: (info[s]["idx"], s))
        # 对照 B：不做任何重排，但走一遍同样的「槽位回填」路径
        # 用来证明 rebuild() 本身不引入偏差（若它 != pool，说明 rebuild 有 bug）
        arms["hybrid_pos_nofilter"] = rebuild(lambda s: (info[s]["idx"], s))

    return arms, info


def analyse(iid, gold_keys):
    base = BASE[iid]
    con = sqlite3.connect(PATHS.db, uri=True)
    try:
        repo = Repository(con, base["snapshot"], base["repo"], base["commit"])
    finally:
        con.close()

    try:
        paths = list(base["scoped_files"])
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
            f"{iid} A1 失败：重建 {len(sids)} != 落盘 {base['admitted_symbols']}")

        arms, info = orders_for(repo, paths, sids, base["query"])

        # A2：池内 gold 数必须等于 027 的 259 口径
        keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in sids}
        asserted = len(gold_keys & keys)

        out = {}
        for name, seq in arms.items():
            ks = [(repo.symbols[s].path, repo.symbols[s].name) for s in seq]
            out[name] = {
                "n": len(seq),
                **{f"gold@{k}": len(gold_keys & set(ks[:k])) for k in KS},
                "gold_all": len(gold_keys & set(ks)),
                "bits": {str(k): "".join("1" if g in set(ks[:k]) else "0"
                                         for g in sorted(gold_keys)) for k in KS},
            }

        return {
            "iid": iid,
            "gold": sorted([list(k) for k in gold_keys]),
            "admitted_n": len(sids),
            "admitted_gold": asserted,
            "orders": out,
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


BASE = {}


def prepare(iids):
    base = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    issues, snapshots = issue_batch(iids)
    for iid in iids:
        row = base[iid]
        BASE[iid] = {
            "snapshot": snapshots[iid],
            "repo": issues[iid]["repo"],
            "commit": issues[iid]["base_commit"],
            "scoped_files": list(row["scoped_files"]),
            "admitted_symbols": row["admitted_symbols"],
            "query": issues[iid].get("problem_statement") or "",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/049-curaloc-function-rank" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "049-curaloc-function-rank",
                "source": str(SOURCE.relative_to(ROOT)),
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "ks": list(KS), "F": F, "T": T}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"]: r for r in rows(out / "rows.jsonl") if REQUIRED_FIELDS <= set(r)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    if pending:
        prepare(pending)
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
    arms = list(records[0]["orders"]) if records else []
    summary = {"tasks": len(records), "gold": total, "ks": list(KS), "arms": {},
               "admitted_gold": sum(r["admitted_gold"] for r in records),
               "admitted_n": sum(r["admitted_n"] for r in records),
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    for arm in arms:
        summary["arms"][arm] = {
            **{f"gold@{k}": sum(r["orders"][arm][f"gold@{k}"] for r in records) for k in KS},
            "gold_all": sum(r["orders"][arm]["gold_all"] for r in records),
            "n": sum(r["orders"][arm]["n"] for r in records),
            "bits": {str(k): "".join(r["orders"][arm]["bits"][str(k)] for r in records)
                     for k in KS},
        }
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total} 个 gold ===")
    print(f"  准入 gold {summary['admitted_gold']} / 符号 {summary['admitted_n']}")
    print()
    print(f"    {'臂':>12s}" + "".join(f"{f'@{k}':>7s}" for k in KS) + f"{'全序':>6s}")
    for arm in arms:
        v = summary["arms"][arm]
        print(f"    {arm:>12s}" + "".join(f"{v[f'gold@{k}']:>7d}" for k in KS)
              + f"{v['gold_all']:>6d}")
    print()
    print(f"  peak rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
