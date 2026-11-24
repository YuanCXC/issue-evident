"""统一评测：主指标五项 + 三条记录。

与机制物理隔离：本模块是唯一读取 gold 的地方。
机制模块只拿到池，拿不到 gold。

主指标（用户指定顺序）
  ① 函数召回率@10   分母 = 该题 gold 函数数 m
  ② 函数 NDCG@10
  ③ 文件 MRR
  ④ 多目标完整覆盖率@10   分母 = 题数
  ⑤ 调用数 / 词元 / 时间  由 runner 记录并传入

三条记录
  能力边界    恢复/遗漏集合的画像
  机制互补性  逐题配对矩阵（需两个机制同时评测）
  成本与条件  按 m / 池规模 / 调用数分层
"""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LABELS = ROOT / "runs/early-probes/002/20261108T0117-mtcensus/labels_full2294.jsonl"
XCHECK = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"


GOLD_KEY = "S1"
"""真值口径。**必须**与 001/004/005/007 一致。

002 的《多目标定位普查报告》预注册冻结的**主口径是 S1**（每 hunk 取最小命中符号，
并列全收）；S2 全收是上界、S4 顶层是下界，二者仅作敏感性分析。
`coverage004.py --gold-key` 的默认值同样是 S1。

本模块曾在 2026-11-09 之前误按 S4 优先取目标集，导致 74/294 题的目标集与主口径
不一致（多收 84 个、漏 17 个），指标与既有实验不可比。已修正为只读主口径。
切换口径时必须改此常量，并在报告里显式标注——不允许静默换口径。
"""


def load_gold(iids=None, gold_key: str = GOLD_KEY):
    """返回 {iid: {targets, gold_files, m, function_level}}。

    覆盖 Lite 300 全量：labels 有 300/300，其中 **6 题的改动不落在任何函数上**
    （只改配置文件/类定义），故它们 `targets` 为空、但 `gold_files` 有 1 个。
    这 6 题**只参与文件级指标**，不参与函数级指标——这是数据性质，
    不是抽样限制，分母必须在报告里写明。

    `targets` 只保留 `gold_key` 一个口径，避免下游再次随手挑到非主口径。
    """
    out = {}
    with LABELS.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if iids is not None and d["iid"] not in iids:
                continue
            raw = (d.get("targets") or {}).get(gold_key) or []
            tset = [(t[0], t[1]) for t in raw]
            gfiles = [g["path"] for g in (d.get("gold_files") or [])
                      if isinstance(g, dict) and g.get("path")]
            # 至少要有函数级或文件级目标之一才可评
            if tset or gfiles:
                out[d["iid"]] = {"targets": tset,
                                 "gold_key": gold_key,
                                 "gold_files": gfiles,
                                 "m": len(tset),
                                 "function_level": bool(tset)}
    return out


def _best_target(gold):
    """取该题的目标集。已由 `load_gold` 按主口径裁好，此处不再挑选口径。"""
    tset = gold["targets"]
    return set(tset), (gold.get("gold_key", GOLD_KEY) if tset else "none")


def evaluate_one(gold, pred, k=10):
    """pred: [(path, qname), ...]，按输出顺序。

    同时给出两个层级：
      函数级（recall/ndcg/full）  只在有 gold 函数时才有意义，否则 None
      文件级（file_mrr/file_hit） 只要 gold_files 非空就总有意义
    那 6 道「只改文件级」的题会得到 recall=None、file_mrr 有值。
    """
    gold_set, used = _best_target(gold)
    topk = pred[:k]
    has_func = bool(gold_set)

    # ---------- 文件级（300 题全可评）----------
    gfiles = set(gold["gold_files"]) if gold["gold_files"] else {p for p, _ in gold_set}
    file_mrr, file_hit = 0.0, 0
    for rank, (p, _) in enumerate(topk, 1):
        if p in gfiles:
            file_hit = 1
            file_mrr = 1.0 / rank
            break

    if not has_func:
        return {"recall": None, "ndcg": None, "full": None,
                "file_mrr": file_mrr, "file_hit": file_hit,
                "hits": 0, "m": 0, "target": "file-only",
                "recovered": set(), "missed": set(),
                "first_hit_rank": None}

    # ---------- 函数级（294 题）----------
    m = len(gold_set)
    hits, first = 0, None
    for rank, item in enumerate(topk, 1):
        if tuple(item) in gold_set:
            hits += 1
            if first is None:
                first = rank

    dcg = sum(1.0 / math.log2(r + 1) for r, it in enumerate(topk, 1)
              if tuple(it) in gold_set)
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, min(len(gold_set), k) + 1))
    ndcg = dcg / idcg if idcg > 0 else 0.0

    full = hits == m and m <= k
    recovered = {tuple(it) for it in topk if tuple(it) in gold_set}
    return {
        "recall": hits / m,
        "ndcg": ndcg,
        "file_mrr": file_mrr, "file_hit": file_hit,
        "full": 1.0 if full else 0.0,
        "hits": hits, "m": m, "target": used,
        "recovered": recovered, "missed": gold_set - recovered,
        "first_hit_rank": first,
    }


def aggregate(per_task):
    """per_task: {iid: 单题结果}。返回聚合主指标。"""
    if not per_task:
        return {}
    vals = list(per_task.values())
    func_vals = [v for v in vals if v.get("recall") is not None]
    file_vals = [v for v in vals if v.get("file_mrr") is not None]
    out = {
        "n_file_level": len(file_vals),
        "file_mrr": (statistics.mean(v["file_mrr"] for v in file_vals)
                     if file_vals else None),
        "file_hit@10": (statistics.mean(v["file_hit"] for v in file_vals)
                        if file_vals else None),
        "n_function_level": len(func_vals),
    }
    if func_vals:
        out.update({
            "recall@10": statistics.mean(v["recall"] for v in func_vals),
            "ndcg@10": statistics.mean(v["ndcg"] for v in func_vals),
            "full@10": statistics.mean(v["full"] for v in func_vals),
            "total_hits": sum(v["hits"] for v in func_vals),
            "total_gold": sum(v["m"] for v in func_vals),
        })
    return out


def capability_boundary(per_task, xcheck=None):
    """记录一：能力边界。恢复/遗漏两侧的画像。"""
    rec, mis = [], []
    for iid, v in per_task.items():
        rec.extend([(iid, x) for x in v["recovered"]])
        mis.extend([(iid, x) for x in v["missed"]])
    out = {"n_recovered": len(rec), "n_missed": len(mis),
           "miss_rate": len(mis) / max(1, len(rec) + len(mis))}
    if xcheck and xcheck.exists():
        prof = {}
        with xcheck.open(encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                for g in d.get("per_gf") or []:
                    if g.get("global_rank") is None:
                        continue
                    prof[(d["iid"], g["p"], g["q"])] = g
        for tag, items in (("recovered", rec), ("missed", mis)):
            gr, fr, ir = [], [], []
            for iid, (p, q) in items:
                g = prof.get((iid, p, q))
                if not g:
                    continue
                gr.append(g["global_rank"])
                if g.get("file_rank") is not None:
                    fr.append(g["file_rank"])
                if g.get("in_file_rank") is not None:
                    ir.append(g["in_file_rank"])
            out[tag] = {
                "n": len(gr),
                "global_rank_median": statistics.median(gr) if gr else None,
                "file_rank_median": statistics.median(fr) if fr else None,
                "in_file_rank_median": statistics.median(ir) if ir else None,
            }
    return out


def complementarity(per_task_a, per_task_b):
    """记录二：机制互补性。逐题配对。"""
    both = only_a = only_b = neither = 0
    union_hits = 0
    for iid in per_task_a:
        if iid not in per_task_b:
            continue
        a = per_task_a[iid]["recovered"]
        b = per_task_b[iid]["recovered"]
        m = per_task_a[iid]["m"]
        if a and b:
            both += 1
        elif a:
            only_a += 1
        elif b:
            only_b += 1
        else:
            neither += 1
        union_hits += len(a | b)
    n = both + only_a + only_b + neither
    return {
        "n": n, "both": both, "only_a": only_a, "only_b": only_b, "neither": neither,
        "union_hits": union_hits,
        "jaccard": both / (both + only_a + only_b) if (both + only_a + only_b) else None,
    }


def cost_record(gen_calls=0, embed_tokens=0, funcs_read=0, wall_s=0.0):
    """记录三：成本与适用条件（与分层结果一并输出）。"""
    return {"gen_calls": gen_calls, "embed_tokens": embed_tokens,
            "funcs_read": funcs_read, "wall_s": round(wall_s, 2)}


def stratified(per_task, gold=None):
    """按 m 分层报告，回答「在什么问题类型下有价值」。

    注意：m 必须用**评测时实际使用的目标集**（per_task[iid]["m"]），
    不能用 gold[iid]["m"]——后者是 S1..S4 求和，会重复计数。
    文件级题目（m=0、无 gold 函数）单列，不混入 m 分层。
    """
    buckets = {"m=1": [], "m=2": [], "m>=3": [], "文件级(m=0)": []}
    for iid, v in per_task.items():
        m = v["m"]
        key = ("文件级(m=0)" if not m else
               "m=1" if m == 1 else ("m=2" if m == 2 else "m>=3"))
        buckets[key].append(v)
    return {k: aggregate({str(i): x for i, x in enumerate(v)}) | {"n": len(v)}
            for k, v in buckets.items() if v}


def reach_split(per_task, pool_of_iid):
    """按「目标是否在候选池内」拆分读数。**A0 读数必须这样报，否则会被误读。**

    背景（实测，见 docs/design 的 009 章节）
      gold 函数 372 个中 245 个（65.9%）落在 U_200 内；
      **83/294 题（28.2%）的 gold 一个都不在池内**。

    这 28.2% 的题在任何 A0（固定候选池）机制下都**必然失败**，与机制好坏
    无关，纯属信息权限。把它们的失败算进「机制的失败集合」，会让一个机制
    看起来只有 30% 出头的能力，而实际上那是 A0 的天花板。

    故 A0 机制必须报三档：
      reachable    池内至少有一个 gold —— 该机制的分数在这里才有解释力
      unreachable  池内一个 gold 都没有 —— 机制无过，是权限所限
      gap          两者的覆盖率差，衡量「池内可达部分被机制兑现了多少」
    """
    reach, unreach = {}, {}
    for iid, v in per_task.items():
        pool = pool_of_iid.get(iid)
        if pool is None or v.get("recall") is None:
            continue
        pset = {(c["path"], c["qname"]) for c in pool}
        gs = v["recovered"] | v["missed"]
        (reach if (gs & pset) else unreach)[iid] = v
    out = {"n_all": len(reach) + len(unreach),
           "n_reachable": len(reach), "n_unreachable": len(unreach)}
    for tag, d in (("reachable", reach), ("unreachable", unreach)):
        a = aggregate(d)
        out[tag] = {k: a.get(k) for k in
                    ("n_function_level", "recall@10", "ndcg@10", "full@10",
                     "file_mrr", "total_hits", "total_gold")}
    if reach and unreach:
        out["gap_recall"] = (out["reachable"].get("recall@10") or 0) - \
                            (out["unreachable"].get("recall@10") or 0)
    return out

