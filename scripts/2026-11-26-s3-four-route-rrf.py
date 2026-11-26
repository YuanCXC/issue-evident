"""126 把 S1 的四路提名搬到函数层：四路 RRF 对 124 的多查询（零模型调用）。

用户 2026-11-26 指定：S1、S2 保持冻结，所有路线只从原 15 个文件里提名，先跑前四路：

  R1  用 issue 检索**函数体**                 （S1 的 R1 正文 BM25）
  R2  用 issue 检索**函数限定名**             （S1 的 R2 路径 BM25）
  R3  匹配 issue 中明确出现的函数名 / 限定名 / 调用标识符（S1 的 R3 符号名匹配）
  R4  从首轮靠前的函数体提取区分度高的词，扩展查询后再检索（S1 的 R4 PRF）

R5（千问提名）不在本轮。四路在**同一个非测试函数索引和固定窗口**上算，各取前 40，
用 RRF（k=60、权重全 1、不合并重复函数）融合，尾部按 A 单查询序接后，交付前 20。

为同时满足「只从 15 个文件里提名」与「与 124 的 211 直接可比」，两档提名语料都算：

  W  只含 15 文件窗内的非测试函数（用户指定口径），同档内另算多查询 B(W) 做同口径对照
  R  全仓非测试函数，融合后裁窗口（124 的 B 臂就是这一档），B(R) 必须复现 211

用法：
  python scripts/2026-11-26-s3-four-route-rrf.py --limit 6 --outdir scratch/p126
  python scripts/2026-11-26-s3-four-route-rrf.py
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import random
import re
import sqlite3
import statistics
import sys
import time
import warnings
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
import multiquery as MQ  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval126", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

EXPERIMENT = "126-four-route-rrf"
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/126-four-route-rrf/20261126-arms"
TOKENIZE = P0.tokenize_text
BM25 = P0.BM25
ROUTES = ("R1", "R2", "R3", "R4")
SCALES = ("R", "W")
LIST_TOP = MQ.LIST_TOP     # 40，沿用 124
RRF_K = MQ.RRF_K           # 60
N_CAND = 20
N_K = (10, 20)
PRF_SEEDS = 5              # R4 从 R1 前 5 个函数体取扩展词
PRF_TERMS = 10             # 追加 10 个扩展词
RSS_LIMIT = 2400
BOOT_SEED = 20261126
BOOT_DRAWS = 2000
ANC_A10, ANC_A20 = 153, 180
ANC_B10, ANC_B20 = 169, 211


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def bucket(rank):
    if rank is None:
        return "outside"
    if rank <= 10:
        return "1-10"
    if rank <= 20:
        return "11-20"
    if rank <= 50:
        return "21-50"
    if rank <= 100:
        return "51-100"
    return ">100"


def body_counter(counter, qname):
    """从「限定名×2 + 函数体」的计数里扣掉限定名部分，得到纯函数体计数。"""
    body = Counter(counter)
    for t, c in Counter(TOKENIZE(qname) * 2).items():
        body[t] -= c
    return Counter({t: c for t, c in body.items() if c > 0})


def order_of(meta, idxs, scores):
    """(-score, path, qname) 与全仓函数序同一并列规则。

    `scores` 键为 `meta` 的全局下标，不是 `idxs` 里的位置——子集索引算出来的分数组
    必须由调用方先按全局下标对齐，否则会错位。
    """
    return sorted(idxs, key=lambda i: (-scores[i], meta[i]["path"], meta[i]["qname"]))


def score_map(idxs, scores):
    """把子集索引上的分数组转成「全局下标 -> 分数」。"""
    return {i: scores[pos] for pos, i in enumerate(idxs)}


def rrf_merge(lists, k=RRF_K, top=LIST_TOP):
    acc = defaultdict(float)
    for lst in lists:
        for pos, key in enumerate(lst, 1):
            acc[key] += 1.0 / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def rank_list(meta, order, top=LIST_TOP):
    return [(meta[i]["path"], meta[i]["qname"]) for i in order[:top]]


def r3_scores(meta, idxs, text, qset):
    """S1 的 R3：保留精确匹配。4 = 完整限定名；3 = 末段名；2 = 末段忽略大小写；1 = 末段拆词全在。"""
    out = {}
    for i in idxs:
        qn = meta[i]["qname"] or ""
        tail = qn.rsplit(".", 1)[-1]
        if not tail:
            out[i] = 0
            continue
        if re.search(r"(?<![\w.])" + re.escape(qn) + r"(?!\w)", text):
            out[i] = 4
        elif re.search(r"\b" + re.escape(tail) + r"\b", text):
            out[i] = 3
        elif re.search(r"\b" + re.escape(tail) + r"\b", text, re.I):
            out[i] = 2
        else:
            parts = [t for t in TOKENIZE(tail)]
            out[i] = 1 if parts and all(p in qset for p in parts) else 0
    return out


def routes_for_scope(meta, idxs, terms, qset, text, body_c, name_c, n_tok_body, n_tok_name):
    """在一个提名语料上算四路各自的榜（各前 LIST_TOP）与排序。"""
    bm_body = BM25([body_c[i] for i in idxs], [n_tok_body[i] for i in idxs])
    bm_name = BM25([name_c[i] for i in idxs], [n_tok_name[i] for i in idxs])

    s1 = score_map(idxs, bm_body.score_query(terms))
    o1 = order_of(meta, idxs, s1)

    s2 = score_map(idxs, bm_name.score_query(terms))
    o2 = order_of(meta, idxs, s2)

    s3 = r3_scores(meta, idxs, text, qset)
    o3 = sorted([i for i in idxs if s3[i] > 0],
                key=lambda i: (-s3[i], meta[i]["path"], meta[i]["qname"]))

    # R4：从 R1 前 5 个函数体聚合 idf × tf，取 issue 里没有的高区分度词，追加后重打分
    extra = Counter()
    for i in o1[:PRF_SEEDS]:
        for t, c in body_c[i].items():
            if t in qset or t not in bm_body.idf:
                continue
            extra[t] += bm_body.idf[t] * c
    prf = list(terms) + [t for t, _ in extra.most_common(PRF_TERMS)]
    s4 = score_map(idxs, bm_body.score_query(prf))
    o4 = order_of(meta, idxs, s4)

    orders = {"R1": o1, "R2": o2, "R3": o3, "R4": o4}
    lists = {r: rank_list(meta, orders[r]) for r in ROUTES}
    fused = rrf_merge([v for v in lists.values() if v])
    return orders, lists, fused, len(prf) - len(terms)


def fill_tail(meta, fused_keys, tail_order, in_scope):
    """融合序为头，尾部按该档的单查询序接后（与 124 的 B 臂同一处理）。"""
    seen = set(fused_keys)
    out = list(fused_keys)
    for i in tail_order:
        key = (meta[i]["path"], meta[i]["qname"])
        if key in seen or key not in in_scope:
            continue
        seen.add(key)
        out.append(key)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--iids")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)

    outdir = Path(args.outdir) if args.outdir else OUT_DEFAULT
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [i for i in iids if i in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} routes={list(ROUTES)} scales={list(SCALES)} "
          f"list_top={LIST_TOP} rrf_k={RRF_K} prf={PRF_SEEDS}/{PRF_TERMS} "
          f"level={MQ.DEFAULT_LEVEL}", flush=True)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                files = list(dict.fromkeys(list(r0["s1_10"]) + list(r0["extra"])))
                fset = set(files)
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                qset = set(terms)

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                p0 = w._p0
                meta, cnts, bmf = p0.fn_index
                single_scores = bmf.score_query(terms)
                single_order = order_of(meta, range(len(meta)), single_scores)
                multi_order, multi_info = p0._multi_order(meta, cnts, single_order, text)

                body_c, name_c = {}, {}
                n_tok_body, n_tok_name = {}, {}
                for i, m in enumerate(meta):
                    body_c[i] = body_counter(cnts[i], m["qname"])
                    name_c[i] = Counter(TOKENIZE(m["qname"]))
                    n_tok_body[i] = max(1, sum(body_c[i].values()))
                    n_tok_name[i] = max(1, sum(name_c[i].values()))

                # 窗口内的非测试函数
                win = [i for i in range(len(meta))
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]

                row = {"iid": iid, "n_gold": len(targets), "n_window": len(win),
                       "n_sub_queries": multi_info["n_sub_queries"], "scales": {}}

                # ---------------- 档 R：全仓非测试函数提名，融合后裁窗口
                nontest = [i for i in range(len(meta)) if not P0._is_test_path(meta[i]["path"])]
                ordersR, listsR, fusedR, n_prf = routes_for_scope(
                    meta, nontest, terms, qset, text, body_c, name_c,
                    n_tok_body, n_tok_name)
                in_win = {(meta[i]["path"], meta[i]["qname"]) for i in win}
                fusedR_w = [k for k in fusedR if k in in_win]
                fR = fill_tail(meta, fusedR_w, single_order, in_win)
                aR = fill_tail(meta, [], single_order, in_win)
                bR = fill_tail(meta, [k for k in
                                      [(meta[i]["path"], meta[i]["qname"])
                                       for i in multi_order] if k in in_win],
                               single_order, in_win)

                # ---------------- 档 W：只从 15 文件窗内提名
                ordersW, listsW, fusedW, _ = routes_for_scope(
                    meta, win, terms, qset, text, body_c, name_c,
                    n_tok_body, n_tok_name)
                win_single = order_of(meta, win, single_scores)
                aW = fill_tail(meta, [], win_single, in_win)
                # 多查询在窗口子集上重建索引后融合（同档对照）
                sub_bmf = BM25([cnts[i] for i in win], [meta[i]["n_tok"] for i in win])
                subs = MQ.split_queries(text, level=MQ.DEFAULT_LEVEL)
                fused_multiW = MQ.fuse(subs, [meta[i] for i in win], sub_bmf,
                                       TOKENIZE, top=LIST_TOP)
                bW = fill_tail(meta, [k for k in fused_multiW if k in in_win],
                               win_single, in_win)
                fW = fill_tail(meta, [k for k in fusedW if k in in_win],
                               win_single, in_win)

                seqs = {"A_R": aR, "B_R": bR, "F_R": fR, "A_W": aW, "B_W": bW, "F_W": fW}
                rank_bR = {k: p for p, k in enumerate(bR, 1)}
                rank_bW = {k: p for p, k in enumerate(bW, 1)}
                for name, seq in seqs.items():
                    row["scales"][name] = {
                        "hits": {str(k): sum(1 for x in seq[:k] if x in targets) for k in N_K},
                        "cover20": sum(1 for x in seq[:N_CAND] if x in targets),
                        "top20": [list(x) for x in seq[:N_CAND]],
                    }
                # 新增 / 挤出：F 对同档多查询，按目标在该档多查询窗内序里的名次分桶
                for tag, arm, ref, rank_ref in (("F_R", fR, bR, rank_bR),
                                                ("F_W", fW, bW, rank_bW)):
                    topB = set(ref[:N_CAND])
                    topA = set(arm[:N_CAND])
                    added, evicted = Counter(), Counter()
                    for t in targets:
                        if t in topA and t not in topB:
                            added[bucket(rank_ref.get(t))] += 1
                        if t in topB and t not in topA:
                            evicted[bucket(rank_ref.get(t))] += 1
                    row[f"added_{tag}"] = dict(added)
                    row[f"evicted_{tag}"] = dict(evicted)

                # 诊断：每一路的前 40 里有多少个落在 15 文件窗内（提名被截断的程度）
                for scale, lists in (("R", listsR), ("W", listsW)):
                    row[f"route_window_hits_{scale}"] = {
                        r: sum(1 for k in lists[r] if k in in_win) for r in ROUTES}
                    row[f"fused_window_hits_{scale}"] = sum(
                        1 for k in (fusedR if scale == "R" else fusedW) if k in in_win)
                    # 落盘的窗内提名榜，供事后独立复核归属掩码
                    row[f"route_lists_{scale}"] = {
                        r: [list(k) for k in lists[r] if k in in_win] for r in ROUTES}

                # 每个 gold 在每一臂**完整窗内序**里的名次（窗内没有记 null），
                # 供事后按 1–10 / 11–20 / 21–50 / 51–100 / >100 分桶，不依赖 top20 截断。
                row["gold_rank"] = {
                    name: [[k[0], k[1], next((p for p, x in enumerate(seq, 1) if x == k), None)]
                           for k in targets]
                    for name, seq in seqs.items()}

                # 归属：新增目标被哪几路的前 40 提名（档 R 对 B(R)，档 W 对 B(W)，各自同档对照）
                for scale, lists, seq, ref in (("R", listsR, fR, bR), ("W", listsW, fW, bW)):
                    member = defaultdict(set)
                    for r in ROUTES:
                        for key in lists[r]:
                            if key in in_win:
                                member[key].add(r)
                    cnt = Counter()
                    topF = set(seq[:N_CAND])
                    topB = set(ref[:N_CAND])
                    for t in targets:
                        if t in topF and t not in topB:
                            mask = "".join(r[1] for r in ROUTES if r in member.get(t, set()))
                            cnt[mask or "-"] += 1
                    row[f"route_mask_{scale}"] = dict(cnt)
                row["n_prf_terms"] = n_prf
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            peak = max(peak, memguard.rss_mb())
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 20 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB peak={peak:.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)

    print(f"done {outdir} errors={errors} peak_rss={peak:.0f}MiB "
          f"{time.monotonic()-started:.0f}s")
    analyse(outdir)


def bootstrap_ci(values, draws=BOOT_DRAWS, seed=BOOT_SEED):
    rng = random.Random(seed)
    n = len(values)
    if not n:
        return [0, 0]
    means = []
    for _ in range(draws):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return [round(means[int(0.025 * draws)], 4), round(means[int(0.975 * draws)], 4)]


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8")
            if l.strip()]
    if not rows:
        print("no rows")
        return
    out = {"experiment": EXPERIMENT, "tasks": len(rows),
           "gold": sum(r["n_gold"] for r in rows),
           "list_top": LIST_TOP, "rrf_k": RRF_K,
           "prf": {"seeds": PRF_SEEDS, "terms": PRF_TERMS},
           "cells": {}}
    for name in ("A_R", "B_R", "F_R", "A_W", "B_W", "F_W"):
        out["cells"][name] = {
            "hits": {str(k): sum(r["scales"][name]["hits"][str(k)] for r in rows) for k in N_K},
            "cover20": sum(r["scales"][name]["cover20"] for r in rows),
            "tasks_any10": sum(1 for r in rows if r["scales"][name]["hits"]["10"] > 0),
        }

    def paired(x, y, k):
        d = [r["scales"][x]["hits"][str(k)] - r["scales"][y]["hits"][str(k)] for r in rows]
        up = sum(1 for v in d if v > 0)
        down = sum(1 for v in d if v < 0)
        return {"up": up, "down": down, "same": len(d) - up - down, "delta": sum(d),
                "p": round(exact_p(up, down), 6), "ci95": bootstrap_ci(d)}

    out["paired"] = {}
    for x, y in (("B_R", "A_R"), ("F_R", "A_R"), ("F_R", "B_R"),
                 ("B_W", "A_W"), ("F_W", "A_W"), ("F_W", "B_W")):
        out["paired"][f"{x}_vs_{y}"] = {str(k): paired(x, y, k) for k in N_K}

    out["reproduced"] = {
        "A_R_hits10": {"value": out["cells"]["A_R"]["hits"]["10"], "expected": ANC_A10,
                       "match": out["cells"]["A_R"]["hits"]["10"] == ANC_A10},
        "A_R_cover20": {"value": out["cells"]["A_R"]["cover20"], "expected": ANC_A20,
                        "match": out["cells"]["A_R"]["cover20"] == ANC_A20},
        "B_R_hits10": {"value": out["cells"]["B_R"]["hits"]["10"], "expected": ANC_B10,
                       "match": out["cells"]["B_R"]["hits"]["10"] == ANC_B10},
        "B_R_cover20": {"value": out["cells"]["B_R"]["cover20"], "expected": ANC_B20,
                        "match": out["cells"]["B_R"]["cover20"] == ANC_B20},
    }

    out["added_by_bucket"] = {}
    out["evicted_by_bucket"] = {}
    for tag in ("F_R", "F_W"):
        a, e = Counter(), Counter()
        for r in rows:
            for key, v in (r.get(f"added_{tag}") or {}).items():
                a[key] += v
            for key, v in (r.get(f"evicted_{tag}") or {}).items():
                e[key] += v
        out["added_by_bucket"][tag] = dict(sorted(a.items()))
        out["evicted_by_bucket"][tag] = dict(sorted(e.items()))
    for scale in SCALES:
        a = Counter()
        for r in rows:
            for key, v in (r.get(f"route_mask_{scale}") or {}).items():
                a[key] += v
        out[f"route_mask_{scale}"] = dict(sorted(a.items(), key=lambda kv: -kv[1]))
    out["prf_terms_median"] = statistics.median(r.get("n_prf_terms") or 0 for r in rows)

    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
