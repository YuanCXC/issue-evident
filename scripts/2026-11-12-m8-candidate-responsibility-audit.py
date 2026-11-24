# -*- coding: utf-8 -*-
"""候选责任审计：59 道困难任务的词项 / 四路 / 位置 / 结构归因。

回答的问题全部可机械判定，不靠推测：

  A 集合口径  300 题的 gold 文件在四种「窗口」定义下各落在哪，
              并说明 59 这个数是哪一种窗口定义下的产物
  B 融合归因  top1 与 gold 在四路 RRF 里的得分差由哪一路贡献；
              留一消融后 gold 与 top1 的名次怎么变
              （用户纠正：s0_paths[0] 是四路融合第一名，不是内容 BM25 第一名，
                故必须同时审计单路得分与融合名次，不能把内容 BM25 的分解
                直接当成融合排序的解释）
  C 词项归因  内容 BM25 的得分差由哪些词贡献；这些词在 issue 里来自哪一段
  D 位置归因  这些词在 top1 与 gold 的源码里落在什么位置
              （注释 / 字符串 / import / 函数签名 / 调用 / 实现体）
  E 分层画像  按「top1 文件是否含 gold 函数」分层：
              纯干扰层（top1 完全不含 gold 函数）与排序错位层（含但顺序错）
  F 错误类型  把可观测量组合成互斥类型，给分布，不给单题定制规则

只读 S1 口径 gold 作标签，不读 patch / test_patch / FAIL_TO_PASS。零模型调用。
"""
import argparse
import ast
import io
import json
import math
import re
import sqlite3
import sys
import time
import tokenize as T
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import multiquery as MQ
import p1_access as P1
import pool as P0

WINDOW = 15
TOPN_TERM = 12
K1, B = 1.2, 0.75

WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ROLES = ("comment", "string", "import", "signature", "call", "code")


# --------------------------------------------------------------------------
# 内容存取：pool 只缓存分词结果，不缓存原文；位置归因需要原文
# --------------------------------------------------------------------------
class ContentStore:
    """按 (snapshot_id, path) 取文件原文。只读连接，不碰 data/ 写入。"""

    def __init__(self):
        self.con = sqlite3.connect(P0.DB, uri=True)
        self.cur = self.con.cursor()
        self.cache = {}

    def get(self, sid, path):
        key = (sid, path)
        if key in self.cache:
            return self.cache[key]
        row = self.cur.execute(
            "SELECT f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f ON f.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path = ?", (sid, path)).fetchone()
        txt = ""
        if row:
            try:
                txt = json.loads(row[0]).get("content") or ""
            except Exception:
                txt = ""
        self.cache[key] = txt
        return txt

    def close(self):
        self.con.close()


# --------------------------------------------------------------------------
# 四路单路名次（与 pool.py 的 s0_paths 构造逐条对齐）
# --------------------------------------------------------------------------
def route_rank_lists(p):
    """返回 {路名: 下标排序列表}，与 pool.build 里的 rank1..rank4 同构。"""
    q = p._q
    qset = set(q)
    bm1 = P0.BM25(p.counters, p.lengths)
    s1 = bm1.score_query(q)
    rank1 = sorted(range(len(p.paths)), key=lambda i: (-s1[i], i))

    pc = [Counter(P0.tokenize_text(x)) for x in p.paths]
    bm2 = P0.BM25([Counter({t: 3 * c for t, c in x.items()}) for x in pc],
                  [max(1, 3 * sum(x.values())) for x in pc])
    s2 = bm2.score_query(q)
    rank2 = sorted(range(len(p.paths)), key=lambda i: (-s2[i], i))

    idx = {x: i for i, x in enumerate(p.paths)}
    sym = [0.0] * len(p.paths)
    for path, ul in p.units_by_path.items():
        i = idx.get(path)
        if i is None:
            continue
        for u in ul:
            toks = set(P0.tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym[i] += len(toks & qset)
    rank3 = sorted(range(len(p.paths)), key=lambda i: (-sym[i], i))

    prf = list(q)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in p.counters[i].items():
            if t in qset or t not in bm1.idf:
                continue
            extra[t] += bm1.idf[t] * c
    prf.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf)
    rank4 = sorted(range(len(p.paths)), key=lambda i: (-s4[i], i))

    return {"content": rank1, "path": rank2, "symbol": rank3, "prf": rank4}, bm1, s1


def rrf_scores(ranks, n, k=60):
    """RRF 得分向量。score[i] = sum_r 1/(k + rank_r(i) + 1)，rank 为 0 基。"""
    sc = [0.0] * n
    for order in ranks:
        for pos, i in enumerate(order):
            sc[i] += 1.0 / (k + pos + 1)
    return sc


def ranks_of(order, n):
    r = [0] * n
    for pos, i in enumerate(order):
        r[i] = pos + 1
    return r


# --------------------------------------------------------------------------
# 源码位置归因
# --------------------------------------------------------------------------
def file_spans(content):
    """返回 (spans, tags)。

    spans[ln] = [(c0, c1, kind)]，kind in {comment, string}
    tags[ln]  = set，含 comment / string（多行串的续行）/ import / signature / call
    """
    spans = defaultdict(list)
    tags = defaultdict(set)
    try:
        toks = list(T.generate_tokens(io.StringIO(content).readline))
    except Exception:
        toks = []
    for tk in toks:
        if tk.type == T.STRING:
            for ln in range(tk.start[0], tk.end[0] + 1):
                tags[ln].add("string")
            spans[tk.start[0]].append((tk.start[1], tk.end[1], "string"))
        elif tk.type == T.COMMENT:
            tags[tk.start[0]].add("comment")
            spans[tk.start[0]].append((tk.start[1], tk.end[1], "comment"))
    try:
        tree = ast.parse(content)
    except Exception:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                end = getattr(node, "end_lineno", node.lineno) or node.lineno
                for ln in range(node.lineno, end + 1):
                    tags[ln].add("import")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None)
                last = (body[0].lineno - 1) if body else node.lineno
                for ln in range(node.lineno, max(node.lineno, last) + 1):
                    tags[ln].add("signature")
            elif isinstance(node, ast.Call):
                tags[node.lineno].add("call")
    return spans, tags


def word_role(line, c0, c1, spans_line, tagset):
    """单词出现位置的角色。优先级：注释 > 字符串 > import > 签名 > 调用 > 实现体。"""
    for s0, s1, kind in spans_line:
        if s0 <= c0 and c1 <= s1:
            return kind
    if "string" in tagset:
        return "string"
    if "comment" in tagset:
        return "comment"
    if "import" in tagset:
        return "import"
    if "signature" in tagset:
        return "signature"
    tail = line[c1:c1 + 40]
    if "(" in tail.split("=")[0]:
        return "call"
    return "code"


def token_index(content, tokfn):
    """{token: [(line, role), ...]}，分词口径与索引完全一致。"""
    out = defaultdict(list)
    lines = content.splitlines()
    spans, tags = file_spans(content)
    for ln, line in enumerate(lines, start=1):
        if not line:
            continue
        sp = spans.get(ln, ())
        tg = tags.get(ln, set())
        for m in WORD.finditer(line):
            w = m.group(0)
            parts = tokfn(w)
            if not parts:
                continue
            role = word_role(line, m.start(), m.end(), sp, tg)
            for t in parts:
                out[t].append((ln, role))
    return out


# --------------------------------------------------------------------------
# 词项贡献：内容 BM25 的逐词分解
# --------------------------------------------------------------------------
def term_contrib(bm1, idx, n_tok, terms):
    """返回 {term: 该词对 idx 号文件的 BM25 贡献}。"""
    avgdl = bm1.avgdl
    L = n_tok
    out = {}
    for t in terms:
        post = bm1.postings.get(t)
        if not post:
            out[t] = 0.0
            continue
        tf = None
        for i, f in post:
            if i == idx:
                tf = f
                break
        if tf is None:
            out[t] = 0.0
            continue
        idf = bm1.idf[t]
        out[t] = idf * (tf * (K1 + 1)) / (tf + K1 * (1 - B + B * L / avgdl))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题（冒烟用）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    stamp = time.strftime("%Y%m%dT%H%M")
    outdir = Path(args.out) if args.out else (
        ROOT / "runs/early-probes/009-mechanism-library" / (stamp + "-resp-audit"))
    outdir.mkdir(parents=True, exist_ok=True)

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[:args.limit]
    print("题数 %d（有 gold 文件的全部题）" % len(iids))

    cs = ContentStore()
    tasks = []
    t0 = time.time()
    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            p0 = w._p0
            sid = p0.snapshot_id

            gf = [x for x in gold[iid]["gold_files"]]
            s0_rank_of = p0.s0_rank_of
            # 内容 BM25 单路名次。**必须先算一次分数向量再排序**：
            # 把 score_query 写进 sorted 的 key 里会让每次比较都重算整条分数数组，
            # 300 题因此慢到 60 分钟（已实测 25 题 305s）。
            # 单路名次是必要的审计对象——用户指出 s0_paths[0] 是四路融合第一名，
            # 不等于内容 BM25 第一名，不能拿内容 BM25 的分解去解释融合排序。
            s1_all = p0._bm1.score_query(p0._q)
            content_order = sorted(range(len(p0.paths)),
                                   key=lambda i: (-s1_all[i], i))
            content_rank = {p0.paths[i]: k + 1 for k, i in enumerate(content_order)}
            del s1_all

            # 生产候选窗口：函数序首现的 15 个文件
            win_files, seen = [], set()
            for f in w.all_functions():
                if f["path"] not in seen:
                    seen.add(f["path"])
                    win_files.append(f["path"])
                if len(win_files) >= WINDOW:
                    break

            gold_funcs = set(gold[iid]["targets"])
            gold_func_files = {p for p, q in gold_funcs}

            row = {
                "iid": iid,
                "m": len(gold_funcs),
                "gold_files": gf,
                "s0_rank_of": {p: s0_rank_of.get(p) for p in gf},
                "content_rank_of": {p: content_rank.get(p) for p in gf},
                "s0_top1": p0.s0_paths[0],
                "win1": win_files[0] if win_files else None,
                "win_files": win_files,
                "gold_in_s0_win": any(s0_rank_of.get(p, 10 ** 9) <= WINDOW for p in gf),
                "gold_in_win": any(p in seen for p in gf),
                "s0_rank_best": min((s0_rank_of.get(p, 10 ** 9) for p in gf), default=None),
            }
            tasks.append(row)
        except Exception as e:
            print("  异常 %s: %r" % (iid, e))
        finally:
            if w is not None:
                w.close()
            del w
            import gc
            gc.collect()
        if n % 25 == 0:
            print("  %3d/%d  Pool._cache=%d  %.0fs" % (
                n, len(iids), len(P0.Pool._cache), time.time() - t0), flush=True)

    # ---------------- A. 集合口径 ----------------
    n_all = len(tasks)
    a_miss_s0 = [r for r in tasks if not r["gold_in_s0_win"]]
    a_miss_win = [r for r in tasks if not r["gold_in_win"]]
    a_miss_func = [r for r in a_miss_s0 if r["m"] > 0]
    calib = {
        "n_tasks": n_all,
        "n_gold_func_tasks": sum(1 for r in tasks if r["m"] > 0),
        "n_total_gold_funcs": sum(r["m"] for r in tasks),
        "W1_s0_rrf_w15_miss": len(a_miss_s0),
        "W2_prod_window_miss": len(a_miss_win),
        "W1_miss_and_func_level": len(a_miss_func),
        "W1_W2_overlap": len([r for r in a_miss_s0 if not r["gold_in_win"]]),
        "W1_not_W2": len([r for r in a_miss_s0 if r["gold_in_win"]]),
        "W2_not_W1": len([r for r in a_miss_win if r["gold_in_s0_win"]]),
    }
    print()
    print("=== A 集合口径 ===")
    for k, v in calib.items():
        print("  %-26s %s" % (k, v))

    # ---------------- B-F. 对漏检题做深度审计 ----------------
    miss = a_miss_s0
    print()
    print("=== 深度审计对象：W1（s0 四路 RRF 前 15）漏检 %d 题 ===" % len(miss))

    route_rows = []
    term_rows = []
    PANELS = ("ALL", "T1", "GD")
    role_accum = {pn: {s: Counter() for s in ("top1", "gold")} for pn in PANELS}
    role_accum_terms = {pn: {s: Counter() for s in ("top1", "gold")} for pn in PANELS}
    role_idf = {pn: {s: Counter() for s in ("top1", "gold")} for pn in PANELS}
    strata = Counter()
    deep = []

    for n, r in enumerate(miss, 1):
        iid = r["iid"]
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            p0 = w._p0
            sid = p0.snapshot_id

            gf = r["gold_files"]
            t1_path = p0.s0_paths[0]
            gpath = min(gf, key=lambda x: p0.s0_rank_of.get(x, 10 ** 9))
            idx = {p: i for i, p in enumerate(p0.paths)}
            i1, ig = idx.get(t1_path), idx.get(gpath)
            if i1 is None or ig is None:
                continue

            # ---- B 融合归因 ----
            ranks, bm1, s1 = route_rank_lists(p0)
            nf = len(p0.paths)
            rk = {name: ranks_of(order, nf) for name, order in ranks.items()}
            all4 = [ranks["content"], ranks["path"], ranks["symbol"], ranks["prf"]]
            sc = rrf_scores(all4, nf)
            contrib = {name: (1.0 / (60 + rk[name][i1]) - 1.0 / (60 + rk[name][ig]))
                       for name in rk}
            # 留一消融
            loo = {}
            for drop in rk:
                keep = [ranks[k] for k in rk if k != drop]
                order = P0.rrf(keep)
                rr = ranks_of(order, nf)
                loo[drop] = {"gold": rr[ig], "top1": rr[i1]}

            route_rows.append({
                "iid": iid,
                "s0_rank_gold": rk["content"] and p0.s0_rank_of.get(gpath),
                "top1": t1_path, "gold": gpath,
                "route_rank": {k: {"top1": rk[k][i1], "gold": rk[k][ig]} for k in rk},
                "rrf_contrib_gap": contrib,
                "loo": loo,
                "rrf_top1": sc[i1], "rrf_gold": sc[ig],
            })

            # ---- C 词项归因 ----
            # 注意防同义反复：若只看「top1 贡献大于 gold」的词，gold 那边必然接近 0。
            # 故同时统计三个面板：
            #   ALL   全部 issue 词项（无方向，最接近真实对比）
            #   T1    top1 主导词（差距为正的前 K 个）
            #   GD    gold 主导词（差距为负的前 K 个）
            c1 = term_contrib(bm1, i1, p0.lengths[i1], set(terms))
            cg = term_contrib(bm1, ig, p0.lengths[ig], set(terms))
            gap = {t: c1[t] - cg[t] for t in set(terms)}
            t1_terms = sorted(gap, key=lambda t: -gap[t])[:TOPN_TERM]
            gd_terms = sorted(gap, key=lambda t: gap[t])[:TOPN_TERM]

            src = defaultdict(set)
            for kind, q in MQ.split_queries(text):
                for t in P0.tokenize_text(q):
                    src[t].add(kind)

            # ---- D 位置归因 ----
            txt1 = cs.get(sid, t1_path)
            txtg = cs.get(sid, gpath)
            ti1 = token_index(txt1, P0.tokenize_text)
            tig = token_index(txtg, P0.tokenize_text)

            panels = {
                "ALL": sorted(set(terms)),
                "T1": t1_terms,
                "GD": gd_terms,
            }
            trows = []
            for panel, plist in panels.items():
                for t in plist:
                    o1 = ti1.get(t, [])
                    og = tig.get(t, [])
                    rc1 = Counter(role for _, role in o1)
                    rcg = Counter(role for _, role in og)
                    idf = bm1.idf.get(t, 0.0)
                    # 按词加权（出现次数）与按词项加权（是否出现）分开累计
                    for side, rc in (("top1", rc1), ("gold", rcg)):
                        role_accum[panel][side].update(rc)
                        role_accum_terms[panel][side].update({k: 1 for k in rc})
                        # IDF 加权：该词项若在此角色出现，计一份 idf
                        for k in rc:
                            role_idf[panel][side][k] += idf
                    trows.append({
                        "iid": iid, "panel": panel, "term": t,
                        "idf": round(idf, 4),
                        "gap": round(gap[t], 4),
                        "src": sorted(src.get(t) or []),
                        "occ_top1": len(o1), "occ_gold": len(og),
                        "roles_top1": dict(rc1), "roles_gold": dict(rcg),
                    })
            term_rows.extend(trows)

            # ---- E 分层 ----
            has_gold_func = gpath in {p for p, q in set(gold[iid]["targets"])}
            t1_has_gold_func = t1_path in {p for p, q in set(gold[iid]["targets"])}
            stratum = "排序错位(top1 含 gold 函数)" if t1_has_gold_func else "纯干扰(top1 无 gold 函数)"
            strata[stratum] += 1

            deep.append({
                "iid": iid,
                "top1": t1_path, "gold": gpath,
                "stratum": stratum,
                "tok_top1": p0.lengths[i1], "tok_gold": p0.lengths[ig],
                "n_funcs_top1": sum(1 for f in w.all_functions() if f["path"] == t1_path),
                "is_init_top1": t1_path.endswith("__init__.py"),
                "depth_top1": t1_path.count("/"),
                "coverage_top1": len(set(p0.counters[i1]) & set(terms)) / max(1, len(set(terms))),
                "coverage_gold": len(set(p0.counters[ig]) & set(terms)) / max(1, len(set(terms))),
                "s0_rank_gold": p0.s0_rank_of.get(gpath),
                "content_rank_gold": rk["content"][ig],
                "content_rank_top1": rk["content"][i1],
                "terms": trows,
            })
        except Exception as e:
            print("  深度异常 %s: %r" % (iid, e))
        finally:
            if w is not None:
                w.close()
            del w
            import gc
            gc.collect()
        if n % 10 == 0:
            print("  deep %2d/%d  Pool._cache=%d  %.0fs" % (
                n, len(miss), len(P0.Pool._cache), time.time() - t0), flush=True)

    # ---------------- 汇总 ----------------
    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2] if xs else None

    summ = {"caliber": calib, "deep_done": len(deep)}

    if route_rows:
        rr = {}
        for k in ("content", "path", "symbol", "prf"):
            rr[k] = {
                "gold_rank_median": med([x["route_rank"][k]["gold"] for x in route_rows]),
                "top1_rank_median": med([x["route_rank"][k]["top1"] for x in route_rows]),
                "gap_median": med([x["rrf_contrib_gap"][k] for x in route_rows]),
                "gold_in_top15": sum(1 for x in route_rows if x["route_rank"][k]["gold"] <= WINDOW),
            }
        summ["route"] = rr
        summ["loo"] = {k: {
            "gold_rank_median": med([x["loo"][k]["gold"] for x in route_rows]),
            "top1_rank_median": med([x["loo"][k]["top1"] for x in route_rows]),
        } for k in ("content", "path", "symbol", "prf")}
        # 哪一路贡献最大
        dom = Counter()
        for x in route_rows:
            k = max(x["rrf_contrib_gap"], key=lambda t: x["rrf_contrib_gap"][t])
            dom[k] += 1
        summ["dominant_route"] = dict(dom)

    if term_rows:
        summ["roles_by_occurrence"] = {p: {s: dict(c) for s, c in v.items()}
                                       for p, v in role_accum.items()}
        summ["roles_by_term"] = {p: {s: dict(c) for s, c in v.items()}
                                 for p, v in role_accum_terms.items()}
        summ["roles_by_idf"] = {p: {s: dict(c) for s, c in v.items()}
                                for p, v in role_idf.items()}
        summ["n_top_terms"] = len(term_rows)

    if deep:
        summ["strata"] = dict(strata)
        summ["coverage"] = {
            "top1_median": med([x["coverage_top1"] for x in deep]),
            "gold_median": med([x["coverage_gold"] for x in deep]),
        }
        summ["size"] = {
            "top1_tok_median": med([x["tok_top1"] for x in deep]),
            "gold_tok_median": med([x["tok_gold"] for x in deep]),
        }
        summ["gold_rank"] = {
            "s0_median": med([x["s0_rank_gold"] for x in deep]),
            "content_median": med([x["content_rank_gold"] for x in deep]),
        }
        summ["top1_shape"] = {
            "is_init": sum(1 for x in deep if x["is_init_top1"]),
            "depth_median": med([x["depth_top1"] for x in deep]),
        }

    (outdir / "summary.json").write_text(
        json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")
    with (outdir / "tasks.jsonl").open("w", encoding="utf-8") as f:
        for row in tasks:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (outdir / "deep.jsonl").open("w", encoding="utf-8") as f:
        for row in deep:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print()
    print("=== B 分路名次（中位）===")
    if route_rows:
        for k, v in summ["route"].items():
            print("  %-8s gold %6s  top1 %6s  融合贡献差 %8.5f  gold进前15 %2d/%d" % (
                k, v["gold_rank_median"], v["top1_rank_median"],
                v["gap_median"], v["gold_in_top15"], len(route_rows)))
        print("  主导路分布：%s" % summ["dominant_route"])
        print("  留一消融（gold 名次中位 / top1 名次中位）：")
        for k, v in summ["loo"].items():
            print("    去掉 %-8s gold %s  top1 %s" % (k, v["gold_rank_median"], v["top1_rank_median"]))

    print()
    print("=== D 位置归因（按词项出现次数的角色占比）===")
    if term_rows:
        names = {"ALL": "全部 issue 词项", "T1": "top1 主导词", "GD": "gold 主导词"}
        for panel in PANELS:
            print("  [%s]" % names[panel])
            for side in ("top1", "gold"):
                tot = sum(role_accum[panel][side].values()) or 1
                parts = ["%s %.1f%%" % (k, 100.0 * role_accum[panel][side].get(k, 0) / tot)
                         for k in ROLES]
                print("    %-5s %s" % (side, "  ".join(parts)))

    print()
    print("=== E 分层 ===")
    for k, v in strata.items():
        print("  %-28s %d" % (k, v))
    if deep:
        print("  文件词元 中位：top1 %s / gold %s" % (
            summ["size"]["top1_tok_median"], summ["size"]["gold_tok_median"]))
        print("  词项覆盖 中位：top1 %.3f / gold %.3f" % (
            summ["coverage"]["top1_median"], summ["coverage"]["gold_median"]))

    print()
    print("产物：%s" % outdir)
    cs.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())