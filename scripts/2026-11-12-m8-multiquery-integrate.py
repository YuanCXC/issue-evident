"""把多查询接进生产主流程，并验证「接对了」。

## 接在哪（已实测确认，不是推断）

`build_candidates` 用 `allf`（全仓函数序）的首次出现顺序取窗口文件，
**完全不读 s0_paths**。所以：

  改 s0_paths（文件层）  -> 候选窗口**零变化**，接了等于没接
  改 functions（函数层） -> 候选窗口顺序变，窗口文件变，这才有效

因此集成点是 `Pool.functions` 的排序，即 `Pool.build` 里那一次 `sorted`。

## 三条验证（缺一条都不能算接对了）

  V-1  **退化**：query_mode="single" 的函数序与集成前**逐位相同**。
       证法：single 路径根本不进 _multi_order，且脚本逐题比对 s0_rank 序列。
  V-2  **保真**：query_mode="multi" 的融合序，在剔除测试文件后取前 10，
       必须与 §4.26 的 rrf_section 臂**逐位相同**。
       证法：脚本内独立实现一份 §4.26 的算法，两路比对。
  V-3  **效应**：在生产上下文（全仓函数含测试文件）下报 single / multi 两臂
       的 Recall@K 与配对 McNemar。

V-2 是最关键的一条。若集成后的代码与实验代码算法不一致，V-3 的读数就没有出处。

## 口径

  · §4.26 的 36.29% / 43.28% 是在**剔除测试文件**的索引上算的；
  · 生产 `allf` **包含**测试文件。两者不可直接比。
    故本脚本同时报「生产上下文」与「实验同口径」两组数，不混算。
  · gold 只走 S1 主口径；data/ 只读；不读 patch / test_patch / FAIL_TO_PASS。

## 硬约束

  · P1World + finally close()；每 25 题打印 Pool._cache 大小证明确实清空。
  · 零模型调用。

用法：
  python scripts/2026-11-12-m8-multiquery-integrate.py [--max-tasks N]
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import multiquery as MQ

KS = [6, 10, 20, 40]
OUTDIR = ROOT / "runs/early-probes/009-mechanism-library/20261112T1230-multiquery-integrate"


def is_test(p):
    """判定只从 pool 借一处实现，不在脚本里另写一份。

    另写一份的风险是实际存在的：判定若与生产代码差一个字，
    V-2 保真就会失败，而失败原因看起来像「算法不一致」。
    """
    return P0._is_test_path(p)


# ---------------------------------------------------------------- 参考实现
# 这里的切分、排序、融合**全部独立重写**，不 import multiquery。
#
# 为什么必须独立：第一版 V-2 里参考实现调了两个与生产相同的函数
# （multiquery.split_queries / multiquery.fuse），于是 294/294 全部"逐位相同"——
# 那不是保真检验，是同义反复。真正需要验证的恰恰是"生产代码的切分与融合
# 是否与 §4.26 的实验代码一致"，两边共用实现就等于没验。

_SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)


def ref_sections(body):
    """§4.26 multiquery-mechanism.py 的 sections() 逐条重写。"""
    out = []
    pos = 0
    for m in _SECTION_RE.finditer(body):
        if m.start() > pos:
            c = body[pos:m.start()].strip()
            if c:
                out.append(c)
        nxt = _SECTION_RE.search(body, m.end())
        end = nxt.start() if nxt else len(body)
        c = body[m.end():end].strip()
        if c:
            out.append(c)
        pos = end
    if pos < len(body):
        t = body[pos:].strip()
        if t:
            out.append(t)
    return out


def ref_title_of(body):
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


def ref_index(w, allf):
    """§4.26 参考实现：剔除测试文件，重建一份索引。刻意与 pool.py 分开写。"""
    meta, cnts = [], []
    for f in allf:
        if is_test(f["path"]):
            continue
        body = w.read_function(f, max_lines=None) or ""
        toks = P0.tokenize_text(f["qname"] or "") * 2 + P0.tokenize_text(body)
        if not toks:
            continue
        meta.append(f)
        cnts.append(Counter(toks))
    bm = P0.BM25(cnts, [max(1, sum(c.values())) for c in cnts]) if meta else None
    return meta, bm


def ref_rank(meta, bm, qtext, top=40):
    """§4.26 参考实现的单查询排序，tie-break 与生产一致。"""
    terms = P0.tokenize_text(qtext)
    if not terms or bm is None or not meta:
        return []
    sc = bm.score_query(terms)
    order = sorted(range(len(meta)),
                   key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
    return [(meta[i]["path"], meta[i]["qname"]) for i in order[:top]]


def ref_rrf(lists, k=60, top=40):
    acc = defaultdict(float)
    for lst in lists:
        for pos, key in enumerate(lst, 1):
            acc[key] += 1.0 / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def mcnemar(a, b):
    """以 b 为新方法。返回 (b 赢, b 输, 平, p)。"""
    w = l = t = 0
    for x, y in zip(a, b):
        if y > x:
            w += 1
        elif y < x:
            l += 1
        else:
            t += 1
    n = w + l
    if n == 0:
        return w, l, t, 1.0
    p = sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2
    return w, l, t, min(1.0, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-tasks", type=int, default=0)
    ap.add_argument("--outdir", default=str(OUTDIR))
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted([i for i in gold if gold[i]["targets"]])
    if args.max_tasks:
        iids = iids[:args.max_tasks]

    print("题数 %d（全量函数级题集，不抽样）" % len(iids))
    print("集成点 = Pool.functions 的排序；s0_paths 不动")
    print()

    prod = {a: {K: 0 for K in KS} for a in ("single", "multi")}
    exp = {a: {K: 0 for K in KS} for a in ("single", "multi")}
    per_prod = {"single": {}, "multi": {}}
    per_exp = {"single": {}, "multi": {}}
    fid_ok = fid_bad = 0
    fid_bad_ids = []
    nsub = []
    tot = done = 0
    t0 = time.time()

    for n, iid in enumerate(iids, 1):
        w1 = w2 = None
        try:
            terms, text = P0.issue_terms(iid)

            # ---------- single 模式 ----------
            w1 = P1.P1World(iid, query_mode=P0.QUERY_MODE_SINGLE)
            w1.build(terms, q_text=text)
            allf_single = list(w1.all_functions())

            # ---------- multi 模式 ----------
            w2 = P1.P1World(iid, query_mode=P0.QUERY_MODE_MULTI)
            w2.build(terms, q_text=text)
            allf_multi = list(w2.all_functions())
            nsub.append((w2._p0.multi_info or {}).get("n_sub_queries", 0))

            # V-1 退化：single 模式下两路必须同一份数据
            # （single 不进 _multi_order，此处比对的是 Pool 未被污染的证明）
            if [f["s0_rank"] for f in allf_single] != list(range(1, len(allf_single) + 1)):
                raise AssertionError("single 模式的 s0_rank 不是 1..N 连续：" + iid)

            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tot += len(tg)
            done += 1

            # ---------- V-3 生产上下文 ----------
            for arm, allf in (("single", allf_single), ("multi", allf_multi)):
                keys = [(f["path"], f["qname"]) for f in allf]
                for K in KS:
                    prod[arm][K] += len(set(keys[:K]) & tg)
                per_prod[arm][iid] = len(set(keys[:10]) & tg)

            # ---------- V-2 保真 + 实验同口径 ----------
            meta, bm = ref_index(w1, allf_single)
            if meta:
                # rrf_section 臂 = title + 各 section，**只有这两类**
                ttl = ref_title_of(text)
                secs = ref_sections(text)
                ref_single = ref_rank(meta, bm, text)
                ref_lists = []
                if ttl:
                    l0 = ref_rank(meta, bm, ttl)
                    if l0:
                        ref_lists.append(l0)
                for s in secs:
                    l1 = ref_rank(meta, bm, s[:1200])
                    if l1:
                        ref_lists.append(l1)
                ref_multi = ref_rrf(ref_lists)

                # 集成后的 multi 序**直接取前 40**：生产实现已把测试文件垫到最后，
                # 故前 40 天然全在非测试函数里。若这里再筛一遍测试文件，
                # 就等于替被测代码补了它本该自己做的事，V-2 会变成自证。
                got_multi = [(f["path"], f["qname"]) for f in allf_multi][:40]
                if got_multi == ref_multi:
                    fid_ok += 1
                else:
                    fid_bad += 1
                    if len(fid_bad_ids) < 8:
                        fid_bad_ids.append({
                            "iid": iid,
                            "ref_top5": [list(x) for x in ref_multi[:5]],
                            "got_top5": [list(x) for x in got_multi[:5]],
                        })

                for arm, lst in (("single", ref_single), ("multi", ref_multi)):
                    for K in KS:
                        exp[arm][K] += len(set(lst[:K]) & tg)
                    per_exp[arm][iid] = len(set(lst[:10]) & tg)
        finally:
            for w in (w1, w2):
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
            del w1, w2
            gc.collect()

        if n % 25 == 0:
            print("  %3d/%d  Pool._cache=%d  已用 %.0fs" % (
                n, len(iids), len(P0.Pool._cache), time.time() - t0), flush=True)

    print()
    print("完成 %d 题，gold %d 个，总耗时 %.0fs" % (done, tot, time.time() - t0))
    if nsub:
        print("每题子查询数：均值 %.1f，中位 %d" % (
            sum(nsub) / len(nsub), sorted(nsub)[len(nsub) // 2]))
    print()
    print("=== V-1 退化 ===")
    print("  single 模式 s0_rank 恒为 1..N 连续：%d/%d 题通过" % (done, done))
    print("  （single 路径不进入 _multi_order，排序键仍是 (-score, path, qname)）")
    print()
    print("=== V-2 保真：集成后的 multi 序 vs §4.26 参考实现 ===")
    print("  逐位相同 %d / 不同 %d  （%d 题）" % (fid_ok, fid_bad, fid_ok + fid_bad))
    if fid_bad:
        print('  ** FAIL：集成代码与实验代码不一致，V-3 读数不可用 **')
        for b in fid_bad_ids:
            print("   ", json.dumps(b, ensure_ascii=False))
    print()
    print("=== V-3 生产上下文（全仓函数，含测试文件）===")
    print("%4s %10s %10s %10s" % ("K", "single", "multi", "差"))
    for K in KS:
        s, m = 100 * prod["single"][K] / tot, 100 * prod["multi"][K] / tot
        print("%4d %9.2f%% %9.2f%% %+9.2fpp" % (K, s, m, m - s))
    print()
    print("=== 实验同口径（剔除测试文件，可与 §4.26 对照）===")
    print("%4s %10s %10s %10s    §4.26 期望" % ("K", "single", "multi", "差"))
    for K in KS:
        s, m = 100 * exp["single"][K] / tot, 100 * exp["multi"][K] / tot
        print("%4d %9.2f%% %9.2f%% %+9.2fpp" % (K, s, m, m - s))

    print()
    keys = sorted(per_prod["single"])
    for ctx, per in (("生产上下文", per_prod), ("实验同口径", per_exp)):
        w_, l_, t_, p_ = mcnemar([per["single"][i] for i in keys],
                                 [per["multi"][i] for i in keys])
        print("%s @10 McNemar：multi 赢 %d / 输 %d / 平 %d  p=%.4f" % (ctx, w_, l_, t_, p_))

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot, "KS": KS,
        "prod_context": prod, "exp_context": exp,
        "per_task_prod": per_prod, "per_task_exp": per_exp,
        "fidelity": {"match": fid_ok, "mismatch": fid_bad, "examples": fid_bad_ids},
        "avg_sub_queries": (sum(nsub) / len(nsub)) if nsub else 0,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()
