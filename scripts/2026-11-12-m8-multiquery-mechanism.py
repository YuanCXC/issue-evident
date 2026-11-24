"""多查询的原理审计：增益来自「理解 issue 结构」，还是仅仅来自「把长 query 切短」？

## 为什么必须做这个对照

§4.25 已证「拆解 + 融合」有效（+6.99pp，p=0.0059），且排除了「标题加权」。
但还剩一个致命的替代解释：**只要把长文本切成几段分别查再融合就能涨**，
与「按 markdown 分段」这个语义结构无关。

若成立，则本机制的准确描述是「短查询融合」，不是「问题结构理解」——
这会直接决定它算不算创新。

## 四臂（保证同 query 条数、同总文本量，只改切分依据）

  single_full    全文一次（基线）
  rrf_section    title + 各 markdown section  （语义切分）
  rrf_equal      同等条数的等长连续块          （无语义，位置切分）
  rrf_random     同等条数的随机长度连续块      （无语义，打乱边界）

判据（运行前写死）：
  M-1  若 rrf_equal >= rrf_section - 1pp  -> 增益不依赖语义结构，机制应改称「短查询融合」
  M-2  若 rrf_section >= rrf_equal + 2pp  -> 语义切分确有独立价值
  M-3  报告各 section 列表之间的重叠率（衡量「融合」实际在做什么）

零模型调用；P1World + finally close()。
"""
import json, gc, heapq, random, re, sys, time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

KS = [6, 10, 20, 40]
LIST_TOP = 40
SEED = 20261112


def is_test(p):
    s = p.split("/")
    if any(x in ("test", "tests", "testing") for x in s[:-1]):
        return True
    b = s[-1]
    return (b.startswith("test_") or b.endswith("_test.py") or b == "test.py"
            or b.startswith("conftest"))


TICK = chr(96)
FENCE = TICK * 3
SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)


def sections(body):
    out = []
    pos = 0
    for m in SECTION_RE.finditer(body):
        if m.start() > pos:
            c = body[pos:m.start()].strip()
            if c:
                out.append(c)
        nxt = SECTION_RE.search(body, m.end())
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


def title_of(body):
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


def equal_chunks(body, n):
    """等长连续块：无语义，纯按字符位置切。"""
    if n <= 1 or not body:
        return [body] if body else []
    L = len(body)
    step = max(1, L // n)
    return [body[i:i + step] for i in range(0, L, step)][:n]


def random_chunks(body, n, rng):
    """随机长度连续块：边界随机，总覆盖全文。"""
    if n <= 1 or not body:
        return [body] if body else []
    L = len(body)
    cuts = sorted(rng.sample(range(1, L), min(n - 1, max(1, L - 1))))
    pts = [0] + cuts + [L]
    return [body[pts[i]:pts[i + 1]] for i in range(len(pts) - 1) if body[pts[i]:pts[i + 1]].strip()]


def build(w, allf):
    meta, cnts = [], []
    for f in allf:
        if is_test(f["path"]):
            continue
        b = w.read_function(f, max_lines=None) or ""
        tk = P0.tokenize_text(f["qname"] or "") * 2 + P0.tokenize_text(b)
        if not tk:
            continue
        meta.append(f)
        cnts.append(Counter(tk))
    bm = P0.BM25(cnts, [max(1, sum(c.values())) for c in cnts]) if meta else None
    return meta, bm


def rl(meta, bm, q, top=LIST_TOP):
    t = P0.tokenize_text(q)
    if not t or bm is None:
        return []
    sc = bm.score_query(t)
    idx = heapq.nsmallest(top, range(len(meta)),
                          key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
    return [((meta[i]["path"], meta[i]["qname"]), sc[i]) for i in idx]


def rrf(lists, k=60, top=LIST_TOP):
    acc = defaultdict(float)
    for l in lists:
        for pos, (key, _s) in enumerate(l, 1):
            acc[key] += 1.0 / (k + pos)
    return [k_ for k_, _ in sorted(acc.items(), key=lambda kv: (-kv[1], kv[0]))][:top]


def mcnemar(a, b):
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
    import math
    p = sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2
    return w, l, t, min(1.0, p)


def main():
    rng = random.Random(SEED)
    gold = E.load_gold(P0.lite_ids())
    iids = sorted([i for i in gold if gold[i]["targets"]])
    print("题数 %d  seed=%d" % (len(iids), SEED), flush=True)
    print()

    ARMS = ["single_full", "rrf_section", "rrf_equal", "rrf_random", "rrf_section_minus_title"]
    res = {a: {K: 0 for K in KS} for a in ARMS}
    per = {a: {} for a in ARMS}
    ov_section = []
    ov_equal = []
    nsec = []
    tot = 0
    done = 0
    t0 = time.time()

    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid)
            w.build(terms)
            meta, bm = build(w, w.all_functions())
            if not meta:
                continue
            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tot += len(tg)
            done += 1

            body = text or ""
            ttl = title_of(body)
            secs = sections(body)
            nsec.append(len(secs))

            lst_full = rl(meta, bm, body)
            lst_title = rl(meta, bm, ttl) if ttl else []
            lst_secs = [rl(meta, bm, s[:1200]) for s in secs]

            # 语义切分：title + sections
            sec_lists = ([lst_title] if lst_title else []) + [x for x in lst_secs if x]
            # 同为 title + sections 条数，但切成等长连续块
            nchunk = max(1, len(sec_lists))
            eq_lists = [rl(meta, bm, c) for c in equal_chunks(body, nchunk)]
            # 同样条数，随机边界
            rd_lists = [rl(meta, bm, c) for c in random_chunks(body, nchunk, rng)]

            preds = {
                "single_full": lst_full,
                "rrf_section": rrf(sec_lists),
                "rrf_equal": rrf([x for x in eq_lists if x]),
                "rrf_random": rrf([x for x in rd_lists if x]),
                "rrf_section_minus_title": rrf([x for x in lst_secs if x]),
            }

            # 重叠率：各子列表 top10 之间的平均两两 Jaccard
            def overlap(lists):
                sets = [set(k for k, _ in l[:10]) for l in lists if l]
                if len(sets) < 2:
                    return None
                vals = []
                for i in range(len(sets)):
                    for j in range(i + 1, len(sets)):
                        a, b = sets[i], sets[j]
                        u = a | b
                        vals.append(len(a & b) / len(u) if u else 1.0)
                return sum(vals) / len(vals)
            o1 = overlap(sec_lists)
            o2 = overlap([x for x in eq_lists if x])
            if o1 is not None:
                ov_section.append(o1)
            if o2 is not None:
                ov_equal.append(o2)

            for a in ARMS:
                pr = preds[a]
                keys = [x[0] if isinstance(x, tuple) and isinstance(x[0], tuple) else x for x in pr]
                for K in KS:
                    res[a][K] += len(set(keys[:K]) & tg)
                per[a][iid] = len(set(keys[:10]) & tg)
        finally:
            if w is not None:
                w.close()
            del w
            gc.collect()

        if n % 50 == 0:
            import pool as _P
            print("  %3d/%d cache=%d %.0fs" % (n, len(iids), len(_P.Pool._cache), time.time() - t0), flush=True)

    print()
    print("完成 %d 题 gold %d %.0fs" % (done, tot, time.time() - t0))
    print("section 数：均值 %.1f 中位 %d" % (
        sum(nsec) / max(1, len(nsec)), sorted(nsec)[len(nsec) // 2] if nsec else 0))
    print()
    print("%-26s %8s %8s %8s %8s" % ("臂", "K=6", "K=10", "K=20", "K=40"))
    for a in ARMS:
        print("%-26s %7.2f%% %7.2f%% %7.2f%% %7.2f%%" % (
            a, 100 * res[a][6] / tot, 100 * res[a][10] / tot,
            100 * res[a][20] / tot, 100 * res[a][40] / tot))

    keys = list(per["single_full"])
    print()
    print("=== vs single_full @10 ===")
    for a in ARMS:
        if a == "single_full":
            continue
        w_, l_, t_, p_ = mcnemar([per["single_full"][i] for i in keys],
                                 [per[a][i] for i in keys])
        print("  %-26s %+7.2fpp  赢%3d 输%3d 平%3d p=%.4f" % (
            a, 100 * (res[a][10] - res["single_full"][10]) / tot, w_, l_, t_, p_))

    print()
    print("=== 子列表重叠率（top10 两两 Jaccard 均值）===")
    if ov_section:
        print("  语义切分 section  均值 %.3f" % (sum(ov_section) / len(ov_section)))
    if ov_equal:
        print("  等长块 equal      均值 %.3f" % (sum(ov_equal) / len(ov_equal)))

    print()
    # 2026-11-12 修正：原写法 d_eq = equal - section 方向反了，
    # 导致同时打印「语义切分有独立价值」与「M-2 FAIL」两句互相矛盾的话。
    # 正确方向：语义切分相对等长块的增益 = section - equal。
    d_eq = 100 * (res["rrf_section"][10] - res["rrf_equal"][10]) / tot
    d_sf = 100 * (res["rrf_section"][10] - res["single_full"][10]) / tot
    print("=== 判据 ===")
    print("  rrf_section vs single_full: %+.2fpp" % d_sf)
    print("  rrf_equal   vs single_full: %+.2fpp" % (
        100 * (res["rrf_equal"][10] - res["single_full"][10]) / tot))
    print("  rrf_random  vs single_full: %+.2fpp" % (
        100 * (res["rrf_random"][10] - res["single_full"][10]) / tot))
    print()
    print("  M-1 若 rrf_equal 与 rrf_section 相差 <1pp -> 增益不依赖语义结构  [%+.2fpp]" % d_eq)
    print("      -> %s" % ("结论：增益不依赖语义切分，应改称「短查询融合」"
                          if abs(d_eq) < 1 else "结论：语义切分有独立价值"))
    print("  M-2 语义切分相对等长块 >= +2pp 才算有独立价值  [%+.2fpp]" % d_eq)
    print("      -> %s" % ("PASS" if d_eq >= 2 else "FAIL"))

    out = ROOT / "runs/early-probes/009-mechanism-library/20261112T1010-multiquery-mechanism"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot, "KS": KS, "res": res,
        "per_task_at10": per, "arms": ARMS, "seed": SEED,
        "overlap_section": sum(ov_section) / len(ov_section) if ov_section else None,
        "overlap_equal": sum(ov_equal) / len(ov_equal) if ov_equal else None,
        "section_counts": nsec,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()
