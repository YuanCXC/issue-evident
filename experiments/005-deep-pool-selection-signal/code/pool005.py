"""实验 005：深层候选池冻结 + 全部候选选择方法（单次确定性生成，不调参）。

严格按 experiments/005-deep-pool-selection-signal/README.md（v3）执行：
  * 候选池 U_L = B0@L ∪ B1@L ∪ B2@L ∪ B3@L，L ∈ {20,50,100,200}，构造后**完全冻结**；
  * 12 个方法（R1–R5、V1–V5、M1、M2）只能从同一个 U_L 里选 20 个，不得新增候选；
    Q4「新增候选数 = 0」由「选择器只返回池内下标」这一实现形式结构性保证 + 运行期断言；
  * 6 类静态评分视角逐候选落盘，供审计与成本统计；
  * 零生成式调用（断言）。

红线：
  * 只读 data/ 与 runs/early-probes/002 的标签；真实 gold 只用于事后评分，**不进入任何选择器**；
  * 不执行仓库代码、不装依赖、不联网、不训练模型。

用法：
  python pool005.py --outdir runs/early-probes/005/<ts>-<hash> --workers 10
  python pool005.py --outdir scratch/tmp005 --limit 5          # 冒烟
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from importlib.machinery import SourceFileLoader
from multiprocessing import Pool

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
C004 = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

# 逐字复用 004 的分词/BM25/RRF 实现，保证「四路检索构造不变」
cov = SourceFileLoader("coverage004", C004).load_module()
tokenize_text = cov.tokenize_text
tokenize_lines = cov.tokenize_lines
slice_tokens = cov.slice_tokens
BM25 = cov.BM25
rrf = cov.rrf

# ---- 预注册冻结常量（v3，跑前写死，不得调整）----
K_OUT = 20                  # 最终函数预算
LS = (20, 50, 100, 200)     # 候选池深度
K_POOL = 200                # 每路候选保留深度（= max(LS)）
L_MAIN = 200
L_AUX = 100
TOP10 = cov.TOP10           # B0 / B3 的文件预算 = 10
K2_FILES = cov.K2_FILES     # B2 的文件预算 = 50
LAM = 0.7                   # M1 的 λ，禁止调参
M2_MAX_SEG = 8              # M2 的片段上限，禁止调参
RRF_K = 60                  # R3 的 RRF 常数，与 004 一致
GEN_CALLS = 0               # 生成式调用计数器：必须恒为 0

V_KEYS = ("bm25", "fileagg", "path", "symbol", "prf", "char")
METHODS = ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5", "M1", "M2")
WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
NONALNUM = re.compile(r"[^a-z0-9]+")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def gram_units(s: str):
    """一个字符串 -> 用于字符片段比较的基本单元集合。

    同时给出「去掉分隔符的整词」与「驼峰/下划线切分后的子词」，
    这样 `get_user` 与 `getuser` 在两侧都能对齐（这正是 V5 要补的 BM25 分词盲区）。
    """
    units = set()
    for w in WORD.findall(s):
        n = NONALNUM.sub("", w.lower())
        if n:
            units.add(n)
    units |= set(tokenize_text(s))
    return units


def grams_of(units, ns=(3, 4, 5)):
    g = set()
    for u in units:
        for n in ns:
            for i in range(len(u) - n + 1):
                g.add(u[i:i + n])
    return g


def key_sha(keys):
    h = hashlib.sha1()
    for p, q in sorted(keys):
        h.update(f"{p}\x00{q}\n".encode())
    return h.hexdigest()[:16]


def minmax(xs):
    if not xs:
        return []
    lo, hi = min(xs), max(xs)
    rng = (hi - lo) or 1.0
    return [(x - lo) / rng for x in xs]


def pool_at(pool, L):
    """U_L：任一检索路在深度 L 内出现过的候选，按池内固定顺序返回下标。"""
    return [i for i in range(len(pool)) if any(0 < r <= L for r in pool[i]["r"])]


def finalize(ordered, all_idx):
    """去重 + 截断到 K_OUT，不足时按池内固定顺序补齐。保证输出恰好 K_OUT 个池内下标。"""
    out, seen = [], set()
    for i in ordered:
        if i not in seen:
            seen.add(i)
            out.append(i)
            if len(out) == K_OUT:
                return out
    for i in all_idx:
        if i not in seen:
            seen.add(i)
            out.append(i)
            if len(out) == K_OUT:
                return out
    return out


# ---------------------------------------------------------------------------
# 12 个选择器：输入恒为「池 + 深度 L」，输出恒为池内下标
# ---------------------------------------------------------------------------
def sel_r1(pool, L, *_):
    """R1 S0-rank：按 B0 的文件序→文件内函数序。"""
    idx = pool_at(pool, L)
    idx.sort(key=lambda i: (pool[i]["r"][0] or 10 ** 9, i))
    return finalize(idx, pool_at(pool, L))


def sel_r2(pool, L, *_):
    """R2 S1-rank：按全仓 BM25-函数体分数降序。"""
    idx = pool_at(pool, L)
    idx.sort(key=lambda i: (-pool[i]["s"][0], i))
    return finalize(idx, pool_at(pool, L))


def sel_r3(pool, L, *_):
    """R3 RRF-4：池内四路名次的倒数排名融合（k=60）。"""
    alli = pool_at(pool, L)
    sc = {}
    for i in alli:
        s = 0.0
        for r in pool[i]["r"]:
            if 0 < r <= L:
                s += 1.0 / (RRF_K + r)
        sc[i] = s
    idx = sorted(alli, key=lambda i: (-sc[i], i))
    return finalize(idx, alli)


def sel_r4(pool, L, *_):
    """R4 File-first：先按文件最高函数分排文件，再逐文件输出函数。"""
    alli = pool_at(pool, L)
    best, order = {}, {}
    for i in alli:
        p = pool[i]["p"]
        s = pool[i]["s"][0]
        if p not in best or s > best[p]:
            best[p] = s
            order[p] = i
    files = sorted(best, key=lambda p: (-best[p], order[p]))
    by_file = {}
    for i in alli:
        by_file.setdefault(pool[i]["p"], []).append(i)
    idx = []
    for p in files:
        idx.extend(sorted(by_file[p], key=lambda i: (-pool[i]["s"][0], i)))
    return finalize(idx, alli)


def sel_r5(pool, L, *_):
    """R5 File-balanced：按 R1 的文件序轮转分配 20 个名额。"""
    alli = pool_at(pool, L)
    file_first = {}
    for i in alli:
        r0 = pool[i]["r"][0] or 10 ** 9
        cur = file_first.get(pool[i]["p"])
        if cur is None or r0 < cur:
            file_first[pool[i]["p"]] = r0
    files = sorted(file_first, key=lambda p: (file_first[p], p))
    by_file = {}
    for i in alli:
        by_file.setdefault(pool[i]["p"], []).append(i)
    for p in files:
        by_file[p].sort(key=lambda i: (pool[i]["r"][0] or 10 ** 9, i))
    idx = []
    rr = 0
    while len(idx) < K_OUT and rr < K_POOL:
        added = False
        for p in files:
            lst = by_file[p]
            if rr < len(lst):
                idx.append(lst[rr])
                added = True
                if len(idx) == K_OUT:
                    break
        if not added:
            break
        rr += 1
    return finalize(idx, alli)


def _sel_by_view(k):
    def f(pool, L, *_):
        alli = pool_at(pool, L)
        idx = sorted(alli, key=lambda i: (-pool[i]["s"][k], i))
        return finalize(idx, alli)
    return f


def sel_m1(pool, L, cand_tok):
    """M1：相关性门控的冗余惩罚（MMR 变体，λ=0.7 写死）。

    i* = argmax_{i∉S} [ λ·s_i − (1−λ)·max_{j∈S} sim(i,j) ]
    sim(i,j) = 0.5·Jaccard(body_i, body_j) + 0.5·1[same_file]
    """
    LAM_ = LAM
    alli = pool_at(pool, L)
    if len(alli) <= K_OUT:
        return finalize(alli, alli)
    rel = minmax([pool[i]["s"][0] for i in alli])
    score = dict(zip(alli, rel))
    # 增量维护 max_sim，避免 O(n^2) 每轮重算
    max_sim = {i: 0.0 for i in alli}
    chosen = []
    cand = list(alli)
    while len(chosen) < K_OUT and cand:
        if not chosen:
            i_star = max(cand, key=lambda i: (LAM_ * score[i], -i))
        else:
            i_star = max(cand, key=lambda i: (LAM_ * score[i] - (1 - LAM_) * max_sim[i], -i))
        chosen.append(i_star)
        cand.remove(i_star)
        if chosen:
            pj, tj = pool[i_star]["p"], cand_tok[i_star]
            for i in cand:
                if pool[i]["p"] == pj:
                    sim = 0.5 * 1.0 + 0.5 * 1.0
                else:
                    ti = cand_tok[i]
                    inter = len(ti & tj)
                    uni = len(ti | tj) if (ti or tj) else 1
                    sim = 0.5 * (inter / uni)
                if sim > max_sim[i]:
                    max_sim[i] = sim
    return finalize(chosen, alli)


def split_segments(ps: str):
    """M2 的固定切分规则：按空行分段；>8 段取最长 8 段；<2 段退化为整段。"""
    parts = [s.strip() for s in re.split(r"\n\s*\n", ps or "") if s.strip()]
    if len(parts) < 2:
        return [ps or ""], True
    if len(parts) > M2_MAX_SEG:
        parts = sorted(parts, key=lambda s: (-len(s), s))[:M2_MAX_SEG]
    return parts, False


def sel_m2(pool, L, cand_tok, seg_terms):
    """M2：issue 分段覆盖（等权边际覆盖，片段数 ≤8 写死）。"""
    alli = pool_at(pool, L)
    if len(alli) <= K_OUT:
        return finalize(alli, alli)
    if not seg_terms:
        return finalize(alli, alli)
    bm = BM25([Counter(cand_tok[i]) for i in alli],
              [max(1, len(cand_tok[i])) for i in alli])
    segs = []
    for terms in seg_terms:
        raw = bm.score_query(terms)
        segs.append(minmax(raw))
    # alli 内位置 -> 候选下标 与 反向映射
    pos_of = {i: n for n, i in enumerate(alli)}
    # 等权
    covered = [0.0] * len(segs)
    chosen, cand = [], list(alli)
    while len(chosen) < K_OUT and cand:
        best, best_val = None, None
        for cpos, i in enumerate(cand):
            p_i = pos_of[i]
            gain = 0.0
            for k in range(len(segs)):
                v = segs[k][p_i]
                if v > covered[k]:
                    gain += v - covered[k]
            if best_val is None or gain > best_val:
                best, best_val = cpos, gain
        i_star = cand.pop(best)
        chosen.append(i_star)
        p_star = pos_of[i_star]
        for k in range(len(segs)):
            if segs[k][p_star] > covered[k]:
                covered[k] = segs[k][p_star]
    return finalize(chosen, alli)


# ---------------------------------------------------------------------------
# 单题处理
# ---------------------------------------------------------------------------
_CON = None


def _init_worker(db_path):
    global _CON
    _CON = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)


def process_one(job):
    (iid, repo, base, q_terms, gold_list, n_gold_files, ps_text) = job
    gold = {(p, q) for p, q in gold_list}
    cur = _CON.cursor()
    t0 = time.time()

    r = cur.execute("SELECT snapshot_id FROM snapshots WHERE repo=? AND base_commit=?",
                    (repo, base)).fetchone()
    if not r:
        return {"iid": iid, "error": "no_snapshot"}
    sid = r[0]

    files = cur.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'", (sid,)).fetchall()
    units = cur.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e ON e.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')", (sid,)).fetchall()
    if not files:
        return {"iid": iid, "error": "no_py_files"}

    paths, file_counters, file_lengths, path_counters, line_cache = [], [], [], [], {}
    units_by_path = {}
    chars_files = 0
    for path, pj in units:
        units_by_path.setdefault(path, []).append(json.loads(pj))
    for path, pj in files:
        try:
            content = json.loads(pj).get("content") or ""
        except Exception:
            continue
        if not content:
            continue
        rows_ln = tokenize_lines(content)
        if not rows_ln:
            continue
        chars_files += len(content)
        all_toks = [t for _, toks in rows_ln for t in toks]
        paths.append(path)
        line_cache[path] = rows_ln
        file_counters.append(Counter(all_toks))
        file_lengths.append(len(all_toks))
        path_counters.append(Counter(tokenize_text(path)))
    if not paths:
        return {"iid": iid, "error": "no_text"}

    path_to_idx = {p: i for i, p in enumerate(paths)}
    qset = set(q_terms)
    t_retr = time.time()

    # --- S0 文件检索：四视图 + RRF，与 001/004 逐条一致 ---
    bm1 = BM25(file_counters, file_lengths)
    s1 = bm1.score_query(q_terms)
    rank1 = sorted(range(len(paths)), key=lambda i: (-s1[i], i))

    bm2 = BM25([Counter({t: 3 * c for t, c in pc.items()}) for pc in path_counters],
               [max(1, 3 * sum(pc.values())) for pc in path_counters])
    s2 = bm2.score_query(q_terms)
    rank2 = sorted(range(len(paths)), key=lambda i: (-s2[i], i))

    sym_score = [0.0] * len(paths)
    for path, u_list in units_by_path.items():
        i = path_to_idx.get(path)
        if i is None:
            continue
        for u in u_list:
            toks = set(tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym_score[i] += len(toks & qset)
    rank3 = sorted(range(len(paths)), key=lambda i: (-sym_score[i], i))

    prf_terms_f = list(q_terms)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in file_counters[i].items():
            if t in qset:
                continue
            if t in bm1.idf:
                extra[t] += bm1.idf[t] * c
    prf_terms_f.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf_terms_f)
    rank4 = sorted(range(len(paths)), key=lambda i: (-s4[i], i))

    s0_rank = rrf([rank1, rank2, rank3, rank4])
    s0_paths = [paths[i] for i in s0_rank]

    # --- 函数文档（全仓）---
    fn_meta, fn_counters, fn_tokens = [], [], []
    for path, u_list in units_by_path.items():
        rows_ln = line_cache.get(path)
        if not rows_ln:
            continue
        for u in u_list:
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                continue
            body = slice_tokens(rows_ln, s, e)
            qn = u.get("qualified_name") or u.get("symbol") or ""
            toks = tokenize_text(qn) * 2 + body
            if not toks:
                continue
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(Counter(toks))
            fn_tokens.append(set(body))
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    bmf = BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    global_rank = [(fn_meta[i][0], fn_meta[i][1]) for i in order]

    # --- 四路候选（与 004 逐字一致）---
    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    B0 = [x for x in global_rank if x[0] in top10]
    B1 = global_rank
    B2 = [x for x in global_rank if x[0] in top50]
    per_file = {}
    for x in global_rank:
        if x[0] in top10:
            per_file.setdefault(x[0], []).append(x)
    B3 = []
    rr = 0
    while len(B3) < K_POOL and rr < 500:
        added = False
        for p in s0_paths[:TOP10]:
            lst = per_file.get(p)
            if lst and rr < len(lst):
                B3.append(lst[rr])
                added = True
        if not added:
            break
        rr += 1

    t_retr = time.time() - t_retr

    # --- 池：四路并集（004 只用了三路，本实验按 README §4 补齐 B3）---
    lsts = {"B0": B0[:K_POOL], "B1": B1[:K_POOL], "B2": B2[:K_POOL], "B3": B3[:K_POOL]}
    rk = {}
    for name in ("B0", "B1", "B2", "B3"):
        m = {}
        for pos, k in enumerate(lsts[name]):
            m.setdefault(k, pos + 1)
        rk[name] = m
    pool_keys, seen = [], set()
    for name in ("B0", "B1", "B2", "B3"):
        for k in lsts[name]:
            if k not in seen:
                seen.add(k)
                pool_keys.append(k)

    key_first = {}
    for i, (p, q, _) in enumerate(fn_meta):
        key_first.setdefault((p, q), i)

    # --- 6 类静态评分视角（只给已有候选打分，不新增候选）---
    t_score = time.time()
    extra_f = Counter()
    for i in order[:5]:
        for t, c in fn_counters[i].items():
            if t in qset or t not in bmf.idf:
                continue
            extra_f[t] += bmf.idf[t] * c
    prf_terms_fn = list(q_terms) + [t for t, _ in extra_f.most_common(10)]
    sf_prf = bmf.score_query(prf_terms_fn)

    # 路径 IDF（与 S0 视图 2 同一 df 口径，逐字复用 bm2.idf）
    pidf = bm2.idf
    n_funcs_in_file = Counter(p for p, _, _ in fn_meta)

    # 字符片段：池内 name-gram 的 idf
    name_units = [gram_units(pool_keys[j][1]) for j in range(len(pool_keys))]
    name_grams = [grams_of(u) for u in name_units]
    issue_grams = grams_of(gram_units(ps_text))
    gdf = Counter()
    for gs in name_grams:
        for g in gs:
            gdf[g] += 1
    n_cand = max(1, len(name_grams))
    gidf = {g: math.log(1 + (n_cand - df + 0.5) / (df + 0.5)) for g, df in gdf.items()}

    cands, cand_tok = [], []
    for j, key in enumerate(pool_keys):
        p, q = key
        i = key_first[key]
        den = sum(gidf.get(g, 0.0) for g in name_grams[j])
        inter = name_grams[j] & issue_grams
        char_sc = (sum(gidf.get(g, 0.0) for g in inter) / den) if den > 0 else 0.0
        cands.append({
            "p": p, "q": q,
            "r": [rk["B0"].get(key, 0), rk["B1"].get(key, 0),
                  rk["B2"].get(key, 0), rk["B3"].get(key, 0)],
            "s": [
                round(sf[i], 6),                                              # bm25（函数体）
                round((s1[path_to_idx[p]] / n_funcs_in_file[p])
                      if p in path_to_idx else 0.0, 6),                       # fileagg
                round(sum(pidf[t] for t in (set(tokenize_text(p)) & qset)), 6),  # path
                round(2.0 * len(set(tokenize_text(q)) & qset), 6),            # symbol
                round(sf_prf[i], 6),                                          # prf
                round(char_sc, 6),                                            # char n-gram
            ],
        })
        cand_tok.append(fn_tokens[i])
    chars_bodies = sum(len(t) for t in cand_tok)
    t_score = time.time() - t_score

    # --- 12 个方法 × 4 个 L（只读池，不新增候选）---
    t_sel = time.time()
    segs, degenerate = split_segments(ps_text)
    seg_terms = [tokenize_text(s) for s in segs]
    pool_sha_before = key_sha([(c["p"], c["q"]) for c in cands])

    sel = {}
    for m in METHODS:
        sel[m] = {}
        for L in LS:
            if m == "R1":
                out = sel_r1(cands, L)
            elif m == "R2":
                out = sel_r2(cands, L)
            elif m == "R3":
                out = sel_r3(cands, L)
            elif m == "R4":
                out = sel_r4(cands, L)
            elif m == "R5":
                out = sel_r5(cands, L)
            elif m == "V1":
                out = _sel_by_view(1)(cands, L)
            elif m == "V2":
                out = _sel_by_view(2)(cands, L)
            elif m == "V3":
                out = _sel_by_view(3)(cands, L)
            elif m == "V4":
                out = _sel_by_view(4)(cands, L)
            elif m == "V5":
                out = _sel_by_view(5)(cands, L)
            elif m == "M1":
                out = sel_m1(cands, L, cand_tok)
            else:
                out = sel_m2(cands, L, cand_tok, seg_terms)
            assert all(0 <= i < len(cands) for i in out), "选择器越界：出现了池外候选"
            sel[m][str(L)] = out

    # Q4 结构性断言：选定结果全部落在池内，且池未被修改
    pool_sha_after = key_sha([(c["p"], c["q"]) for c in cands])
    assert pool_sha_before == pool_sha_after, "候选池在选择过程中被修改"
    t_sel = time.time() - t_sel

    pool_sizes = {str(L): len(pool_at(cands, L)) for L in LS}
    return {
        "iid": iid, "repo": repo, "snapshot_id": sid,
        "n_gold": len(gold), "n_gold_files": n_gold_files,
        "gold": sorted([list(x) for x in gold]),
        "m2_degenerate": degenerate,
        "pool_size": pool_sizes,
        "pool_sha": {str(L): key_sha([(cands[i]["p"], cands[i]["q"])
                                      for i in pool_at(cands, L)]) for L in LS},
        "n_functions": len(fn_meta),
        "cands": cands,
        "sel": sel,
        "cost": {
            "wall_s": round(time.time() - t0, 3),
            "t_retrieval_s": round(t_retr, 3),
            "t_scoring6_s": round(t_score, 3),
            "t_selection_s": round(t_sel, 3),
            "chars_files": chars_files,
            "n_body_tokens_in_pool": chars_bodies,
            "gen_calls": GEN_CALLS,
        },
    }


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outfile", default="per_task.jsonl")
    ap.add_argument("--eval-set", default="main",
                    choices=["main", "lite300", "all"],
                    help="评测集口径。main = 全量 2,294 中 2<=m<=20（1,061 题）；"
                         "lite300 = SWE-bench Lite 300 官方名单（**最终实验口径**）；"
                         "all = 全量 m=1..20（2,219 题）。候选池与算法完全不变。")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            rows[d["instance_id"]] = d

    lite_ids = None
    if args.eval_set == "lite300":
        # 官方名单是 JSON 对象（含 instance_ids 数组），不是 JSONL
        obj = json.load(open(LITE, encoding="utf-8"))
        lite_ids = set(obj["instance_ids"])
        if len(lite_ids) != obj.get("count", len(lite_ids)):
            raise SystemExit("Lite 名单自称题数与 instance_ids 长度不一致")
        # 官方名单必须与 002 的标签子集一致，否则口径不可信
        lab_lite = {i for i in labels if i in lite_ids}
        if len(lab_lite) != len(lite_ids):
            raise SystemExit(f"Lite 名单 {len(lite_ids)} 题，但 002 标签只覆盖 {len(lab_lite)} 题")
        print(f"[main] Lite 300 名单 {len(lite_ids)} 题，全部有标签 ✅", flush=True)

    jobs = []
    for iid, rec in labels.items():
        if lite_ids is not None and iid not in lite_ids:
            continue
        m = rec["m"]["S1"]
        # main: 只取 2<=m<=20；lite300: 取 m>=1（Lite 无 m>20，另有 m=0 单列）
        if args.eval_set == "main" and not (2 <= m <= K_OUT):
            continue
        if args.eval_set == "lite300" and m < 1:
            continue
        if args.eval_set == "all" and not (1 <= m <= K_OUT):
            continue
        g = [tuple(x) for x in rec["targets"]["S1"]]
        src = rows.get(iid)
        if not src or not g:
            continue
        jobs.append((iid, rec["repo"], src["base_commit"],
                     tokenize_text(src.get("problem_statement") or ""),
                     g, rec["n_gold_files"],
                     src.get("problem_statement") or ""))
    jobs.sort(key=lambda x: x[0])
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"[main] eval-set={args.eval_set}，待处理 {len(jobs)} 题", flush=True)

    cfg = {
        "experiment": "005-deep-pool-selection-signal",
        "prereg": "experiments/005-deep-pool-selection-signal/README.md (v3)",
        "eval_set": args.eval_set,
        "K_OUT": K_OUT, "LS": list(LS), "L_MAIN": L_MAIN, "L_AUX": L_AUX,
        "K_POOL": K_POOL, "TOP10": TOP10, "K2_FILES": K2_FILES,
        "LAMBDA_M1": LAM, "M2_MAX_SEG": M2_MAX_SEG, "RRF_K": RRF_K,
        "pool_rule": "U_L = B0@L | B1@L | B2@L | B3@L (dedup, frozen)",
        "view_keys": list(V_KEYS), "methods": list(METHODS),
        "n_jobs": len(jobs), "gen_calls": GEN_CALLS,
        "gold_key": "S1",
    }
    json.dump(cfg, open(os.path.join(args.outdir, "frozen_config.json"), "w",
                        encoding="utf-8"), ensure_ascii=False, indent=1)

    out = os.path.join(args.outdir, args.outfile)
    t0 = time.time()
    n_done = 0
    errs = Counter()
    with Pool(args.workers, initializer=_init_worker, initargs=(DB,)) as pool, \
            open(out, "w", encoding="utf-8") as fo:
        for res in pool.imap_unordered(process_one, jobs, chunksize=4):
            if "error" in res:
                errs[res["error"]] += 1
            fo.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
            n_done += 1
            if n_done % 100 == 0 or n_done == len(jobs):
                el = time.time() - t0
                print(f"  [{n_done}/{len(jobs)}] el={el/60:.1f}m "
                      f"eta={el/n_done*(len(jobs)-n_done)/60:.1f}m err={dict(errs)}",
                      flush=True)
    print(f"[main] done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)
    print(f"[main] errors: {dict(errs)}", flush=True)
    assert GEN_CALLS == 0


if __name__ == "__main__":
    main()
