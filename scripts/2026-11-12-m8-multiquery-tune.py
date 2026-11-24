"""多查询的优化空间审计。

接入主流程之前先问：还有多少可挖？

§4.24 已证多变体查询在 294 题上把 K=10 从 36.29% 提到 42.20%（+5.91pp）。
但 4.6 条子 query 与 beta 的 48 轮轮换差一个量级。直接接入等于把未调优模块冻在主链。

判据（运行前写死）：
  O-1  存在某变体在 K=10 上比 rrf_coarse 高 >= 2pp -> 表示有优化空间
  O-2  粒度数曲线：粗/中/细/极细，找饱和点
  O-3  逐类型留一：哪几类切分规则真正贡献
  O-4  融合方式：RRF / 加权RRF / 最大归一化 / 纯并集
  O-5  全部变体与 rrf_coarse 做配对 McNemar

零模型调用；P1World + finally close()；同题只建一次索引供所有臂共用。
"""
import json, gc, heapq, os, re, sys, time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

MAX_TASKS = int(os.environ.get("MAX_TASKS", "1000"))
KS = [6, 10, 20, 40]
LIST_TOP = 40


def is_test(path):
    segs = path.split("/")
    if any(s in ("test", "tests", "testing") for s in segs[:-1]):
        return True
    b = segs[-1]
    return (b.startswith("test_") or b.endswith("_test.py") or b == "test.py"
            or b.startswith("conftest"))


FENCE = chr(96) * 3
TICK = chr(96)
SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)
FENCE_RE = re.compile(FENCE + r"[a-zA-Z0-9_+-]*\n(.*?)" + FENCE, re.S)
TRACE_RE = re.compile("File " + chr(34) + "([^" + chr(34) + "]+)" + chr(34) + ", line (\\d+)(?:, in (\\S+))?")
TICK_RE = re.compile(TICK + r"([^" + TICK + r"\n]{1,80})" + TICK)
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{2,}")
ERR_RE = re.compile(r"\b[A-Za-z_]*(Error|Exception|Warning)\b|Traceback")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n{2,}")


def _sections(body):
    parts = []
    pos = 0
    for m in SECTION_RE.finditer(body):
        if m.start() > pos:
            chunk = body[pos:m.start()].strip()
            if chunk:
                parts.append((None, chunk))
        nxt = SECTION_RE.search(body, m.end())
        end = nxt.start() if nxt else len(body)
        chunk = body[m.end():end].strip()
        if chunk:
            parts.append((m.group(1).strip(), chunk))
        pos = end
    if pos < len(body):
        tail = body[pos:].strip()
        if tail:
            parts.append((None, tail))
    return parts


def split_queries(text, level="coarse"):
    """按粒度切出 [(kind, qtext), ...]。kind 用于留一消融与加权。"""
    body = text or ""
    subs = []

    first = ""
    for line in body.splitlines():
        if line.strip():
            first = line.strip()
            break
    if first:
        subs.append(("title", first))

    secs = _sections(body)
    if level == "coarse":
        for _h, chunk in secs:
            subs.append(("section", chunk[:1200]))
    else:
        for _h, chunk in secs:
            paras = [p for p in re.split(r"\n\s*\n", chunk) if p.strip()]
            if len(paras) <= 1:
                subs.append(("section", chunk[:1200]))
            else:
                for p in paras:
                    if len(p.strip()) >= 40:
                        subs.append(("para", p.strip()[:800]))

    if level == "xfin":
        extra = []
        for k, q in subs:
            if k != "para" or len(q) < 200:
                continue
            for s in SENT_SPLIT.split(q):
                s = s.strip()
                if len(s) >= 60:
                    extra.append(("sent", s[:400]))
        subs.extend(extra)

    for m in FENCE_RE.finditer(body):
        code = m.group(1).strip()
        if not code:
            continue
        if level in ("fine", "xfin") and len(code) > 200:
            for ln in code.splitlines():
                if len(ln.strip()) >= 20:
                    subs.append(("code_line", ln.strip()[:300]))
        else:
            subs.append(("code", code[:900]))

    tb = [m.group(3) for m in TRACE_RE.finditer(body) if m.group(3)]
    if tb:
        if level in ("fine", "xfin"):
            for s in dict.fromkeys(tb):
                subs.append(("trace_one", s))
        subs.append(("traceback", " ".join(dict.fromkeys(tb))))

    ticks = [t.strip() for t in TICK_RE.findall(body) if IDENT_RE.search(t)]
    if ticks:
        if level in ("fine", "xfin"):
            for t in dict.fromkeys(ticks):
                subs.append(("tick_one", t))
        subs.append(("backticks", " ".join(dict.fromkeys(ticks))))

    errs = [ln.strip() for ln in body.splitlines() if ERR_RE.search(ln)]
    if errs:
        if level in ("fine", "xfin"):
            for e in dict.fromkeys(errs):
                subs.append(("err_line", e[:300]))
        subs.append(("errors", " ".join(dict.fromkeys(errs))[:900]))

    seen, out = set(), []
    for k, q in subs:
        key = (k, q.strip())
        if not key[1] or key in seen:
            continue
        seen.add(key)
        out.append((k, q))
    return out


def build_index(w, allf):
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


def rank_list(meta, bm, qtext, top=LIST_TOP):
    terms = P0.tokenize_text(qtext)
    if not terms or bm is None or not meta:
        return []
    sc = bm.score_query(terms)
    idx = heapq.nsmallest(top, range(len(meta)),
                          key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
    return [((meta[i]["path"], meta[i]["qname"]), sc[i]) for i in idx]


def rrf(lists, k=60, top=LIST_TOP, weights=None):
    acc = defaultdict(float)
    for j, lst in enumerate(lists):
        wgt = 1.0 if weights is None else weights[j]
        for pos, (key, _s) in enumerate(lst, 1):
            acc[key] += wgt / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def maxnorm(lists, top=LIST_TOP):
    acc = {}
    for lst in lists:
        if not lst:
            continue
        mx = max(s for _k, s in lst) or 1.0
        for key, s in lst:
            v = s / mx
            if key not in acc or v > acc[key]:
                acc[key] = v
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def union(lists, top=LIST_TOP):
    seen, order = set(), []
    for lst in lists:
        for key, _s in lst:
            if key not in seen:
                seen.add(key)
                order.append(key)
    return order[:top]


def mcnemar(base, new):
    w = l = t = 0
    for a, b in zip(base, new):
        if b > a:
            w += 1
        elif b < a:
            l += 1
        else:
            t += 1
    n = w + l
    if n == 0:
        return w, l, t, 1.0
    import math
    p = sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2
    return w, l, t, min(1.0, p)


def main():
    gold = E.load_gold(P0.lite_ids())
    iids = sorted([i for i in gold if gold[i]["targets"]])[:MAX_TASKS]
    print("题数 %d  K=%s" % (len(iids), KS), flush=True)
    print()

    HICG = ("title", "err_line", "errors", "trace_one", "traceback", "tick_one", "backticks")
    VARIANTS = [
        "rrf_coarse", "rrf_medium", "rrf_fine", "rrf_xfin",
        "rrf_coarse_full",
        "rrf_k10", "rrf_k20", "rrf_k100",
        "rrf_top10", "rrf_top20", "rrf_top80",
        "rrf_w2", "rrf_w3",
        "union_coarse", "maxnorm_coarse",
        "loo_title", "loo_code", "loo_backticks", "loo_errors", "loo_traceback",
    ]
    res = {v: {K: 0 for K in KS} for v in VARIANTS}
    per = {v: {} for v in VARIANTS}
    counts = defaultdict(list)
    tot = 0
    done = 0
    t0 = time.time()

    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid)
            w.build(terms)
            allf = w.all_functions()
            meta, bm = build_index(w, allf)
            if not meta:
                continue
            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tot += len(tg)
            done += 1

            by_level = {}
            kinds = {}
            for lvl in ("coarse", "medium", "fine", "xfin"):
                qs = split_queries(text, lvl)
                kinds[lvl] = [k for k, _ in qs]
                counts[lvl].append(len(qs))
                by_level[lvl] = [rank_list(meta, bm, q) for _k, q in qs]

            full_list = rank_list(meta, bm, text)

            preds = {}
            for lvl in ("coarse", "medium", "fine", "xfin"):
                preds["rrf_" + lvl] = rrf(by_level[lvl])
            preds["rrf_coarse_full"] = rrf(by_level["coarse"] + [full_list])

            L = by_level["coarse"]
            preds["rrf_k10"] = rrf(L, k=10)
            preds["rrf_k20"] = rrf(L, k=20)
            preds["rrf_k100"] = rrf(L, k=100)
            preds["rrf_top10"] = rrf([x[:10] for x in L])
            preds["rrf_top20"] = rrf([x[:20] for x in L])
            preds["rrf_top80"] = rrf([x[:80] for x in L])

            w2 = [2.0 if k in HICG else 1.0 for k in kinds["coarse"]]
            w3 = [3.0 if k in HICG else 1.0 for k in kinds["coarse"]]
            preds["rrf_w2"] = rrf(L, weights=w2)
            preds["rrf_w3"] = rrf(L, weights=w3)
            preds["union_coarse"] = union(L)
            preds["maxnorm_coarse"] = maxnorm(L)

            def loo(drop, _L=L, _K=kinds["coarse"]):
                keep = [l for k, l in zip(_K, _L) if k != drop]
                return rrf(keep) if keep else []

            for drop in ("title", "code", "backticks", "errors", "traceback"):
                preds["loo_" + drop] = loo(drop)

            for v in VARIANTS:
                pr = preds.get(v) or []
                for K in KS:
                    res[v][K] += len(set(pr[:K]) & tg)
                per[v][iid] = len(set(pr[:10]) & tg)
        finally:
            if w is not None:
                w.close()
            del w
            gc.collect()

        if n % 25 == 0:
            import pool as _P
            print("  %3d/%d  Pool._cache=%d  已用 %.0fs" % (
                n, len(iids), len(_P.Pool._cache), time.time() - t0), flush=True)

    print()
    print("完成 %d 题，gold %d，总耗时 %.0fs" % (done, tot, time.time() - t0))
    for lvl in ("coarse", "medium", "fine", "xfin"):
        c = counts[lvl]
        print("  粒度 %-7s 子query 均值 %.1f 中位 %d 最大 %d" % (
            lvl, sum(c) / max(1, len(c)), sorted(c)[len(c) // 2] if c else 0,
            max(c) if c else 0))
    print()
    base = res["rrf_coarse"][10]
    print("%-18s %8s %8s %8s %8s %10s %s" % (
        "变体", "K=6", "K=10", "K=20", "K=40", "K10vs基线", "McNemar"))
    keys = list(per["rrf_coarse"])
    mc = {}
    for v in VARIANTS:
        d = 100 * (res[v][10] - base) / tot
        w_, l_, t_, p_ = mcnemar([per["rrf_coarse"][i] for i in keys],
                                 [per[v][i] for i in keys])
        mc[v] = [w_, l_, t_, p_]
        print("%-18s %7.2f%% %7.2f%% %7.2f%% %7.2f%% %+9.2fpp %d/%-3d/%-4d p=%.4f" % (
            v, 100 * res[v][6] / tot, 100 * res[v][10] / tot,
            100 * res[v][20] / tot, 100 * res[v][40] / tot,
            d, w_, l_, t_, p_))

    print()
    print("=== 判据 ===")
    cand = [(v, 100 * (res[v][10] - base) / tot) for v in VARIANTS if v != "rrf_coarse"]
    best_v, best_d = max(cand, key=lambda x: x[1])
    print("  O-1 最佳变体 %s = %+.2fpp -> %s（门槛 +2pp）" % (
        best_v, best_d, "PASS 有优化空间" if best_d >= 2 else "FAIL 接近局部最优"))
    print("  O-2 粒度 K=10: coarse %.2f%% -> medium %.2f%% -> fine %.2f%% -> xfin %.2f%%" % (
        100 * res["rrf_coarse"][10] / tot, 100 * res["rrf_medium"][10] / tot,
        100 * res["rrf_fine"][10] / tot, 100 * res["rrf_xfin"][10] / tot))
    print("  O-3 留一（K=10，负=该类有贡献）:")
    for drop in ("title", "code", "backticks", "errors", "traceback"):
        v = "loo_" + drop
        print("        去掉 %-11s %+7.2fpp" % (drop, 100 * (res[v][10] - base) / tot))
    print("  O-4 融合 K=10: rrf %.2f%% / maxnorm %.2f%% / union %.2f%%" % (
        100 * res["rrf_coarse"][10] / tot, 100 * res["maxnorm_coarse"][10] / tot,
        100 * res["union_coarse"][10] / tot))

    out = ROOT / "runs/early-probes/009-mechanism-library/20261112T0900-multiquery-tune"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot, "KS": KS, "res": res,
        "per_task_at10": per, "mcnemar": mc,
        "sub_query_counts": {k: v for k, v in counts.items()},
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()
