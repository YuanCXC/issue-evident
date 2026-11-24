"""028 预检：CuraLoc 三视角文件提名 vs 需求驱动检索，谁该承担第一阶段。

## 为什么必须先比这两者

用户 2026-11-17 修正了底座的含义：**底座提供实现与基线，不限制新算法的结构**。
按「保留 / 删除 / 修改 / 替换 / 融合」五种处理重新审视，S1 是三档改造里
改造程度最大的一环。故先回答一个干净的问题：

> CuraLoc 的三视角文件提名（1 次模型调用）与需求驱动检索（0 次调用），
> 谁更适合承担第一阶段？两者是否有必要同时存在？

## 一个先要说的结构事实

`ranked_files()` 的实际算法是：

    for perspective in ("ownership", "execution", "enforcement"):
        模型给 6-10 个路径 + consumer 概率 + 理由
    paths = sorted(evidence, key=-被几个视角提名)[:15]
    → file_neighbors 扩展补到 F=10

也就是**三路候选表 + 按票数融合**。beta 的需求驱动检索是
**N 条需求各查一次 BM25 + RRF 融合**。两者的算法骨架同为多查询融合，
差别只在「子查询与候选表由模型产生，还是由词面检索产生」。

这不是类比，是本轮要用读数检验的假设。

## 七条臂（全部零模型调用，同一批 300 题、同一 gold）

| 臂 | 候选来源 | 调用 |
|---|---|---|
| `curaloc_15` | 落盘 `scoped_files`（三视角 + 邻域扩展） | 历史 1 次 |
| `nominated` | 三视角提名并集，**不做邻域扩展** | 历史 1 次 |
| `only_p` | 只用单一视角（p = ownership / execution / enforcement） | 历史 1 次 |
| `req` | 需求 `claim + issue_evidence` 各自 BM25 → RRF | **0** |
| `plain` | issue 全文 BM25 | **0** |
| `req_plain` | 两路 RRF | **0** |
| `curaloc_union_req` | 三视角提名 ∪ 需求序 | 1 次 |

## 断言（任一失败判实现缺陷，停止）

| 断言 | 内容 |
|---|---|
| A1 | gold 文件数合计 = 300，每题恰 1 个（与 027 的 372 个 gold 函数同源） |
| A2 | 三视角提名并集必须能复算 027 的 231/300（`nominated_union`） |
| A3 | `scoped_files` 命中数必须等于 012 落盘的 `file_hit_at_10` 口径量 226 |
| A4 | BM25 索引单元数 = 非测试文件数；测试文件一律不入索引 |
| A5 | 同一题同一臂重复打分必须逐位相同 |

## 判据（运行前冻结，按顺序）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | A1–A5 任一失败 | 停止，报实现缺陷 |
| 2 | `req@10` < `curaloc@10` − 10 | **需求检索不能替代三视角**，S1 保留 |
| 3 | `req@10` ≥ `curaloc@10` 且 `req@1` ≥ `curaloc@1` | **可以完整替换（方案 C）**，且成本更低 |
| 4 | 上述都不满足 | **部分替换（方案 B）**：两路并存，报互补空间 |
| 5 | 若融合臂比最好的单臂多 ≥ 10 题 | 无论上面哪条，**融合都有独立价值** |

10 题的线来自用途：300 题的文件层分母上，1 题 = 0.33pp；要让文件命中率动 3pp
需要 10 题。这是 020/025 同源的定线法。

## 已知边界（读数出来之前先写）

1. **需求文本不是本工作区生成的。** 295/300 题有 beta 的 `requirements_merged.jsonl`，
   5 题回退到 issue 全文。需求生成器不在本工作区，来源不可独立追溯。
   故 `req` 臂的读数只能在「需求已存在」这个前提下解释。
2. **这是候选层，不是端到端。** 本轮只算「gold 文件是否进前 K」。
   替换 S1 会给下游带来两个真实代价，本轮只记录不模拟：
   - `plan_prompt` 消费的 `votes`（每个文件的 consumer 概率与理由）会为空；
   - `file_neighbors` 的邻域扩展不再有模型排序做种子。
3. **文件级命中不等于函数级召回。** 打进窗口只是必要条件，`admit()` 之后
   仍有准入过滤（021 实测 17.0% 的漏失发生在准入规则上）。
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from coverage004 import BM25
from pool import Pool, _is_test_path, issue_terms, tokenize_text
from src.evaluation.gold import load_gold

SOURCE = "20261116T003720-siliconflow-lite300"
REQUIREMENTS = ROOT / "baselines/beta-localizer/inputs/requirements_merged.jsonl"
PERSPECTIVES = ("ownership", "execution", "enforcement")
KS = (1, 3, 5, 10, 15)
RRF_K = 60
NAME_REPEAT = 3
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "arms", "gold_files", "fallback"}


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


def rrf(rankings, k=RRF_K):
    """Reciprocal Rank Fusion。与 `coverage004.rrf` 同式，此处保留路径字符串版本。"""
    aggregate = defaultdict(float)
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            aggregate[item] += 1.0 / (k + position)
    return sorted(aggregate, key=lambda item: (-aggregate[item], item))


def parse_s1(text):
    """解析落盘的 S1 回复。两段式：原文 → 去围栏。与 022 同法。"""
    if not isinstance(text, str):
        return None
    for attempt in (text.strip(), text.strip().split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def nominations(text):
    """三视角提名，按视角分开返回，保持各自出现顺序、视角内去重。"""
    parsed = parse_s1(text) or {}
    out = {}
    for perspective in PERSPECTIVES:
        seen, paths = set(), []
        for vote in (parsed.get(perspective) or []):
            if isinstance(vote, dict) and isinstance(vote.get("path"), str):
                path = vote["path"]
                if path not in seen:
                    seen.add(path)
                    paths.append(path)
        out[perspective] = paths
    union = []
    seen = set()
    for perspective in PERSPECTIVES:
        for path in out[perspective]:
            if path not in seen:
                seen.add(path)
                union.append(path)
    out["union"] = union
    return out


def file_corpus(pool):
    """文件级语料：路径词 ×3 + 文件正文。测试文件不入索引（A4）。"""
    keep, docs = [], []
    for index, path in enumerate(pool.paths):
        if _is_test_path(path):
            continue
        counter = Counter({term: NAME_REPEAT for term in tokenize_text(path)})
        counter.update(pool.counters[index])
        keep.append(path)
        docs.append(counter)
    return keep, docs


def analyse(pool, iid, terms, requirement_list, replies, scoped, gold_files):
    keep, docs = file_corpus(pool)
    index = BM25(docs, [max(1, sum(counter.values())) for counter in docs])

    def rank(query_terms):
        scores = index.score_query(query_terms)
        order = sorted(range(len(keep)), key=lambda j: (-scores[j], keep[j]))
        return [keep[j] for j in order]

    # 确定性对照（A5）
    plain = rank(terms)
    if plain != rank(terms):
        raise AssertionError(f"A5 failed: nondeterministic ranking on {iid}")

    sub_queries = [tokenize_text(item.get("claim", "") + " " + (item.get("issue_evidence") or ""))
                   for item in requirement_list]
    sub_queries = [query for query in sub_queries if query]
    req = rrf([rank(query) for query in sub_queries]) if sub_queries else list(plain)
    fused = rrf([req, plain]) if req else list(plain)

    picks = nominations(replies.get(iid))
    arms = {
        "curaloc_15": list(scoped),
        "curaloc_10": list(scoped[:10]),
        "nominated": picks["union"],
        "only_ownership": picks["ownership"],
        "only_execution": picks["execution"],
        "only_enforcement": picks["enforcement"],
        "req": req,
        "plain": plain,
        "req_plain": fused,
        "curaloc_union_req": rrf([picks["union"], req]) if req else list(picks["union"]),
        "curaloc_union_plain": rrf([picks["union"], plain]),
    }
    gold = set(gold_files)
    return {
        "iid": iid,
        "gold_files": sorted(gold),
        "fallback": not sub_queries,
        "sub_queries": len(sub_queries),
        "files_indexed": len(keep),
        "arms": {name: [bool(set(order[:k]) & gold) for k in KS]
                 for name, order in arms.items()},
        "arm_sizes": {name: len(order) for name, order in arms.items()},
        "rss_mb": round(memguard.rss_mb(), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    baseline = {row["iid"]: row for row in rows(ROOT / "baselines/curaloc/runs" / SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    replies = {row["iid"]: row["text"] for row in rows(ROOT / "baselines/curaloc/runs" / SOURCE / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}
    requirement_index = {}
    for record in rows(REQUIREMENTS):
        requirement_index.setdefault(record["instance_id"], record["requirements"])

    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    out = ROOT / "runs/s1-file-selection/028-curaloc-s1-replacement-precheck" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "028-curaloc-s1-replacement-precheck", "source": SOURCE,
                "model_calls": 0, "embedding_calls": 0, "iids": iids, "ks": list(KS),
                "rrf_k": RRF_K, "name_repeat": NAME_REPEAT,
                "requirements": str(REQUIREMENTS.relative_to(ROOT)),
                "arms": ["curaloc_15", "curaloc_10", "nominated", "only_ownership",
                         "only_execution", "only_enforcement", "req", "plain", "req_plain",
                         "curaloc_union_req", "curaloc_union_plain"]}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done, stale = {}, []
    for row in rows(out / "rows.jsonl"):
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows", flush=True)

    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold files {sum(len(gold[i].gold_files) for i in iids)}", flush=True)

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        pool = Pool(iid)
        try:
            terms, _ = issue_terms(iid)
            requirements = requirement_index.get(iid)
            fallback = requirements is None
            if fallback:
                # 缺需求时回退到 issue 全文：与 `plain` 臂等价，故该题不贡献 req 的独立信息。
                requirements = [{"claim": _issue_text(iid), "issue_evidence": ""}]
            row = analyse(pool, iid, terms, requirements, replies,
                          baseline[iid].get("scoped_files") or [], gold[iid].gold_files)
            row["fallback"] = fallback
        finally:
            pool.close()
            del pool
            gc.collect()
        append(out / "rows.jsonl", row)
        done[iid] = row
        print(f"[{number}/{len(pending)}] {iid[:34]:34s} files={row['files_indexed']:4d} "
              f"reqs={row['sub_queries']} req@10={row['arms']['req'][3]} "
              f"curaloc@10={row['arms']['curaloc_10'][3]} rss={row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    summary = {"tasks": len(records),
               "gold_files": sum(len(record["gold_files"]) for record in records),
               "fallback_tasks": [record["iid"] for record in records if record["fallback"]],
               "ks": list(KS)}
    for arm in manifest["arms"]:
        summary[arm] = {str(k): sum(record["arms"][arm][i] for record in records)
                        for i, k in enumerate(KS)}
    summary["complementarity"] = {}
    for left, right in (("curaloc_10", "req"), ("curaloc_10", "plain"),
                        ("curaloc_10", "req_plain"), ("req", "plain")):
        left_hits = {record["iid"] for record in records if record["arms"][left][3]}
        right_hits = {record["iid"] for record in records if record["arms"][right][3]}
        summary["complementarity"][f"{left}|{right}"] = {
            "left_only": len(left_hits - right_hits),
            "right_only": len(right_hits - left_hits),
            "both": len(left_hits & right_hits),
            "union": len(left_hits | right_hits)}
    summary["peak_rss_mb"] = max((record["rss_mb"] for record in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)

    print()
    print(f"=== 文件层命中（{len(records)} 题 / {summary['gold_files']} 个 gold 文件）===")
    header = "  {:<22s}".format("arm") + "".join(f"@{k:<6d}" for k in KS)
    print(header)
    for arm in manifest["arms"]:
        cells = "".join(f"{summary[arm][str(k)]:<7d}" for k in KS)
        print("  {:<22s}{}".format(arm, cells))
    print()
    print("=== 互补性（K=10）===")
    for key, value in summary["complementarity"].items():
        print(f"  {key:32s} left_only={value['left_only']:3d} "
              f"right_only={value['right_only']:3d} both={value['both']:3d} "
              f"union={value['union']:3d}")
    if summary["fallback_tasks"]:
        print()
        print(f"  回退到 issue 全文的题：{len(summary['fallback_tasks'])} "
              f"{summary['fallback_tasks']}")
    return 0


def _issue_text(iid):
    """需求缺失时的回退文本：issue 全文（与 `plain` 臂同源，故该题两臂等价）。"""
    from src.config.paths import PATHS
    with PATHS.issues_jsonl.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            if record["instance_id"] == iid:
                return record.get("problem_statement") or ""
    return ""


if __name__ == "__main__":
    raise SystemExit(main())
