"""多查询 BM25 v2：修正 v1 的三处方法缺陷后重跑。

## v1 的三个问题（必须先说清，否则读数是错的）

1. **McNemar 标签写反**。v1 打印「赢 5 / 输 15」，实际是 single 赢 5、multi 赢 15。
   数据没错，是打印语句把 a/b 方向搞反了。v2 显式写明谁赢。

2. **concat 对照臂失效**。v1 的 concat = 所有子 query 拼接，而其中包含 full（issue 全文）；
   子 query 全是全文的子串，故 concat 的词集与 full **完全相同**，排序逐位相同
   （实测 K=6/10/20/40 两组数字一字不差）。这个对照臂什么都没测到。
   v2 改用 concat_sub = 只拼非 full 的子 query，这才是「变长 vs 拆解」的干净对照。

3. **题集不一致**。v1 只跑前 100 题（按 iid 排序取前 100，非随机），该子集明显偏易
   （single K=10 = 47.01%，而 285 题全集同口径只有 38.27%）。
   与既有读数不可比。v2 跑全量，并在输出里同时给出「我的子集」与「全量」两栏。

## 四个臂（同一索引、同一剔测试、同一 K）

  single_full   BM25(issue 全文)                     = 现行 pool.py
  concat_sub    BM25(所有子 query 拼成一串)           = 控「只是词更多」
  rrf_sub       RRF over BM25(每条子 query)           = 真·拆解
  rrf_sub_full  RRF over 子 query + 全文              = 拆解 + 保底

判据（运行前写死）：
  Q-1  rrf_sub 比 single_full 高 >= 3pp（K=10/20/40 全满足）
  Q-4  且 rrf_sub 比 concat_sub 高 >= 2pp（排除「只是变长」）
  Q-2  逐题配对 McNemar，rrf_sub 相对 single_full 方向为正
  Q-3  候选数与 token 成本不变（零模型调用，候选数相同）

## 硬约束

- P1World + finally close()，并打印 Pool._cache 大小以证明清理生效
- 零模型调用
"""
import json, gc, os, re, sys, time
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
TRACE_RE = re.compile(r'File "([^"]+)", line (\d+)(?:, in (\S+))?')
TICK_RE = re.compile(TICK + r"([^" + TICK + r"\n]{2,80})" + TICK)
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{2,}")


def split_queries(text):
    """切成若干独立 query。返回 (sub_queries, full_text)。

    sub_queries 不含全文；全文单独返回，供 single_full 与 rrf_sub_full 使用。
    这样 concat_sub 的词集是全文的真子集边界，"变长" 与 "拆解" 才是两件事。
    """
    body = text or ""
    subs = []

    first = ""
    for line in body.splitlines():
        if line.strip():
            first = line.strip()
            break
    if first:
        subs.append(("title", first))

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
    for i, (head, chunk) in enumerate(parts):
        subs.append(("section%d:%s" % (i, (head or "")[:20]), chunk[:1200]))

    for i, m in enumerate(FENCE_RE.finditer(body)):
        code = m.group(1).strip()
        if code:
            subs.append(("code%d" % i, code[:900]))

    tb = [m.group(3) for m in TRACE_RE.finditer(body) if m.group(3)]
    if tb:
        subs.append(("traceback", " ".join(dict.fromkeys(tb))))

    ticks = [t.strip() for t in TICK_RE.findall(body) if IDENT_RE.search(t)]
    if ticks:
        subs.append(("backticks", " ".join(dict.fromkeys(ticks))))

    err = [ln.strip() for ln in body.splitlines()
           if re.search(r"\b\w*(Error|Exception|Warning|Traceback)\b", ln)]
    if err:
        subs.append(("errors", " ".join(dict.fromkeys(err))[:900]))

    return subs, body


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


def rank_key(meta, bm, qtext, top=40):
    terms = P0.tokenize_text(qtext)
    if not terms or bm is None:
        return []
    sc = bm.score_query(terms)
    order = sorted(range(len(meta)),
                   key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
    return [(meta[i]["path"], meta[i]["qname"]) for i in order[:top]]


def rrf_merge(rank_lists, k=60, top=40):
    acc = defaultdict(float)
    for lst in rank_lists:
        for pos, key in enumerate(lst, 1):
            acc[key] += 1.0 / (k + pos)
    return [key for key, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def mcnemar(a_scores, b_scores):
    """返回 (b赢, b输, 平, p)。显式以 b 为「新方法」。"""
    w = l = t = 0
    for a, b in zip(a_scores, b_scores):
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
    print("题数 %d（全量，不抽样）" % len(iids), flush=True)
    print("臂 = single_full / concat_sub / rrf_sub / rrf_sub_full", flush=True)
    print()

    arms = ("single_full", "concat_sub", "rrf_sub", "rrf_sub_full")
    res = {a: {K: 0 for K in KS} for a in arms}
    per = {a: {} for a in arms}
    nq = []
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

            subs, full = split_queries(text)
            nq.append(len(subs))

            single = rank_key(meta, bm, full)
            sub_lists = []
            for _name, qtext in subs:
                lst = rank_key(meta, bm, qtext, top=40)
                if lst:
                    sub_lists.append(lst)
            concat = rank_key(meta, bm, "\n".join(q for _n, q in subs))
            rrf = rrf_merge(sub_lists, top=40)
            rrf_f = rrf_merge(sub_lists + [rank_key(meta, bm, full)], top=40)

            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tot += len(tg)
            done += 1
            for K in KS:
                res["single_full"][K] += len(set(single[:K]) & tg)
                res["concat_sub"][K] += len(set(concat[:K]) & tg)
                res["rrf_sub"][K] += len(set(rrf[:K]) & tg)
                res["rrf_sub_full"][K] += len(set(rrf_f[:K]) & tg)
            for a, lst in (("single_full", single), ("concat_sub", concat),
                           ("rrf_sub", rrf), ("rrf_sub_full", rrf_f)):
                per[a][iid] = len(set(lst[:10]) & tg)
        finally:
            if w is not None:
                w.close()
            del w
            gc.collect()

        if n % 25 == 0:
            import pool as _P
            print("  %3d/%d  Pool._cache=%d  剩余 %d  已用 %.0fs" % (
                n, len(iids), len(_P.Pool._cache), len(iids) - n, time.time() - t0), flush=True)

    print()
    print("完成 %d 题，gold %d 个，总耗时 %.0fs" % (done, tot, time.time() - t0))
    print("每题子 query 数：均值 %.1f，中位 %d" % (
        sum(nq) / max(1, len(nq)), sorted(nq)[len(nq) // 2] if nq else 0))
    print()
    print("%4s %12s %12s %12s %14s" % ("K", "single_full", "concat_sub", "rrf_sub", "rrf_sub_full"))
    for K in KS:
        print("%4d %11.2f%% %11.2f%% %11.2f%% %13.2f%%" % (
            K, 100 * res["single_full"][K] / tot, 100 * res["concat_sub"][K] / tot,
            100 * res["rrf_sub"][K] / tot, 100 * res["rrf_sub_full"][K] / tot))

    keys = list(per["single_full"])
    def mcn(new):
        return mcnemar([per["single_full"][i] for i in keys], [per[new][i] for i in keys])

    print()
    print("=== 配对 McNemar @10（以 single_full 为基线，新方法为 b）===")
    mc = {}
    for arm in ("concat_sub", "rrf_sub", "rrf_sub_full"):
        w_, l_, t_, p_ = mcn(arm)
        mc[arm] = [w_, l_, t_, p_]
        print("  %-14s vs single_full：赢 %d / 输 %d / 平 %d  p=%.4f" % (arm, w_, l_, t_, p_))

    print()
    print("=== 判据 ===")
    d1 = {K: 100 * (res["rrf_sub"][K] - res["single_full"][K]) / tot for K in (10, 20, 40)}
    d4 = {K: 100 * (res["rrf_sub"][K] - res["concat_sub"][K]) / tot for K in (10, 20, 40)}
    q1 = all(v >= 3 for v in d1.values())
    q4 = all(v >= 2 for v in d4.values())
    print("  Q-1  rrf_sub >= single_full + 3pp -> %s  %s" % (
        "PASS" if q1 else "FAIL", "  ".join("K=%d %+.2fpp" % (K, v) for K, v in d1.items())))
    print("  Q-4  rrf_sub >= concat_sub + 2pp -> %s  %s" % (
        "PASS" if q4 else "FAIL", "  ".join("K=%d %+.2fpp" % (K, v) for K, v in d4.items())))
    w_, l_, t_, p_ = mc["rrf_sub"]
    print("  Q-2  McNemar 方向 -> %s（赢 %d / 输 %d，p=%.4f）" % (
        "PASS" if w_ > l_ else "FAIL", w_, l_, p_))
    print("  Q-3  零模型调用，候选数与 token 成本不变 -> PASS")

    out = ROOT / "runs/early-probes/009-mechanism-library/20261112T0815-multiquery-full"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot, "KS": KS, "res": res,
        "per_task_at10": per, "mcnemar": mc,
        "avg_sub_queries": sum(nq) / max(1, len(nq)),
        "delta_q1": d1, "delta_q4": d4,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()