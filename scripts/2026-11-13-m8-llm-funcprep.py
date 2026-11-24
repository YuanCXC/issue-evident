"""零调用准备：LLM 函数层比较实验的题集筛选与规模测算。

用途
----
用户 2026-11-13 决定「全做」：把大模型放在**函数层做同文件兄弟符号比较**，
而不是放在检索层改查询。本脚本只做准备工作，**零模型调用**，回答三件事：

Q1 题集：哪些题是「文件已命中、函数未命中」？这就是 LLM 比较要救的目标。
Q2 规模：这些题里，LLM 需要看多少个文件、每个文件多少函数、多少 token？
Q3 上界：如果 LLM 在**被看过的文件内**能完美选出 gold，R@1/R@3 的上限是多少？
   （oracle 上界，用来判断这条路的天花板，不是实测效果）

数据源
------
pool_cache.jsonl.gz（300 题，per-task 全仓前 200 函数、s0_paths 前 20）。
**已知限制（必须写进报告）**：缓存只存全仓前 200 个函数，故
「窗口内函数总数」被截断；本脚本只用精确可重建的量：
  - 窗口文件集合（凑满 F 个文件所需 span 的 max=153 < 200，精确）
  - gold 的 s0_rank ≤ 200 时名次精确；>200 的记为「240 之外」单独统计
不重建池，故 25 分钟内可跑完。
"""
from __future__ import annotations

import gzip
import json
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import pool as P0

FILES_TO_COMPARE = (3, 5, 10)
K_LIST = (1, 3, 5, 10)


def wfiles(funcs, k):
    """窗口文件列表 + 凑满 k 个文件所需函数数（span，缓存内精确）。"""
    out, seen, span = [], set(), None
    for i, f in enumerate(funcs, 1):
        p = f["path"]
        if p not in seen:
            seen.add(p)
            out.append(p)
            if len(out) >= k:
                span = i
                break
    return out, span


def load_cache():
    out = {}
    with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz",
                   "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                out[d["iid"]] = d
    return out


def main():
    gold = E.load_gold(P0.lite_ids())
    cache = load_cache()
    iids = sorted(i for i in gold if gold[i]["targets"])
    print("函数级题 %d，缓存 %d" % (len(iids), len(cache)))

    rows = []
    for iid in iids:
        d = cache[iid]
        funcs = d["pool"]
        tg = {(a, b) for a, b in gold[iid]["targets"]}
        tgf = set(gold[iid]["gold_files"])

        w15, span15 = wfiles(funcs, 15)
        s15 = set(w15)

        # 候选序：窗口内、非测试、按 s0_rank
        cand = [f for f in funcs
                if f["path"] in s15 and not P0._is_test_path(f["path"])]
        cand.sort(key=lambda f: f["s0_rank"])
        pos = {(f["path"], f["qname"]): i
               for i, f in enumerate(cand, 1)}

        hit10 = sum(1 for t in tg if pos.get(t, 10 ** 9) <= 10)
        file_hit = bool(tgf & s15)
        gold_in_win = sum(1 for t in tg if t[0] in s15)
        gold_cached = sum(1 for t in tg if t in pos)
        gold_deep = gold_in_win - gold_cached   # s0_rank > 200，名次不可精确
        rec = {
            "iid": iid, "repo": iid.split("__")[0], "m": len(tg),
            "file_hit": int(file_hit),
            "hit10": hit10,
            "gold_in_win": gold_in_win,
            "gold_cached": gold_cached,
            "gold_deep": gold_deep,
            "span15": span15,
            "n_cand_cached": len(cand),
        }
        rows.append(rec)

    n = len(rows)
    print()

    # ---------------- Q1 题集 ----------------
    print("=" * 92)
    print("Q1 题集划分（294 题）")
    file_hit = [r for r in rows if r["file_hit"]]
    file_miss = [r for r in rows if not r["file_hit"]]
    need = [r for r in file_hit if r["hit10"] == 0]
    solved = [r for r in file_hit if r["hit10"] > 0]
    print("  文件已命中           %3d 题 (%.1f%%)" % (len(file_hit), 100.0 * len(file_hit) / n))
    print("    其中函数已命中@10  %3d 题  <- 已解决，不需要 LLM" % len(solved))
    print("    其中函数未命中@10  %3d 题  <- **LLM 比较的目标题集**" % len(need))
    print("  文件未命中           %3d 题  <- 扩窗或改文件层，不是本实验目标" % len(file_miss))
    print()
    g_need = sum(r["gold_in_win"] for r in need)
    g_deep = sum(r["gold_deep"] for r in need)
    print("  目标题集的 gold：窗口内 %d 个，其中 s0_rank>200（缓存外）%d 个"
          % (g_need, g_deep))
    print("  可精确评估的 gold：%d 个" % (g_need - g_deep))
    print()

    # ---------------- Q2 规模 ----------------
    print("=" * 92)
    print("Q2 规模：LLM 要看多少文件、多少函数、多少 token")
    print()
    print("%-8s %10s %12s %14s %14s" % ("看前N文件", "题均函数", "中位函数",
                                        "题均token估", "覆盖率(gold)"))
    for N in FILES_TO_COMPARE:
        nf, toks, cov_hit, cov_tot = [], [], 0, 0
        for r in need:
            d = cache[r["iid"]]
            funcs = d["pool"]
            w, _span = wfiles(funcs, N)
            s = set(w)
            cnt = sum(1 for f in funcs
                      if f["path"] in s and not P0._is_test_path(f["path"]))
            nf.append(cnt)
            toks.append(cnt * 30)   # 名称+签名，约 30 token/条
            tg = {(a, b) for a, b in gold[r["iid"]]["targets"]}
            for t in tg:
                cov_tot += 1
                if t[0] in s:
                    cov_hit += 1
        print("%-8d %10.1f %12d %14.0f %13.2f%%"
              % (N, st.mean(nf), st.median(nf), st.mean(toks),
                 100.0 * cov_hit / max(1, cov_tot)))
    print()
    print("  注：token 按「qualified_name + 签名 + 行号」约 30 token/条估算，非实测")
    print()

    # ---------------- Q3 oracle 上界 ----------------
    print("=" * 92)
    print("Q3 oracle 上界：只看前 N 个文件、LLM 完美选出 gold 时的 R@k")
    print("    （上界 = 如果 LLM 在**看过的文件内**从不选错，能到多少）")
    print()
    print("%-8s %8s %8s %8s %8s" % ("看前N文件", "R@1", "R@3", "R@5", "R@10"))
    for N in FILES_TO_COMPARE:
        hits = {k: 0 for k in K_LIST}
        tot = 0
        for r in need:
            d = cache[r["iid"]]
            funcs = d["pool"]
            w, _span = wfiles(funcs, N)
            s = set(w)
            tg = {(a, b) for a, b in gold[r["iid"]]["targets"]}
            tot += len(tg)
            avail = [t for t in tg if t[0] in s]
            for k in K_LIST:
                hits[k] += min(len(avail), k)
        line = "%-8d" % N
        for k in K_LIST:
            line += " %7.2f%%" % (100.0 * hits[k] / max(1, tot))
        print(line)
    print()
    print("  分母 = 目标题集（文件已命中、函数未命中）的全部 gold")
    print()

    # 分层：m=1 vs m>1
    print("=" * 92)
    print("Q3b 按 m 分层（前 3 文件 oracle R@3）")
    for tag, sel in (("m=1", [r for r in need if r["m"] == 1]),
                     ("m>=2", [r for r in need if r["m"] >= 2])):
        hits = tot = 0
        for r in sel:
            d = cache[r["iid"]]
            w, _s = wfiles(d["pool"], 3)
            s = set(w)
            tg = {(a, b) for a, b in gold[r["iid"]]["targets"]}
            tot += len(tg)
            hits += min(sum(1 for t in tg if t[0] in s), 3)
        print("  %-6s 题 %3d  gold %3d  oracle R@3 = %.2f%%"
              % (tag, len(sel), tot, 100.0 * hits / max(1, tot)))
    print()

    out = {"n_tasks": n, "file_hit": len(file_hit), "file_miss": len(file_miss),
           "solved": len(solved), "need": len(need),
           "gold_in_win_need": g_need, "gold_deep_need": g_deep,
           "need_iids": [r["iid"] for r in need],
           "rows": rows}
    dst = ROOT / "runs/early-probes/009-mechanism-library/20261113T1240-llm-funcprep"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("写入", dst / "summary.json")


if __name__ == "__main__":
    main()
