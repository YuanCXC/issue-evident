"""四组候选窗口对照（P4）。零模型调用、零网络。

要回答的问题
------------
系统里一直有两个「前 15 个文件」的定义，此前全部实验混用了：

  W1  四路 RRF 文件序（pool 的 s0_paths）前 15 个
  W2  全仓函数序里首次出现的 15 个文件  <- 生产实际用的（build_candidates）

实测 300 题：W1 覆盖 241、W2 覆盖 221、两者都漏 46、仅 W1 命中 33、仅 W2 命中 13。

但并集不是零成本：并集是 15 到 30 个文件，扩大了候选池。文件进池不等于能进
前 K 次检查。所以本脚本做四组对照，重点验证 D：互补信息能否在原预算（15 文件）
下发挥作用。

四组臂
------
  A  W2（当前生产基线）                 15 文件
  B  W1                                 15 文件
  C  W1 并 W2（固定规则排序）            最多 30 文件
  D  W1 与 W2 做 RRF(k=60) 融合后取前 15  15 文件

融合规则预先固定，不看 gold 调权重、不调 k。

函数排序口径
------------
主口径 primary：候选文件集，取全部函数，剔除测试文件，按全局 s0_rank 升序取前 K。
 所有臂共用同一套排序，差异只能来自文件集，归因才干净。

对照（只报 A 臂）：文件块拼接序 = 按文件顺序、每个文件内按 s0_rank，即生产实际
 行为（m8_constraint_adaptive.build_candidates 的顺序）。这一条量化读序缺陷本身。

为什么必须剔除测试文件
----------------------
gold 落在测试文件的数量是 0/372。不剔除会让测试文件占掉前 K 的函数名额，
从而低估真实 recall，且低估幅度随测试文件密度变化，各臂之间不可比。

成本口径
--------
字符数用函数体原文长度，词元数用 pool.tokenize_text 分词后计数，统一口径。

用法
----
    python scripts/2026-11-12-m8-window-arms.py --limit 300
    python scripts/2026-11-12-m8-window-arms.py --limit 25 --outdir scratch/smoke"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import p1_access as P1
import pool as P0

# 文件窗口大小与 RRF 融合常数，预先固定。
WINDOW = 15
RRF_K = 60

# Recall 的 K 值。
KS = (6, 10, 20)

# 每多少题打印一次缓存大小（防 OOM 的可观测性）。
CACHE_EVERY = 25


def w2_files(allf, window=WINDOW):
    """W2：全仓函数序里首次出现的 window 个文件。

    这与 m8_constraint_adaptive.build_candidates 的口径一致（生产实际用的）。
    """
    files, seen = [], set()
    for f in allf:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= window:
            break
    return files


def w1_files(p0, window=WINDOW):
    """W1：四路 RRF 文件序（s0_paths）前 window 个。"""
    return list(p0.s0_paths[:window])


def union_files(w1, w2):
    """C 臂：并集，按固定规则排序。

    固定规则（预先写死，不看 gold）：
      1. 先按「在 W1 里的名次」与「在 W2 里的名次」取较小者升序（同分看 W1 名次）；
      2. 只在单侧出现的，另一侧名次记为无穷大。
    这等价于对两个列表取「最小名次」排序，是确定性的、与 gold 无关的。
    """
    r1 = {p: i + 1 for i, p in enumerate(w1)}
    r2 = {p: i + 1 for i, p in enumerate(w2)}
    both = set(r1) | set(r2)
    big = 10 ** 9
    return sorted(both, key=lambda p: (min(r1.get(p, big), r2.get(p, big)),
                                       r1.get(p, big), r2.get(p, big), p))


def rrf_fuse_topk(list_a, list_b, k=RRF_K, top=WINDOW):
    """D 臂：两个文件序做 RRF 融合后取前 top。

    RRF 标准式：score(p) = sum_i 1 / (k + rank_i(p))，rank 从 1 起。
    只出现在一侧的，另一侧不贡献该项（等价于那一侧没出现）。
    k=60 是 RRF 的常用默认值，**预先固定**，未在本数据上调过。
    同分按文件名稳定排序，保证可复现。
    """
    score = {}
    for lst in (list_a, list_b):
        for i, p in enumerate(lst):
            score[p] = score.get(p, 0.0) + 1.0 / (k + i + 1)
    order = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))
    return [p for p, _s in order[:top]]


def is_test_path(path):
    """测试文件判定。**必须复用 pool 的唯一实现**，否则两条链路不可比。"""
    return P0._is_test_path(path)


def funcs_of_files(allf, fileset):
    """候选文件集里的全部函数，按全局 s0_rank 升序（主口径）。

    剔除测试文件：gold 落在测试文件的数量为 0/372，不剔除会让测试函数占掉
    前 K 名额，低估 recall 且各臂不可比。
    """
    out = [f for f in allf if f["path"] in fileset and not is_test_path(f["path"])]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def funcs_block_order(allf, files):
    """A 臂的对照：文件块拼接序（生产实际读序）。

    按文件在给定列表里的顺序，文件内按 s0_rank。这正是 build_candidates
    产出的 seeds 顺序，也是 §4.22 记录的读序缺陷。
    """
    by_path = {}
    for f in allf:
        if is_test_path(f["path"]):
            continue
        by_path.setdefault(f["path"], []).append(f)
    out = []
    for p in files:
        fs = by_path.get(p) or []
        fs.sort(key=lambda f: (f["s0_rank"], f["qname"]))
        out.extend(fs)
    return out


def cost_of(funcs, line_cache):
    """成本：这些函数的原始字符数与词元数。

    数据来源（实测确认）：
      allf 的元素没有 body_raw，只有 path / qname / s0_rank / start / end / n_tok。
      故字符数从 line_cache（[(行号, tokens), ...]）按 start..end 切片后用
      " ".join(tokens) 的近似长度计；词元数直接用 allf 的 n_tok（已是
      tokenize_text 口径，与 BM25 侧一致）。

    这只是近似：line_cache 存的是分词结果，标点与缩进已丢失，故字符数略偏低。
    各臂用同一算法，横向可比。
    """
    chars = 0
    toks = 0
    for f in funcs:
        toks += int(f.get("n_tok") or 0)
        rows = line_cache.get(f["path"]) or []
        s, e = f.get("start"), f.get("end")
        if s is None or e is None:
            continue
        for ln, tk in rows:
            if s <= ln <= e:
                chars += len(" ".join(tk)) + 1
    return {"n_funcs": len(funcs), "chars": chars, "tokens": toks}


def recall_at(funcs, targets, k):
    """前 k 个函数里命中的 gold 数 / gold 总数（未命中记 0）。

    返回 (命中数, gold 总数)。
    """
    head = {(f["path"], f["qname"]) for f in funcs[:k]}
    hit = sum(1 for t in targets if tuple(t) in head)
    return hit, len(targets)


def exact_binom_two_sided(k, n, p=0.5):
    """精确二项检验（双侧），不引入 scipy。"""
    if n <= 0:
        return None

    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))

    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def mcnemar(arm_a_hits, arm_b_hits, ks=KS):
    """任务级配对 McNemar：按题比较「前 K 覆盖了该题全部 gold」是否成立。

    这里的配对单位是**题**：某题在臂 X 下 K 内命中全部 gold 记为 1，否则 0。
    只统计两臂判定不同的题（b 与 c），用精确二项双侧。

    b = A 命中而 B 未命中的题数
    c = B 命中而 A 未命中的题数
    """
    out = {}
    for k in ks:
        b = c = 0
        for iid in arm_a_hits:
            ha = arm_a_hits[iid].get(k, 0)
            hb = arm_b_hits[iid].get(k, 0)
            if ha and not hb:
                b += 1
            elif hb and not ha:
                c += 1
        n = b + c
        out["k%d" % k] = {
            "a_only": b,
            "b_only": c,
            "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(b, n), 4) if n else None,
        }
    return out


def run(args):
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]
    print("题数: %d   WINDOW=%d   RRF_K=%d" % (len(iids), WINDOW, RRF_K))
    print("=" * 92)

    arms = ("A", "B", "C", "D")
    # 逐题累积
    per_task = []
    # 各臂：文件覆盖、逐 K 命中数、多 gold 完整覆盖
    agg = {a: {"covered": 0, "tasks": 0, "hit": {k: 0 for k in KS},
               "gold_total": 0, "multi_full": 0, "multi_tasks": 0,
               "cost": {"n_funcs": 0, "chars": 0, "tokens": 0},
               "n_files": 0} for a in arms}
    # 任务级命中表（供 McNemar）
    task_hit = {a: {} for a in arms}
    # A 臂对照：文件块拼接序
    block_hit = {k: 0 for k in KS}
    block_full = 0
    block_cost = {"n_funcs": 0, "chars": 0, "tokens": 0}

    t0 = time.time()
    for idx, iid in enumerate(iids, 1):
        try:
            terms, text = P0.issue_terms(iid)
        except Exception as exc:
            print("  [skip] %s issue 读取失败: %s" % (iid, exc))
            continue
        w = None
        try:
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            p0 = w._p0
            allf = w.all_functions()
            w1 = w1_files(p0)
            w2 = w2_files(allf)
            filesets = {
                "A": w2,
                "B": w1,
                "C": union_files(w1, w2),
                "D": rrf_fuse_topk(w1, w2),
            }
            g = gold.get(iid) or {}
            targets = [tuple(t) for t in (g.get("targets") or [])]
            gfiles = set(g.get("gold_files") or [])
            m = int(g.get("m") or 0)

            rec = {"iid": iid, "m": m, "n_targets": len(targets)}
            for a in arms:
                fs = filesets[a]
                fset = set(fs)
                covered = bool(gfiles & fset)
                funcs = funcs_of_files(allf, fset)
                hits = {}
                for k in KS:
                    h, tot = recall_at(funcs, targets, k)
                    hits[k] = h
                    agg[a]["hit"][k] += h
                agg[a]["gold_total"] += len(targets)
                agg[a]["tasks"] += 1
                agg[a]["covered"] += int(covered)
                agg[a]["n_files"] += len(fs)
                c = cost_of(funcs, p0.line_cache)
                for kk in ("n_funcs", "chars", "tokens"):
                    agg[a]["cost"][kk] += c[kk]
                full = (m > 0 and hits[max(KS)] == len(targets) and len(targets) > 0)
                if m >= 2:
                    agg[a]["multi_tasks"] += 1
                    agg[a]["multi_full"] += int(full)
                task_hit[a][iid] = {k: int(hits[k] == len(targets) > 0)
                                    for k in KS}
                rec[a] = {"n_files": len(fs), "covered": int(covered),
                          "hits": hits, "cost": c}

            # A 臂的文件块拼接序对照
            bf = funcs_block_order(allf, filesets["A"])
            for k in KS:
                h, _tot = recall_at(bf, targets, k)
                block_hit[k] += h
            bc = cost_of(bf, p0.line_cache)
            for kk in ("n_funcs", "chars", "tokens"):
                block_cost[kk] += bc[kk]
            if m >= 2:
                bh, _ = recall_at(bf, targets, max(KS))
                block_full += int(bh == len(targets) and len(targets) > 0)
            rec["A_block_order"] = {"hits": {k: recall_at(bf, targets, k)[0]
                                             for k in KS},
                                    "cost": bc}
            per_task.append(rec)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print("  [error] %s: %s" % (iid, exc))
        finally:
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass
        if idx % CACHE_EVERY == 0:
            print("  [%d/%d] Pool._cache=%d  %.1fs"
                  % (idx, len(iids), len(P0.Pool._cache), time.time() - t0))

    wall = round(time.time() - t0, 1)

    # ---------- 汇总 ----------
    n_tasks = len(per_task)
    summary = {"meta": {
        "n_tasks": n_tasks,
        "window": WINDOW,
        "rrf_k": RRF_K,
        "ks": list(KS),
        "wall_s": wall,
        "file_sort_note": ("所有臂统一：候选文件集全部函数 -> 剔除测试文件 -> "
                           "按全局 s0_rank 升序取前 K"),
        "block_order_note": ("A_block_order 为对照：文件块拼接序（生产实际读序），",
                             "仅 A 臂报，用于量化读序缺陷"),
        "fusion_note": ("D 臂 RRF 融合 k=60，预先固定，未看 gold 调参；",
                        "同分按文件名稳定排序"),
    }}

    for a in arms:
        d = agg[a]
        r = {"n_tasks": d["tasks"],
             "file_coverage": "%d/%d" % (d["covered"], d["tasks"]),
             "file_coverage_rate": (round(d["covered"] / d["tasks"], 4)
                                    if d["tasks"] else None),
             "avg_n_files": round(d["n_files"] / d["tasks"], 2) if d["tasks"] else None,
             "cost": d["cost"]}
        for k in KS:
            r["recall@%d" % k] = "%d/%d" % (d["hit"][k], d["gold_total"])
            r["recall@%d_rate" % k] = (round(d["hit"][k] / d["gold_total"], 4)
                                       if d["gold_total"] else None)
        r["multi_gold_full"] = "%d/%d" % (d["multi_full"], d["multi_tasks"])
        r["multi_gold_full_rate"] = (round(d["multi_full"] / d["multi_tasks"], 4)
                                     if d["multi_tasks"] else None)
        summary[a] = r

    summary["A_block_order"] = {
        "note": "A 臂改用文件块拼接序（生产实际行为）的对照读数",
        "cost": block_cost,
        "multi_gold_full": "%d/%d" % (block_full, agg["A"]["multi_tasks"]),
    }
    for k in KS:
        summary["A_block_order"]["recall@%d" % k] = "%d/%d" % (
            block_hit[k], agg["A"]["gold_total"])
        summary["A_block_order"]["recall@%d_rate" % k] = (
            round(block_hit[k] / agg["A"]["gold_total"], 4)
            if agg["A"]["gold_total"] else None)

    # McNemar：A 与 B/C/D 逐题配对
    summary["mcnemar_A_vs"] = {}
    for a in ("B", "C", "D"):
        summary["mcnemar_A_vs"][a] = mcnemar(task_hit["A"], task_hit[a])

    (outdir_path(args.outdir, wall)).mkdir(parents=True, exist_ok=True)
    outdir = outdir_path(args.outdir, wall)
    with (outdir / "per_task.jsonl").open("w", encoding="utf-8") as f:
        for r in per_task:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    print_summary(summary)
    print()
    print("已写:", outdir)
    return 0


_OUTDIR = {"path": None}


def outdir_path(explicit, wall):
    if explicit:
        return Path(explicit)
    if _OUTDIR["path"] is None:
        ts = time.strftime("%Y%m%dT%H%M%S")
        _OUTDIR["path"] = ROOT / "runs/early-probes/009-mechanism-library" / (
            "%s-window-arms" % ts)
    return _OUTDIR["path"]


def print_summary(s):
    print()
    print("=" * 96)
    print("四臂对照汇总  (n_tasks=%d, WINDOW=%d, RRF_K=%d)"
          % (s["meta"]["n_tasks"], s["meta"]["window"], s["meta"]["rrf_k"]))
    print("=" * 96)
    hdr = "%-4s %-10s %-8s %-10s %-10s %-10s %-12s %-12s %-10s"
    print(hdr % ("arm", "文件覆盖", "均文件数", "R@6", "R@10", "R@20",
                 "多gold完整", "字符", "词元"))
    print("-" * 96)
    for a in ("A", "B", "C", "D"):
        d = s[a]
        print(hdr % (a,
                     "%s" % d["file_coverage"],
                     "%.1f" % d["avg_n_files"],
                     "%.4f" % d["recall@6_rate"],
                     "%.4f" % d["recall@10_rate"],
                     "%.4f" % d["recall@20_rate"],
                     "%s" % d["multi_gold_full"],
                     "%d" % d["cost"]["chars"],
                     "%d" % d["cost"]["tokens"]))
    b = s["A_block_order"]
    print("-" * 96)
    print("%-4s %-10s %-8s %-10.4f %-10.4f %-10.4f %-12s %-12d %-10d"
          % ("A块", "-", "-",
             b["recall@6_rate"], b["recall@10_rate"], b["recall@20_rate"],
             b["multi_gold_full"], b["cost"]["chars"], b["cost"]["tokens"]))
    print("-" * 96)
    print("%-4s <- A 臂的文件块拼接序（生产实际读序），仅作读序缺陷对照" % "A块")
    print()
    print("McNemar（任务级配对，A 为基准；单位=题，判据=前 K 是否覆盖该题全部 gold）")
    print("-" * 96)
    for a, m in s["mcnemar_A_vs"].items():
        for k in ("k6", "k10", "k20"):
            v = m[k]
            print("  A vs %-2s %-4s  A独有=%-3d  %s独有=%-3d  不一致=%-3d  p=%s"
                  % (a, k, v["a_only"], a, v["b_only"], v["n_discordant"],
                     v["p_two_sided"]))
    print()
    # D 是否接近 C
    for k in ("recall@6_rate", "recall@10_rate", "recall@20_rate"):
        c = s["C"][k]
        d = s["D"][k]
        print("  %-16s C=%.4f  D=%.4f  差=%+.4f" % (k, c, d, d - c))
    print("  %-16s C=%s  D=%s" % ("multi_gold_full",
                                  s["C"]["multi_gold_full"],
                                  s["D"]["multi_gold_full"]))
    print("=" * 96)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
