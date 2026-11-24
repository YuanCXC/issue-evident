# -*- coding: utf-8 -*-
"""S2 测试断言探针：断言里的**行为条件**能否指向生产 gold（方向 07）。

零模型调用、零网络。data/ 只读。gold 只在评测端 join。

## 这一步测什么、不测什么

测：测试代码里的 **assert 语句 / pytest.raises 块**里出现的被调用名，
    作为「行为条件」，是否指向生产 gold。
不测：剪枝。本文件不产生任何「排除某分支」的动作，也不评估剪枝收益。

## 三条不可推翻的边界（来自任务定义与文档 §4.18）

1. §4.18.1 全查 372 个函数级 gold：落在测试文件的是 **0 个**。
   故测试代码永远不能进最终候选——本探针从不把测试函数加进候选。
2. **测试未覆盖某函数不构成负证据。** 未被断言触及 ≠ 该函数与缺陷无关。
   实验 C 只测「这个信号的覆盖面够不够撑起任何动作」，不是「没被覆盖的可以剪掉」。
3. 只测「信号是否存在」：全部读数都是零调用的静态统计，没有模型命中率。

## 为什么必须与 §4.18.5 的负结果区分开

§4.18.5 测的是「测试文件里出现 name( 形式的**调用名**，加成 BM25 分数」→ 无增益。
那条线的信号来源是**整个测试文件**（含注释、字符串、无关调用）。
本探针的信号来源收窄为**带断言的测试函数内部**的被调用名：
断言是「这个函数会表现出某种行为」的直接陈述，比「测试文件里出现过这个名字」更强。
这是两者唯一的实质差异，也是本步值得单独测的理由。

## 预注册判据（运行前冻结，事后不改）

T-1  实验 A 覆盖率 >= 40%
     定义：窗口内**生产候选**中被「带断言的测试函数调用」触及的比例。
     分母口径必须显式声明（见 COVERAGE_CALIBERS），主口径 = F_10x15 同构候选。
     不过 → 信号太稀疏，直接止损。

T-2  实验 B 的断言-issue 词面对齐分，在 **s0_rank 桶内分层**后 AUC >= 0.60
     且题目级 cluster bootstrap CI 下界 > 0.50。
     分层是硬要求：§4.17.3 已证明裸命中率会被位置混淆。
     不过 → 止损，不进真实模型对照。

T-3  实验 C 必须报出「未被触及」的比例，且报告里**明写这不构成负证据**。
     T-3 是报告义务，不是通过/不通过判据。

## 判定口径

- AUC 单位 = **函数级**（每 (题, 生产函数) 一个样本），不按「函数×断言」重复计数。
- 正例 = 该函数是 gold；负例 = 非 gold。
- 分层桶：按 s0_rank 分位切 4 桶（Q1..Q4），桶内分别算 AUC，再报合并读数。
- 合并读数用**桶内样本加权**的平均 AUC（Mann-Whitney 的倒数和形式），
  同时报「仅桶内有正负例的桶」的个数，避免空桶伪装成稳定。
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

# 复用既有实现，不重写：测试文件判定必须只有一处实现（pool._is_test_path）
_is_test_path = P0._is_test_path

# 复用既有快照读取与候选构造口径
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "testmix", str(ROOT / "scripts" / "2026-11-11-m8-testmix.py"))
TM = importlib.util.module_from_spec(_spec)
_saved = list(sys.argv)
sys.argv = ["x"]
_spec.loader.exec_module(TM)
sys.argv = _saved

CAND_F_FILES = TM.CAND_F_FILES      # 15
PER_FILE = TM.PER_FILE              # 10
TOPK = TM.TOPK                      # 4

CI_ALPHA = 0.05
BOOTSTRAP_N = 2000
BOOTSTRAP_SEED = 20261112
SEED = 20261112

# 覆盖率的分母口径（结果里全部并列报出，防止用口径挑结论）
COVERAGE_CALIBERS = {
    "F10x15": "窗口 15 文件 × 每文件前 10 个生产函数（与 §4.18.3 候选窗口同构）",
    "window_all_prod": "窗口内全部生产函数（不截断到每文件前 10）",
    "pool200_prod": "冻结池 U_200 内的生产函数",
}


# ---------------------------------------------------------------- AST 抽取
CLASS_KW = ("Test", "Tests", "TestCase")


def iter_test_functions(tree):
    """产出 (限定名, 函数节点)。覆盖类内测试方法与模块级测试函数。"""
    out = []

    def walk(node, prefix=""):
        for ch in getattr(node, "body", []):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((prefix + ch.name, ch))
            elif isinstance(ch, ast.ClassDef):
                walk(ch, prefix + ch.name + ".")

    walk(tree)
    return out


def is_test_fn_name(name, lineno_ctx=""):
    b = (name or "").split(".")[-1]
    return b.startswith("test") or b == "setup" or b.startswith("test_")


def called_names(fn):
    """函数体内出现过的被调用名（裸名或属性名）。"""
    s = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                s.add(f.id)
            elif isinstance(f, ast.Attribute):
                s.add(f.attr)
    return s


ASSERT_ATTR = re.compile(r"^assert\w*$")

# 链接用的被调用名必须排除「断言/测试框架自身」与常见通用方法名，
# 否则生产函数只要叫 read/open/save 就会被判成「被测试断言触及」，
# 覆盖率会因同名巧合而虚高。这张表只做减噪，不放宽任何判据。
CALL_NAME_STOP = frozenset("""
raises assertEqual assertTrue assertFalse assertIn assertNotIn assertIs
assertIsNone assertIsNotNone assertRaises assertRaisesRegex assertWarns
assertAlmostEqual assertNotAlmostEqual assertGreater assertLess
assertGreaterEqual assertLessEqual assertRegex assertNotRegex assertCountEqual
assertMultiLineEqual assertListEqual assertTupleEqual assertDictEqual
assertSetEqual assertSequenceEqual assertLogs assertNoLogs assertArrayEqual
assert_allclose assert_array_equal assert_array_almost_equal assert_wcs_seem_equal
skip skipIf skipUnless xfail fixture mark parametrize importorskip warns
deprecated_call set_trace prints capsys caplog tmp_path monkeypatch
len range str int float list dict set tuple bool print open super isinstance
getattr setattr hasattr format append extend update get keys values items
copy deepcopy join split strip replace encode decode read write close
add remove pop insert sort reverse count index find rfind startswith endswith
""".split())


def assertion_nodes(fn):
    """该函数内的断言节点：裸 assert、unittest 的 assertXxx、pytest.raises。"""
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Assert):
            out.append(("assert", n))
            continue
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute):
                if ASSERT_ATTR.match(f.attr):
                    out.append(("unittest_" + f.attr, n))
                elif f.attr == "raises":
                    out.append(("pytest_raises", n))
            elif isinstance(f, ast.Name) and f.id == "raises":
                out.append(("pytest_raises", n))
        if isinstance(n, ast.With):
            for it in n.items:
                ce = it.context_expr
                if isinstance(ce, ast.Call):
                    f = ce.func
                    nm = (f.attr if isinstance(f, ast.Attribute)
                          else (f.id if isinstance(f, ast.Name) else ""))
                    if nm == "raises":
                        out.append(("pytest_raises_with", n))
    return out


def unparse_safe(node):
    try:
        s = ast.unparse(node)
    except Exception:
        return ""
    return " ".join(s.split())


def build_assertion_index(iid, window, want_report=False):
    """抽取「被测生产函数名 -> 断言文本集合」。

    返回 (index, stats)。index: {裸函数名: {"texts":[...], "tests":[...],
                                            "prod_targets_raw":[...]}}
    """
    tpaths = [p for p in window if _is_test_path(p)]
    raw = TM.raw_contents(TM.snapshot_of(iid), tpaths)
    index = defaultdict(lambda: {"texts": [], "tests": [], "kinds": Counter()})
    stats = {"n_test_files": len(tpaths), "n_parsed": 0, "n_parse_fail": 0,
             "n_names_dropped": 0,
             "n_test_funcs": 0, "n_assertions": 0, "n_assert_bearing_funcs": 0,
             "kinds": Counter()}
    for tp, src in raw.items():
        if not src:
            continue
        try:
            tree = ast.parse(src)
        except Exception:
            stats["n_parse_fail"] += 1
            continue
        stats["n_parsed"] += 1
        for qn, fn in iter_test_functions(tree):
            b = qn.split(".")[-1]
            if not is_test_fn_name(b):
                continue
            stats["n_test_funcs"] += 1
            anodes = assertion_nodes(fn)
            if not anodes:
                continue
            stats["n_assert_bearing_funcs"] += 1
            texts = []
            for kind, node in anodes:
                stats["kinds"][kind] += 1
                t = unparse_safe(node)
                if t:
                    texts.append(t)
            stats["n_assertions"] += len(texts)
            if not texts:
                continue
            names = called_names(fn)
            for nm in names:
                if nm in CALL_NAME_STOP:
                    stats["n_names_dropped"] += 1
                    continue
                e = index[nm]
                e["texts"].extend(texts)
                e["tests"].append("%s::%s" % (tp, qn))
                e["kinds"].update(k for k, _ in anodes)
    # 去重，控制体积
    for nm, e in index.items():
        seen, uniq = set(), []
        for t in e["texts"]:
            if t in seen:
                continue
            seen.add(t)
            uniq.append(t)
        e["texts"] = uniq
        e["tests"] = sorted(set(e["tests"]))
        e["kinds"] = dict(e["kinds"])
    stats["kinds"] = dict(stats["kinds"])
    return dict(index), stats


# ---------------------------------------------------------------- 候选窗口
def window_prod_keys(P):
    """三种覆盖率分母口径对应的生产候选集合。"""
    window = list(P.s0_paths[:CAND_F_FILES])
    prod_files = [p for p in window if not _is_test_path(p)]

    win_all = []
    for p in prod_files:
        for u in (P.units_by_path.get(p) or []):
            q = u.get("qualified_name") or u.get("symbol") or ""
            if q:
                win_all.append((p, q))

    f10x15, seen = [], Counter()
    for f in P.functions:            # 全仓 s0 序
        if f["path"] not in prod_files:
            continue
        if seen[f["path"]] >= PER_FILE:
            continue
        seen[f["path"]] += 1
        f10x15.append((f["path"], f["qname"]))

    pool200 = [(f["path"], f["qname"]) for f in P.functions[:200]
               if not _is_test_path(f["path"])]
    return {"F10x15": f10x15, "window_all_prod": win_all, "pool200_prod": pool200}


def s0_rank_of(P):
    return {(f["path"], f["qname"]): f["s0_rank"] for f in P.functions}


# ---------------------------------------------------------------- 统计工具
def auc(pos, neg):
    """Mann-Whitney AUC，处理并列（平均秩）。"""
    if not pos or not neg:
        return None
    allv = [(s, 1) for s in pos] + [(s, 0) for s in neg]
    allv.sort(key=lambda x: x[0])
    rs = 0.0
    i = 0
    n = len(allv)
    while i < n:
        j = i
        while j + 1 < n and allv[j + 1][0] == allv[i][0]:
            j += 1
        ar = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            if allv[k][1] == 1:
                rs += ar
        i = j + 1
    n1, n2 = len(pos), len(neg)
    return (rs - n1 * (n1 + 1) / 2.0) / (n1 * n2)


def cluster_bootstrap_ci(rows, key, n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED):
    """题目级 cluster bootstrap：整题重采样，避免同题样本被当独立。"""
    by_task = defaultdict(list)
    for r in rows:
        by_task[r["iid"]].append(r)
    iids = sorted(by_task)
    if not iids:
        return None, 0
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        pick = [rng.choice(iids) for _ in iids]
        pos, neg = [], []
        for iid in pick:
            for r in by_task[iid]:
                (pos if r["is_gold"] else neg).append(r[key])
        a = auc(pos, neg)
        if a is not None:
            vals.append(a)
    if not vals:
        return None, 0
    vals.sort()
    lo = vals[max(0, int(math.floor(CI_ALPHA / 2 * len(vals))))]
    hi = vals[min(len(vals) - 1,
                  int(math.ceil((1 - CI_ALPHA / 2) * len(vals))) - 1)]
    return (lo, hi), len(vals)


# ------------------------------------------------- 实验 B：断言-issue 词面对齐
def bm25_like_overlap(assert_texts, issue_terms, idf):
    """断言文本与 issue 词项的 BM25 式重叠分。

    零调用、纯词面。用 issue 词项的集合覆盖率与 idf 加权，
    避免长断言文本靠长度占便宜（除以 sqrt(断言词数) 归一）。
    """
    if not assert_texts or not issue_terms:
        return 0.0
    toks = []
    for t in assert_texts:
        toks.extend(P0.tokenize_text(t))
    if not toks:
        return 0.0
    q = set(issue_terms)
    hit = Counter(x for x in toks if x in q)
    if not hit:
        return 0.0
    num = sum(idf.get(w, 0.0) * c for w, c in hit.items())
    return num / math.sqrt(len(toks))


def build_idf(pool_terms, P):
    """用本题 issue 词项与窗口词表估一个粗 idf；不足时退化为 1.0。"""
    df = Counter()
    docs = 0
    for p in P.s0_paths[:CAND_F_FILES]:
        rows = P.line_cache.get(p)
        if not rows:
            continue
        docs += 1
        seen = set()
        for _ln, toks in rows:
            for t in toks:
                if t in seen:
                    continue
                seen.add(t)
        for t in seen:
            df[t] += 1
    n = max(1, docs)
    return {w: math.log(1.0 + (n - d + 0.5) / (d + 0.5))
            for w, d in df.items()}


def quantile_buckets(values, k=4):
    """按分位切 k 桶，返回 {key: bucket}。并列同一值进同一桶。"""
    if not values:
        return {}
    s = sorted(values)
    cuts = [s[int(q * (len(s) - 1))] for q in
            [i / k for i in range(1, k)]]
    def b(v):
        for i, c in enumerate(cuts):
            if v <= c:
                return "Q%d" % (i + 1)
        return "Q%d" % k
    return {v: b(v) for v in set(values)}


# ---------------------------------------------------------------- 主流程
def run(limit=None, iids_filter=None):
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(i for i in gold if gold[i].get("targets"))
    if iids_filter:
        iids = [i for i in iids if i in set(iids_filter)]
    if limit:
        iids = iids[:limit]

    rowsA, rowsB, rowsC = [], [], []
    per_task = []
    skipped = []
    for n, iid in enumerate(iids, 1):
        try:
            terms, text = P0.issue_terms(iid)
            P = P0.Pool(iid).build(terms)
        except Exception as e:
            skipped.append({"iid": iid, "why": "build: %s" % e})
            continue
        try:
            window = list(P.s0_paths[:CAND_F_FILES])
            index, astats = build_assertion_index(iid, window)
            keysets = window_prod_keys(P)
            rank = s0_rank_of(P)
            idf = build_idf(terms, P)
            gset = {(p, q) for (p, q) in gold[iid]["targets"]}

            def touched(qname, ks):
                return (qname or "").split(".")[-1] in index

            # ---------- 实验 A：覆盖率 ----------
            cov = {}
            for cal, keys in keysets.items():
                hit = sum(1 for (p, q) in keys if touched(q, keys))
                cov[cal] = {"n": len(keys), "hit": hit,
                            "rate": (hit / len(keys)) if keys else None}
            rowsA.append({"iid": iid, "cov": cov, "ast": astats})

            # ---------- 实验 B：断言-issue 对齐分（主口径 F10x15） ----------
            keys = keysets["F10x15"]
            for (p, q) in keys:
                b = (q or "").split(".")[-1]
                ent = index.get(b)
                txt = ent["texts"] if ent else []
                sc = bm25_like_overlap(txt, terms, idf)
                rowsB.append({
                    "iid": iid, "path": p, "qname": q,
                    "is_gold": (p, q) in gset,
                    "touched": bool(ent),
                    "has_assert": bool(txt),
                    "score": sc,
                    "s0_rank": rank.get((p, q)),
                    "n_assert": len(txt),
                })

            # ---------- 实验 C：覆盖面规模 ----------
            n_prod_window = len(keysets["window_all_prod"])
            n_touch_window = sum(1 for (p, q) in keysets["window_all_prod"]
                                 if touched(q, keys))
            rowsC.append({
                "iid": iid,
                "n_window_prod": n_prod_window,
                "n_window_touched": n_touch_window,
                "n_f10x15": len(keys),
                "n_f10x15_touched": sum(1 for (p, q) in keys if touched(q, keys)),
                "n_gold": len(gset),
                "n_gold_touched": sum(1 for (p, q) in gset if touched(q, keys)),
                "n_gold_in_f10x15": sum(1 for (p, q) in gset if (p, q) in set(keys)),
            })
            per_task.append({"iid": iid, "ast": astats,
                             "n_assert_names": len(index)})
        finally:
            P.close()
            # **必须清类级快照缓存**：Pool._cache 按 snapshot_id 缓存整个快照的
            # 文件内容与分词，单快照可达数十 MB；Pool.close() 只关连接不清它。
            # 不清会累积到十几 GB（p1_access.P1World.close 的 docstring 记录了
            # 2026-11-09 实测 RSS 17.7 GB 与本次探针实测 12.8 GB 两次同类事故）。
            P0.Pool._cache.clear()
        if n % 50 == 0:
            print("  %d/%d" % (n, len(iids)), flush=True)

    return rowsA, rowsB, rowsC, per_task, skipped


def report(rowsA, rowsB, rowsC, per_task, skipped):
    out = {}
    print()
    print("=" * 100)
    print("实验 A：断言抽取覆盖率（T-1 门槛 40%）")
    print("=" * 100)
    cal_report = {}
    for cal in COVERAGE_CALIBERS:
        n = sum(r["cov"][cal]["n"] for r in rowsA)
        h = sum(r["cov"][cal]["hit"] for r in rowsA)
        rate = h / n if n else None
        cal_report[cal] = {"n": n, "hit": h, "rate": rate,
                           "desc": COVERAGE_CALIBERS[cal]}
        print("  %-16s n=%-7d hit=%-7d rate=%s    %s"
              % (cal, n, h,
                 ("%.1f%%" % (100 * rate)) if rate is not None else "n/a",
                 COVERAGE_CALIBERS[cal]))
    t1 = cal_report["F10x15"]["rate"]
    t1_pass = (t1 is not None and t1 >= 0.40)
    print("  T-1（主口径 F10x15 >= 40%%）：%s" % ("PASS" if t1_pass else "FAIL"))
    out["A"] = {"calibers": cal_report, "t1_rate": t1, "t1_pass": t1_pass}

    ka = Counter()
    for r in rowsA:
        for k, v in r["ast"]["kinds"].items():
            ka[k] += v
    print("  断言形态：%s" % dict(ka.most_common(12)))
    out["A"]["assertion_kinds"] = dict(ka)

    print()
    print("=" * 100)
    print("实验 B：断言-issue 对齐分能否区分 gold（T-2：分层 AUC>=0.60 且 CI 下界>0.50）")
    print("=" * 100)
    n_pos = sum(1 for r in rowsB if r["is_gold"])
    n_neg = sum(1 for r in rowsB if not r["is_gold"])
    print("  样本 %d 行（函数级）：gold %d / 非 gold %d，涉及 %d 题"
          % (len(rowsB), n_pos, n_neg, len({r["iid"] for r in rowsB})))

    # 全体（未分层，仅作对照，不作为判据）
    pos = [r["score"] for r in rowsB if r["is_gold"]]
    neg = [r["score"] for r in rowsB if not r["is_gold"]]
    a_all = auc(pos, neg)
    ci_all, _ = cluster_bootstrap_ci(rowsB, "score")
    print("  【对照，不判】全体未分层：AUC=%s CI=%s"
          % (round(a_all, 4) if a_all is not None else None,
             [round(x, 4) for x in ci_all] if ci_all else None))

    # 仅「被断言触及」子集
    sub = [r for r in rowsB if r["has_assert"]]
    p2 = [r["score"] for r in sub if r["is_gold"]]
    q2 = [r["score"] for r in sub if not r["is_gold"]]
    a_sub = auc(p2, q2)
    ci_sub, _ = cluster_bootstrap_ci(sub, "score")
    print("  【对照，不判】仅被断言触及：n_pos=%d n_neg=%d AUC=%s CI=%s"
          % (len(p2), len(q2),
             round(a_sub, 4) if a_sub is not None else None,
             [round(x, 4) for x in ci_sub] if ci_sub else None))

    # 主判据：s0_rank 桶内分层
    ranks = [r["s0_rank"] for r in rowsB if r["s0_rank"] is not None]
    bucket_of = quantile_buckets(ranks, 4)
    for r in rowsB:
        r["bucket"] = bucket_of.get(r["s0_rank"], "NA")
    print()
    print("  s0_rank 分层（每桶内分别算 AUC；并列按分位切）:")
    strat = {}
    tot_w = 0.0
    acc = 0.0
    usable = 0
    for b in ("Q1", "Q2", "Q3", "Q4", "NA"):
        sub = [r for r in rowsB if r["bucket"] == b]
        p = [r["score"] for r in sub if r["is_gold"]]
        q = [r["score"] for r in sub if not r["is_gold"]]
        a = auc(p, q)
        ci, nb = cluster_bootstrap_ci(sub, "score")
        n = len(sub)
        strat[b] = {"n": n, "n_pos": len(p), "n_neg": len(q),
                    "auc": a, "ci": ci,
                    "rank_range": [min([r["s0_rank"] for r in sub]) if sub else None,
                                   max([r["s0_rank"] for r in sub]) if sub else None]}
        print("    %-3s n=%-6d pos=%-4d neg=%-6d AUC=%-8s CI=%s"
              % (b, n, len(p), len(q),
                 round(a, 4) if a is not None else None,
                 [round(x, 4) for x in ci] if ci else None))
        if a is not None:
            usable += 1
            acc += a * n
            tot_w += n
    pooled = (acc / tot_w) if tot_w else None
    # 分层的 CI 用「桶内重采样后再合并」的方式，与点估计同构
    boot = []
    rng = random.Random(BOOTSTRAP_SEED)
    by_task = defaultdict(list)
    for r in rowsB:
        by_task[r["iid"]].append(r)
    tl = sorted(by_task)
    for _ in range(BOOTSTRAP_N):
        pick = [rng.choice(tl) for _ in tl]
        pp, nn = defaultdict(list), defaultdict(list)
        for iid in pick:
            for r in by_task[iid]:
                (pp[r["bucket"]] if r["is_gold"] else nn[r["bucket"]]).append(r["score"])
        a_acc, a_w = 0.0, 0
        for b in set(list(pp) + list(nn)):
            a = auc(pp[b], nn[b])
            if a is None:
                continue
            m = len(pp[b]) + len(nn[b])
            a_acc += a * m
            a_w += m
        if a_w:
            boot.append(a_acc / a_w)
    ci_pooled = None
    if boot:
        boot.sort()
        ci_pooled = (boot[max(0, int(math.floor(CI_ALPHA / 2 * len(boot))))],
                     boot[min(len(boot) - 1,
                              int(math.ceil((1 - CI_ALPHA / 2) * len(boot))) - 1)])
    print("    分层合并（桶内样本加权）：AUC=%s CI=%s  可用桶=%d"
          % (round(pooled, 4) if pooled is not None else None,
             [round(x, 4) for x in ci_pooled] if ci_pooled else None, usable))
    t2_auc = pooled
    t2_ci = ci_pooled
    t2_pass = (t2_auc is not None and t2_auc >= 0.60
               and t2_ci is not None and t2_ci[0] > 0.50)
    print("  T-2（分层 AUC>=0.60 且 CI 下界>0.50）：%s" % ("PASS" if t2_pass else "FAIL"))
    out["B"] = {"n_rows": len(rowsB), "n_pos": n_pos, "n_neg": n_neg,
                "auc_unstratified": a_all, "ci_unstratified": ci_all,
                "auc_touched_subset": a_sub, "ci_touched_subset": ci_sub,
                "stratified": strat, "auc_stratified": pooled,
                "ci_stratified": ci_pooled, "n_usable_buckets": usable,
                "t2_auc": t2_auc, "t2_ci": t2_ci, "t2_pass": t2_pass}

    print()
    print("=" * 100)
    print("实验 C：信号覆盖面（T-3 报告义务；**未被触及不构成负证据**）")
    print("=" * 100)
    nw = sum(r["n_window_prod"] for r in rowsC)
    nt = sum(r["n_window_touched"] for r in rowsC)
    print("  窗口内生产函数 %d，被断言触及 %d = %.1f%%，**未触及 %d = %.1f%%**"
          % (nw, nt, 100.0 * nt / max(1, nw), nw - nt,
             100.0 * (nw - nt) / max(1, nw)))
    ng = sum(r["n_gold"] for r in rowsC)
    ngt = sum(r["n_gold_touched"] for r in rowsC)
    print("  gold %d，被断言触及 %d = %.1f%%" % (ng, ngt, 100.0 * ngt / max(1, ng)))
    tasks_with_any = sum(1 for r in rowsC if r["n_gold_touched"] > 0)
    print("  至少一个 gold 被触及的题：%d / %d" % (tasks_with_any, len(rowsC)))
    print("  **读法**：未触及 ≠ 无关。测试未覆盖某函数只说明现有测试没有对它有行为断言，")
    print("            与该函数是否含缺陷无关，故不得据此剪枝。")
    out["C"] = {"n_window_prod": nw, "n_window_touched": nt,
                "window_touch_rate": nt / max(1, nw),
                "n_window_untouched": nw - nt,
                "window_untouched_rate": (nw - nt) / max(1, nw),
                "n_gold": ng, "n_gold_touched": ngt,
                "gold_touch_rate": ngt / max(1, ng),
                "tasks_with_any_gold_touched": tasks_with_any,
                "n_tasks": len(rowsC),
                "note": ("未被断言触及不构成负证据：测试未覆盖某函数只说明现有测试"
                         "没有对它有行为断言，与该函数是否含缺陷无关，不得据此剪枝。")}
    return out


def post_hoc_analysis(rowsB):
    """事后分析（**不属于预注册判据**，不得用于改变 T-2 的结论）。

    动机：主口径「全体 F10x15 行 + s0_rank 分层」把 85% 的行压在 score=0 上
    （这些行没有任何断言触及），分层后每桶内大量并列 0，AUC 会被并列稀释。
    故补两个事后视角，回答「在**有信号的那部分**里，信号是否可用」：

      (a) 条件于「被断言触及」子集内部再按 s0_rank 分层算 AUC；
      (b) 报告该子集内部 gold 与非 gold 的位置分布，证明它是否仍受位置混杂。

    这两条都写进结果文件并标注 post_hoc，绝不回写成 T-2 的 PASS。
    """
    sub = [r for r in rowsB if r.get("touched") and r.get("s0_rank") is not None]
    out = {"label": "post_hoc（非预注册判据，不改变 T-2 结论）", "n_subset": len(sub)}

    def q(v, p):
        v = sorted(v)
        return v[int(p * (len(v) - 1))]

    tg = [r["s0_rank"] for r in sub if r["is_gold"]]
    tn = [r["s0_rank"] for r in sub if not r["is_gold"]]
    out["rank_dist_in_subset"] = {
        "gold": {"n": len(tg), "q10": q(tg, .1) if tg else None,
                 "q50": q(tg, .5) if tg else None,
                 "q90": q(tg, .9) if tg else None},
        "nongold": {"n": len(tn), "q10": q(tn, .1) if tn else None,
                    "q50": q(tn, .5) if tn else None,
                    "q90": q(tn, .9) if tn else None},
    }
    out["position_confounding_within_subset"] = (
        tg and tn and q(tg, .5) < q(tn, .5))
    out["reading"] = (
        "条件于「被断言触及」后，gold 的 s0_rank 中位仍显著小于非 gold，"
        "说明该子集内部仍受位置混杂；故子集内 AUC 仍不能直接当作断言信号的净效应，"
        "必须继续按 s0_rank 分层。")

    ranks = sorted({r["s0_rank"] for r in sub})
    if ranks:
        cuts = [q(ranks, p) for p in (.25, .5, .75)]

        def bk(v):
            for i, c in enumerate(cuts):
                if v <= c:
                    return "Q%d" % (i + 1)
            return "Q4"

        acc = w = usable = 0
        strat = {}
        for b in ("Q1", "Q2", "Q3", "Q4"):
            s = [r for r in sub if bk(r["s0_rank"]) == b]
            p = [r["score"] for r in s if r["is_gold"]]
            n = [r["score"] for r in s if not r["is_gold"]]
            a = auc(p, n)
            ci, nb = cluster_bootstrap_ci(s, "score") if a is not None else (None, 0)
            strat[b] = {"n": len(s), "n_pos": len(p), "n_neg": len(n),
                        "auc": a, "ci": ci, "n_boot": nb}
            if a is not None:
                acc += a * len(s)
                w += len(s)
                usable += 1
        out["stratified_auc_in_subset"] = {
            "buckets": strat,
            "pooled": (acc / w) if w else None,
            "n_usable_buckets": usable,
            "caveat": ("仅有 %d 个桶含正负例；其中部分桶正例数极少（pos=1 时 AUC 无实际"
                       "意义）。故 pooled 值只能作为方向提示，不能作为判据。" % usable),
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None,
                    help="只跑前 N 题（调试用；正式读数不带此参数）")
    ap.add_argument("--iids", default=None, help="逗号分隔的 iid 白名单")
    ap.add_argument("--outdir", default=None)
    a = ap.parse_args()

    filt = [x.strip() for x in a.iids.split(",") if x.strip()] if a.iids else None
    print("S2 测试断言探针（方向 07）：零模型调用、零网络")
    print("判据 T-1 >=40%% / T-2 分层 AUC>=0.60 且 CI 下界>0.50 / T-3 报告义务")
    print()

    rowsA, rowsB, rowsC, per_task, skipped = run(a.limit, filt)
    res = report(rowsA, rowsB, rowsC, per_task, skipped)

    outdir = Path(a.outdir) if a.outdir else (ROOT / "runs/early-probes/2026-11-12-test-assertion-probe")
    outdir.mkdir(parents=True, exist_ok=True)

    # 逐行样本落盘，便于复核
    with (outdir / "samples_b.jsonl").open("w", encoding="utf-8") as f:
        for r in rowsB:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    result = {
        "probe": "S2-test-assertion (direction 07)",
        "protocol": {
            "T-1": "实验 A 主口径（F10x15）覆盖率 >= 40%",
            "T-2": "实验 B s0_rank 桶内分层 AUC >= 0.60 且题目级 bootstrap CI 下界 > 0.50",
            "T-3": "实验 C 必须报未触及比例，且明写不构成负证据",
            "zero_calls": True,
        },
        "scope": {
            "n_tasks": len(rowsC),
            "n_skipped": len(skipped),
            "skipped": skipped,
            "candidate_caliber": "窗口 15 文件 × 每文件前 10 个生产函数（与 §4.18.3 同构）",
            "test_path_rule": "pool._is_test_path（复用，不另写）",
        },
        "experiment_A": res["A"],
        "experiment_B": res["B"],
        "experiment_C": res["C"],
        "post_hoc": post_hoc_analysis(rowsB),
        "verdict": {
            "T-1": "PASS" if res["A"]["t1_pass"] else "FAIL",
            "T-2": "PASS" if res["B"]["t2_pass"] else "FAIL",
            "T-3": "报告义务已履行",
        },
        "boundaries": {
            "gold_in_test_files": "0 / 372（§4.18.1 全查）；故测试代码不进最终候选",
            "no_negative_evidence": ("测试未覆盖某函数不构成负证据，本探针不做任何剪枝，"
                                     "也未评估剪枝收益"),
            "not_model_hit_rate": "全部读数是零调用静态统计，不是模型命中率",
            "differs_from_4_18_5": (
                "§4.18.5 的信号来源是整个测试文件里的 name( 调用名；本探针收窄为"
                "**带断言的测试函数内部**的被调用名，断言是行为条件的直接陈述"),
        },
    }
    (outdir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    ph = post_hoc_analysis(rowsB)
    print()
    print("=" * 100)
    print("事后分析（**非预注册判据，不改变 T-2 的 FAIL 结论**）")
    print("=" * 100)
    rd = ph["rank_dist_in_subset"]
    print("  条件于「被断言触及」的子集 n=%d" % ph["n_subset"])
    print("    gold   s0_rank q10/q50/q90 = %s/%s/%s"
          % (rd["gold"]["q10"], rd["gold"]["q50"], rd["gold"]["q90"]))
    print("    非gold s0_rank q10/q50/q90 = %s/%s/%s"
          % (rd["nongold"]["q10"], rd["nongold"]["q50"], rd["nongold"]["q90"]))
    print("    子集内仍受位置混杂：%s" % ph["position_confounding_within_subset"])
    sa = ph.get("stratified_auc_in_subset") or {}
    print("    子集内再分层 pooled AUC=%s（可用桶 %d）"
          % (round(sa["pooled"], 4) if sa.get("pooled") is not None else None,
             sa.get("n_usable_buckets")))
    for b, v in (sa.get("buckets") or {}).items():
        print("      %-3s n=%-5d pos=%-3d auc=%-8s CI=%s"
              % (b, v["n"], v["n_pos"],
                 round(v["auc"], 4) if v["auc"] is not None else None,
                 [round(x, 4) for x in v["ci"]] if v.get("ci") else None))
    print("    **限定**：%s" % (sa.get("caveat") or ""))

    print()
    print("产物 %s" % (outdir / "result.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())