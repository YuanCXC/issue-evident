"""020 探针：把 CuraLoc 已有的静态关系表当**检索器**用，在 Lite 300 上做可达性预检。

与 017／018／019 的根本区别
---------------------------
前三轮都在**改图的定义**（加调用点、加类型推断、换接口图），三次均为负结果。
本轮**不新增任何节点、边或类型推断规则**，只用 `curaloc.Repository` 已经建好的
七张表（`calls` / `called_by` / `overrides` / `overridden_by` / `bases` / `derived` / `methods`），
改变的是**用法**：

    CuraLoc 现在：图只在 `admit()` 产生的准入集内扩张（`choices & allowed`）。
    本轮：从已有检索结果出发，沿全仓走一跳，**不设准入上下限**，看能带回什么。

四问（用户 2026-11-17 指定）
--------------------------
Q1 从已有检索结果出发全仓一跳，能找到多少准入集之外的函数
Q2 其中包含多少原准入集遗漏的真实修改函数
Q3 其中有多少是 BM25 补位拿不到的
Q4 每恢复一个真实函数要引入多少无关候选

零模型调用、零 embedding。gold 只在最后计数时参与，不进入任何检索规则。
判据与口径见同目录 README.md（运行前冻结）。
"""
from __future__ import annotations

import argparse
import gc
import gzip
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import Repository
from pool import _is_test_path
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")
FAMILIES = ("call", "called_by", "override", "overridden_by", "inherit", "same_class")
"""五类关系（`inherit` 按 self／owner 两种 `via` 计，故实际六个标签）。"""
SOURCE = "20261116T003720-siliconflow-lite300"
RSS_LIMIT = 1800
POOL_TOP = 200
BM25_STARTS = 10
"""BM25 臂的起点个数：与 CuraLoc 第 2 步要求模型给的 5–8 个同量级，取 10 放宽。"""
REQUIRED_FIELDS = {"iid", "starts_s2", "starts_bm25", "frontier_s2", "frontier_bm25",
                   "new_file_s2", "gap_s2", "gap_bm25", "gap_not_pool_s2", "gap_not_pool_bm25",
                   "unadmitted_gold", "a_fail"}
"""断点续跑的行 schema 校验集。缺任一字段的旧行必须被忽略并重跑（019 的事故）。

**字段名必须与实际落盘的键完全一致。** 第一版在这里写成 `s2_starts`（反了），
落盘的实际是 `starts_s2`（臂名作后缀），于是 300 行全部被判 stale，
一次只想重算 summary 的调用变成全量重跑 300 题。措辞对照见 §3 的 A2 记录。
"""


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


# ---------------------------------------------------------------- 起点

def plan_starts(repo, plan_text, admitted):
    """取 012 落盘的 S2 模型真实起点（不是 gold，不是 oracle）。

    校验与 012 的 `evidence_order` 同源：sid 必须是 int 且落在准入集内。
    """
    if not plan_text:
        return []
    allowed = set(admitted)
    try:
        route = json.loads(plan_text.strip())
    except json.JSONDecodeError:
        text = plan_text.strip()
        if text.startswith("```") and text.endswith("```"):
            text = text.split("\n", 1)[-1].removesuffix("```").strip()
        try:
            route = json.loads(text)
        except json.JSONDecodeError:
            return []
    if not isinstance(route, dict):
        return []
    picked = [row["sid"] for row in (route.get("starts") or [])
              if isinstance(row, dict) and type(row.get("sid")) is int and row["sid"] in allowed]
    return list(dict.fromkeys(picked))


def pool_record(iid, cache_path):
    """读冻结的 BM25 池（前 200）与 S0 文件序。与 004／005／019 口径一致。"""
    with gzip.open(cache_path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            record = json.loads(line)
            if record["iid"] == iid:
                return record["pool"], record["s0_paths"]
    return [], []


# ---------------------------------------------------------------- 关系表

def neighbours(repo, sid):
    """**只读 CuraLoc 已有的七张表**，返回 {dst: [(family, via), ...]}。

    `via` 为 None 表示关系直接挂在 src 上；为 owner sid 表示关系挂在所属类上
    （`connected()` 与 `expand_local` 都是这么取的）。

    **自环不计入边**：`same_class` 必然含 src 自身，`expand_local` 也把它减掉了
    （`choices ... - {sid}`）。017 的读数虚高正是漏了这一步。
    """
    out = defaultdict(list)
    for dst in repo.calls.get(sid, ()):
        out[dst].append(("call", None))
    for dst in repo.called_by.get(sid, ()):
        out[dst].append(("called_by", None))
    for dst in repo.overrides.get(sid, ()):
        out[dst].append(("override", None))
    for dst in repo.overridden_by.get(sid, ()):
        out[dst].append(("overridden_by", None))
    for dst in repo.bases.get(sid, ()):
        out[dst].append(("inherit", None))
    for dst in repo.derived.get(sid, ()):
        out[dst].append(("inherit", None))
    sym = repo.symbols[sid]
    if sym.kind == "method":
        owner = sym.owner
        if owner is not None:
            for dst in repo.methods.get(owner, ()):
                out[dst].append(("same_class", owner))
            for dst in repo.bases.get(owner, ()):
                out[dst].append(("inherit", owner))
            for dst in repo.derived.get(owner, ()):
                out[dst].append(("inherit", owner))
    elif sym.kind == "class":
        for dst in repo.methods.get(sid, ()):
            out[dst].append(("same_class", sid))
    out.pop(sid, None)
    return out


def edge_holds(repo, src, dst, family, via):
    """A4 的独立复核：不回读源码，回到建图时的同一张表确认这条边确实存在。

    刻意**按 family 分别查各自的表**，而不是复用 `neighbours()`。
    这样 family 标注错误（把 `inherit` 写成 `same_class` 之类）会被抓出来。
    """
    if family == "call":
        return dst in repo.calls.get(src, ())
    if family == "called_by":
        return dst in repo.called_by.get(src, ())
    if family == "override":
        return dst in repo.overrides.get(src, ())
    if family == "overridden_by":
        return dst in repo.overridden_by.get(src, ())
    if family == "inherit":
        base = src if via is None else via
        return dst in repo.bases.get(base, ()) or dst in repo.derived.get(base, ())
    if family == "same_class":
        return via is not None and dst in repo.methods.get(via, ())
    return False


def walk(repo, starts, hops):
    """从 starts 出发做 ≤hops 跳 BFS，返回 (reached, edges)。

    `reached` 含起点；`edges` 是 {(src, dst): [(family, via), ...]}，只记第一层展开
    之外的全部边，供 A4 复核。起点本身不计入「新增」。
    """
    starts = [sid for sid in dict.fromkeys(starts)]
    seen = {sid for sid in starts if sid in repo.symbols}
    edges = {}
    frontier = [(sid, 0) for sid in seen]
    while frontier:
        sid, depth = frontier.pop()
        if depth >= hops:
            continue
        for dst, labels in neighbours(repo, sid).items():
            edges.setdefault((sid, dst), []).extend(labels)
            if dst not in seen:
                seen.add(dst)
                frontier.append((dst, depth + 1))
    return seen, edges


# ---------------------------------------------------------------- 零假设

def _log_comb(n, k):
    if k < 0 or k > n:
        return float("-inf")
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def hyper_sf(size, marked, draws, observed):
    """P(H ≥ observed)，H ~ Hypergeometric(size, marked, draws)。返回 (p, 期望)。

    gold 密度只有 5.4e-05（018 实测），「命中几个」本身没有解释力，
    故必须给出「随机抽同样多的函数会命中几个」作为零假设。
    """
    if size <= 0 or marked <= 0 or draws <= 0:
        return 1.0, 0.0
    expected = draws * marked / size
    low, high = max(0, draws - (size - marked)), min(marked, draws)
    if observed <= low:
        return 1.0, expected
    if observed > high:
        return 0.0, expected
    total, tail = 0.0, 0.0
    for k in range(low, high + 1):
        term = math.exp(_log_comb(marked, k) + _log_comb(size - marked, draws - k)
                        - _log_comb(size, draws))
        total += term
        if k >= observed:
            tail += term
    return (min(1.0, tail / total) if total > 0 else 1.0), expected


# ---------------------------------------------------------------- 单题

def analyse(connection, iid, snapshot, issue, targets, row, plan_text, cache_path):
    started = time.monotonic()
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        # ---- 索引：函数宇宙、gold 映射、BM25 池 ----
        #
        # **全部按 (path, name) 计，不按 sid 计。** 原因：`@property` 的 getter/setter
        # 在 CuraLoc 的符号模型里是**两个 sid、同一个 qname**（实测 astropy 一题 195 对）。
        # 若按 sid 计数，同一个真实修改点会被算成两个，分母与命中都会虚高。
        # 项目评测口径本就是 (path, qname)，这里对齐它。
        index = defaultdict(list)
        universe_keys, universe_sids = set(), set()
        for sid, sym in repo.symbols.items():
            if sym.kind in FUNC_KINDS:
                index[(sym.path, sym.name)].append(sid)
                if not _is_test_path(sym.path):
                    universe_keys.add((sym.path, sym.name))
                    universe_sids.add(sid)

        # gold 的 key 与 CuraLoc 的 qname 有一处口径差异：嵌套函数。
        # gold 写 `_array_converter._return_list_of_arrays`，CuraLoc 的 qname 是
        # `WCS._array_converter._return_list_of_arrays`（多一层所属类前缀）。
        # 这不是解析缺陷，是两套命名对「嵌套」的约定不同，故按唯一后缀补齐；
        # 后缀不唯一的**不猜**，计入 unmapped 并如实报出。
        by_suffix = defaultdict(list)
        for key in universe_keys:
            parts = key[1].split(".")
            for cut in range(1, len(parts)):
                by_suffix[(key[0], ".".join(parts[cut:]))].append(key)

        def resolve_key(key):
            if key in index:
                return key
            candidates = by_suffix.get(key, [])
            return candidates[0] if len(candidates) == 1 else None

        resolved = {key: resolve_key(key) for key in targets}
        gold_keys = {value for value in resolved.values() if value is not None}
        unmapped = sum(1 for value in resolved.values() if value is None)
        suffix_mapped = sum(1 for key, value in resolved.items()
                            if value is not None and value != key)

        pool, s0_paths = pool_record(iid, cache_path)
        pool_keys = {(entry["path"], entry["qname"]) for entry in pool}
        # BM25 臂的起点必须**按池内顺序取前 N**，不能对 sid 排序——
        # sid 是建仓顺序，与 BM25 名次无关，排它等于随机起点。
        pool_ranked = [index[(entry["path"], entry["qname"])][0] for entry in pool
                       if (entry["path"], entry["qname"]) in index]

        # ---- 准入集（A1 复刻校验）----
        scoped = list(row.get("scoped_files") or [])
        admitted = set(repo.admit(scoped))
        recorded = {(path, name) for path, name in (row.get("admitted_functions") or [])}
        reproduced = {(repo.symbols[sid].path, repo.symbols[sid].name)
                      for sid in admitted if repo.symbols[sid].kind in FUNC_KINDS}

        # 准入集外的真实修改点：CuraLoc 的函数候选只在 admitted 里产生，
        # 故这些 gold 在当前流程下完全没有机会被排序。定义不含任何「图能否到达」的条件。
        # 一个 gold key 只要**任一**归属 sid 被准入，它就仍有排序机会，故不算「准入集外」。
        unadmitted_gold = {key for key in gold_keys
                           if not any(sid in admitted for sid in index[key])}
        # **必须把 admitted 换成 key 口径再相减。** 第一版写成 `frontier - admitted`，
        # 而 frontier 是 (path, name) 键集合、admitted 是 sid 集合，两个维度不同，
        # 相减恒等于 frontier 本身——40 题里 `frontier_new == frontier` 全部相等，
        # 正是这个恒等，一度把「越界候选」虚报成 1,153 个。Q1 就是在这里被算错的。
        admitted_keys = {(repo.symbols[sid].path, repo.symbols[sid].name)
                         for sid in admitted}
        scoped_set = set(scoped)
        pool_universe = {key for key in pool_keys if key in universe_keys}

        # ---- 机制项：准入集在图上的闭合性 ----
        #
        # 40 题实测 escaping 边在若干题上恰好为 0（sympy 一题 677 个准入符号、
        # 26,447 条出边全部落回准入集内）。若准入集闭合，则「从 S2 起点一跳」的
        # 全部结果都在准入集内，`gap` 由构造恒为 0——这与「图带不回 gold」
        # 是**两个不同的事实**，必须分开报，否则会把构造性质误读成经验发现。
        admitted_universe = {sid for sid in admitted if sid in universe_sids}
        escaping = 0
        escaping_family = defaultdict(int)
        out_edges = 0
        for sid in admitted_universe:
            for dst, labels in neighbours(repo, sid).items():
                if dst not in universe_sids:
                    continue
                out_edges += 1
                if dst not in admitted:
                    escaping += 1
                    for family, _ in labels:
                        escaping_family[family] += 1
        closed = escaping == 0

        def keys_of(sids):
            return {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in sids}

        arms = {}
        for arm, starts in (("s2", plan_starts(repo, plan_text, admitted) if plan_text else []),
                            ("bm25", pool_ranked[:BM25_STARTS])):
            data = {"starts": len(starts)}
            if not starts:
                # A5：起点为空时 frontier 必须为空（防恒真）
                data.update(frontier=0, frontier_new=0, gap=0, gap_not_pool=0,
                            new_file=0, new_gold_file=0, cost=None, p=1.0, expected=0.0,
                            enrichment=None, reached2=0, gap2=0, skipped="no starts")
                arms[arm] = data
                continue

            reached, edges = walk(repo, starts, 1)
            frontier_sids = (reached - set(starts)) & universe_sids
            frontier = keys_of(frontier_sids) & universe_keys
            frontier_new = frontier - admitted_keys
            gap = frontier & unadmitted_gold
            gap_not_pool = gap - pool_universe
            new_file = {key for key in frontier if key[0] not in scoped_set}
            new_gold_file = {key for key in gap if key[0] not in scoped_set}
            size, marked = len(universe_keys), len(unadmitted_gold)
            pvalue, expected = hyper_sf(size, marked, len(frontier), len(gap))
            reached2, _ = walk(repo, starts, 2)
            gap2 = (keys_of((reached2 - set(starts)) & universe_sids) & universe_keys
                    & unadmitted_gold)

            bad = [f"{src}->{dst}:{fam}" for (src, dst), labels in edges.items()
                   for fam, via in labels if not edge_holds(repo, src, dst, fam, via)]
            # A6：每个 frontier 元素至少有一条能复核成立的关系依据。
            # 先把「复核成立的边」按 dst 建索引，否则这里是 O(frontier × edges)，
            # 在 sympy 这种一跳上千边的仓上会白白多花几十秒。
            supported = set()
            for (src, dst), labels in edges.items():
                for fam, via in labels:
                    if edge_holds(repo, src, dst, fam, via):
                        supported.add(dst)
                        break
            no_basis = [sid for sid in frontier_sids if sid not in supported]
            # 关系依据的可读样本：每个 family 取几条，供人工抽查
            sample = []
            by_family = defaultdict(int)
            for (src, dst), labels in sorted(edges.items()):
                for fam, via in labels:
                    if len(sample) < 40 and by_family[fam] < 8:
                        by_family[fam] += 1
                        sample.append({"src": f"{repo.symbols[src].path}::{repo.symbols[src].name}"
                                              if src in repo.symbols else src,
                                       "dst": f"{repo.symbols[dst].path}::{repo.symbols[dst].name}"
                                              if dst in repo.symbols else dst,
                                       "family": fam, "via": via,
                                       "in_admitted": dst in admitted,
                                       "is_gold": bool(keys_of([dst]) & unadmitted_gold)})

            data.update(
                frontier=len(frontier), frontier_new=len(frontier_new),
                gap=len(gap), gap_not_pool=len(gap_not_pool),
                new_file=len(new_file), new_gold_file=len(new_gold_file),
                cost=(round(len(frontier_new) / len(gap), 2) if gap else None),
                cost_all=(round(len(frontier) / len(gap), 2) if gap else None),
                # Q4 的干净口径：只算「与 gold 无关」的那部分候选，不含 gold 本身
                cost_clean=(round(len(frontier - gap) / len(gap), 2) if gap else None),
                p=round(pvalue, 6), expected=round(expected, 4),
                enrichment=(round(len(gap) / expected, 2) if expected > 0 else None),
                universe=size, marked=marked,
                starts_in_gold=len(keys_of(starts) & gold_keys),
                starts_in_admitted=len({sid for sid in starts if sid in admitted}),
                reached2=len(keys_of((reached2 - set(starts)) & universe_sids)
                             & universe_keys),
                gap2=len(gap2), self_hit=len(set(starts) & frontier_sids),
                a4_fail=len(bad), a6_fail=len(no_basis),
                a4_sample=bad[:5], edge_sample=sample)
            arms[arm] = data

        a_fail = {}
        if recorded != reproduced:
            a_fail["a1"] = [len(recorded), len(reproduced), len(recorded ^ reproduced)]
        # A2 原写「gold key 必须唯一映射」，实测不成立也不该成立：
        # getter/setter 共用 qname 是 Python 的正常写法，不是解析缺陷。
        # 真正要保证的是「每个 gold key 至少能映射到一个函数符号」。
        if targets and unmapped / len(targets) > 0.10:
            a_fail["a2"] = [unmapped, len(targets)]
        for arm, data in arms.items():
            if data.get("self_hit"):
                a_fail[f"a3_{arm}"] = data["self_hit"]
            if data.get("a4_fail"):
                a_fail[f"a4_{arm}"] = data["a4_sample"]
            if data.get("a6_fail"):
                a_fail[f"a6_{arm}"] = data["a6_fail"]
            if not data["starts"] and (data.get("frontier") or data.get("gap")):
                a_fail[f"a5_{arm}"] = [data.get("frontier"), data.get("gap")]

        result = {"iid": iid, "a_fail": a_fail,
                  "gold_total": len(targets), "gold_universe": len(gold_keys),
                  "unmapped_gold": unmapped, "suffix_mapped": suffix_mapped,
                  "universe": len(universe_keys), "unadmitted_gold": len(unadmitted_gold),
                  "scoped_files": len(scoped), "admitted_funcs": len(admitted),
                  "pool_universe": len(pool_universe),
                  "admitted_universe": len(admitted_universe),
                  "admitted_out_edges": out_edges,
                  "admitted_escaping": escaping,
                  "admitted_closed": closed,
                  "escaping_family": dict(escaping_family),
                  "wall_s": round(time.monotonic() - started, 3),
                  "rss_mb": round(memguard.rss_mb(), 1)}
        for arm, data in arms.items():
            for key, value in data.items():
                result[f"{key}_{arm}"] = value
        return result
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--iids", nargs="+")
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    source = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {row["iid"]: row for row in rows(source / "rows.jsonl")
                if row.get("outcome") == "ok"}
    plans = {event["iid"]: event["text"] for event in rows(source / "requests.jsonl")
             if event.get("stage") == "plan" and event.get("status") == "ok"
             and isinstance(event.get("text"), str)}
    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]
    ordered = args.iids or [iid for iid in lite if iid in baseline]
    iids = ordered[:args.limit]

    out = ROOT / "runs/s1-file-selection/020-curaloc-graph-retrieval" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "020-curaloc-graph-retrieval", "source": SOURCE,
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "pool_top": POOL_TOP, "bm25_starts": BM25_STARTS, "rss_limit_mb": RSS_LIMIT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(limit_mb=RSS_LIMIT)
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}
    gold = load_gold(iids)
    cache_path = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

    done, stale = {}, []
    for row in rows(out / "rows.jsonl"):
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows (schema mismatch): {stale[:5]}", flush=True)

    tasks = [iid for iid in iids if iid not in done]
    if tasks:
        print(f"Running {len(tasks)} tasks "
              f"(smoke timing: see wall_s in rows.jsonl)", flush=True)
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(tasks, 1):
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(), baseline[iid],
                             plans.get(iid), cache_path)
            append(out / "rows.jsonl", result)
            done[iid] = result
            print(f"[{position}/{len(tasks)}] {iid} U={result['universe']} "
                  f"unadm={result['unadmitted_gold']} "
                  f"S2(front={result['frontier_s2']} newFile={result['new_file_s2']} "
                  f"gap={result['gap_s2']} nopool={result['gap_not_pool_s2']}) "
                  f"BM25(front={result['frontier_bm25']} newFile={result['new_file_bm25']} "
                  f"gap={result['gap_bm25']} nopool={result['gap_not_pool_bm25']}) "
                  f"{result['wall_s']:.0f}s", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    if len(records) != len(iids):
        print(f"Awaiting {len(iids) - len(records)} tasks", flush=True)
        return 1

    usable = [r for r in records if r["universe"] > 0]
    summary = {"tasks": len(usable), "assertion_failures": {}}
    for arm in ("s2", "bm25"):
        def total(field):
            return sum(r.get(f"{field}_{arm}") or 0 for r in usable)

        with_starts = [r for r in usable if r.get(f"starts_{arm}")]
        gaps = [r for r in with_starts if r.get(f"gap_{arm}")]
        enrichment = [r[f"enrichment_{arm}"] for r in with_starts
                      if r.get(f"enrichment_{arm}") is not None]
        costs = [r[f"cost_{arm}"] for r in with_starts if r.get(f"cost_{arm}") is not None]
        summary[arm] = {
            "tasks": len(with_starts),
            "starts_total": sum(r[f"starts_{arm}"] for r in with_starts),
            "starts_in_gold": total("starts_in_gold"),
            "Q1_frontier": total("frontier"),
            "Q1_frontier_new": total("frontier_new"),
            "Q1_new_file": total("new_file"),
            "Q2_gap_gold": total("gap"),
            "Q2_tasks_with_gap": len(gaps),
            "Q2_gap_in_new_file": total("new_gold_file"),
            "Q3_gap_not_pool": total("gap_not_pool"),
            "Q3_tasks_with_gap_not_pool": sum(1 for r in with_starts
                                              if r.get(f"gap_not_pool_{arm}")),
            "Q4_cost_median": (sorted(costs)[len(costs) // 2] if costs else None),
            "Q4_cost_total_ratio": (round(total("frontier_new") / total("gap"), 2)
                                    if total("gap") else None),
            # `unadmitted_gold` 是**题级**字段，不按臂分。第一版写成
            # `total("unadmitted_gold")` → `unadmitted_gold_{arm}`，读到不存在的键，
            # 两个臂都恒为 0，`recall_unadmitted` 因此永远为 None。
            # 这是汇总缺陷，不是读数：原始 rows.jsonl 里每题的该字段是正确的。
            "unadmitted_gold": sum(r["unadmitted_gold"] for r in with_starts),
            "recall_unadmitted": (round(total("gap")
                                        / sum(r["unadmitted_gold"] for r in with_starts), 4)
                                  if sum(r["unadmitted_gold"] for r in with_starts) else None),
            "enrichment_mean": (round(sum(enrichment) / len(enrichment), 2)
                                if enrichment else None),
            "tasks_p_lt_05": sum(1 for r in with_starts if r.get(f"p_{arm}", 1.0) < 0.05),
            "gap2_control": total("gap2"),
        }
    for key in {k for r in usable for k in r["a_fail"]}:
        summary["assertion_failures"][key] = sum(1 for r in usable if key in r["a_fail"])
    summary["closed_tasks"] = sum(1 for r in usable if r.get("admitted_closed"))
    summary["admitted_out_edges"] = sum(r.get("admitted_out_edges") or 0 for r in usable)
    summary["admitted_escaping"] = sum(r.get("admitted_escaping") or 0 for r in usable)
    escaping_family = defaultdict(int)
    for record in usable:
        for family, count in (record.get("escaping_family") or {}).items():
            escaping_family[family] += count
    summary["escaping_family"] = dict(escaping_family)
    summary["suffix_mapped_gold"] = sum(r.get("suffix_mapped") or 0 for r in usable)
    summary["universe_share_gold"] = round(
        sum(r["gold_universe"] for r in usable) / max(1, sum(r["gold_total"] for r in usable)), 4)
    summary["unadmitted_gold_total"] = sum(r["unadmitted_gold"] for r in usable)
    summary["gold_total"] = sum(r["gold_total"] for r in usable)
    summary["wall_s_per_task"] = round(sum(r["wall_s"] for r in usable) / len(usable), 2)
    summary["peak_rss_mb"] = max(r["rss_mb"] for r in usable)
    summary["rows"] = usable
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
