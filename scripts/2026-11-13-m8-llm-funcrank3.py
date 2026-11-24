"""LLM 函数层重排：三臂配对实验（名称 vs 行为描述）。

要回答的唯一问题
----------------
**给模型更多信息（行为描述），函数层重排会不会显著变好？**

背景（本实验为什么必须重做）
----------------------------
首轮（20261113T1235-llm-funcrank）的题集是「BM25 前 10 未命中」的题，
于是基线在该子集上的 R@3 结构性为 0，报出的 +37.50pp 是构造出来的。
本轮题集改为「gold 落在候选集内」的全部题，两臂在同一候选集上比较。

三臂（同一批题、同一候选集，配对）
--------------------------------
  B_bm25   基线：现有 BM25 序（s0_rank 升序），零调用
  L_name   只给 qualified_name + 文件名 + 行数（= 首轮的信息量）
  L_desc   额外给一行行为描述（签名 + docstring 首句 + 首条实质语句）

**候选呈现顺序对三臂一律打乱**（每题固定 seed）。不这么做的话，
BM25 序会通过位置偏置直接漏进 LLM 的答案，两臂差异就不再是信息量的差异。
打乱后记录 idx -> (path, qname) 映射，评估时还原。

判据（运行前冻结，见 PREREG）
----------------------------
  P-1  信息量净价值：L_desc 的 R@3 比 L_name 高 >= +8pp
  P-2  显著：McNemar（L_desc vs L_name，以 gold 为单位配对）精确双侧 p < 0.05
  P-3  对基线：L_desc 的 R@3 比 B_bm25 高 >= +10pp
  P-4  成本：L_desc 单题 prompt token 中位 <= 3000
  P-5  覆盖率：进入评估的 gold 占全部 gold >= 60%
三条与结论直接相关的 P-1/P-2/P-3 全过 -> 该方向成立；P-1 或 P-2 不过 -> 信息量不是杠杆。

成本守卫
--------
单题 prompt 超 MAX_PROMPT_TOKENS 直接跳过并记录（不截断——截断会把
「看不全」和「看不准」混为一谈）。全局 token 上限、调用上限、TPM 退避。
"""
from __future__ import annotations

import gc
import json
import math
import random
import re
import statistics as st
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import funcdesc as FD
import llm
import p1_access as P1
import pool as P0

# ---------------------------------------------------------------- 冻结参数
NFILE = 3
K_EVAL = (1, 3, 5, 10)
MAX_PROMPT_TOKENS = 12000
"""单题 prompt 硬上限。候选多的题描述会自适应变短（见 desc_chars），
再超就是真的装不下，跳过并记录——不截断候选，截断会排除 gold。"""
TOTAL_TOKEN_CAP = 900_000
MAX_CALLS = 340
SLEEP_BETWEEN = 3.0
ARMS = ("L_name", "L_desc")

PREREG = {
    "frozen_at": "2026-11-13T13:05+08:00",
    "model": "Qwen/Qwen3-8B (enable_thinking=false, temperature=0)",
    "nfile": NFILE,
    "k_eval": list(K_EVAL),
    "task_set": "gold 落在前 NFILE 个文件的**非测试**候选内的全部题（不是 BM25 未命中的题）",
    "sample_unit": "gold 函数（同题多 gold 各算一条）",
    "arms": ["B_bm25", "L_name", "L_desc"],
    "presentation_order": "每题按 crc32(iid) 作固定 seed 打乱，两臂一致；BM25 序不外露",
    "desc_len": "描述上限按候选数自适应：<=80 用 150 字符，<=150 用 100，否则 70",
    "criteria": {
        "P-1": "L_desc 相对 L_name 的 R@3 提升 >= +8pp（信息量净价值）",
        "P-2": "McNemar(L_desc vs L_name) 精确双侧 p < 0.05",
        "P-3": "L_desc 相对 B_bm25 的 R@3 提升 >= +10pp",
        "P-4": "L_desc 单题 prompt token 中位 <= 3000",
        "P-5": "进入评估的 gold 占全部 gold >= 60%",
    },
    "caps": {"max_prompt_tokens": MAX_PROMPT_TOKENS,
             "total_token_cap": TOTAL_TOKEN_CAP, "max_calls": MAX_CALLS},
}


RSS_LIMIT_MB = 6000
"""内存硬上限。与 2026-11-13-m8-funcprep-v2.py 同一条闸门：
每题都建 P1World，不关就会累积整个快照缓存（单快照可达数十 MB）。"""


def _rss_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return -1.0


def desc_chars(n_cand):
    """描述字符上限按候选数自适应。目的是让**全部候选都可见**，
    而不是靠截断候选来省 token——截断会排除 gold，那是换题集不是省钱。"""
    if n_cand <= 80:
        return 150
    if n_cand <= 150:
        return 100
    return 70


def wfiles(funcs, k):
    out, seen = [], set()
    for f in funcs:
        p = f["path"]
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= k:
            break
    return out


def build_prompt(issue_text, items, with_desc):
    """items: [{idx, qname, path, nlines, in_file_rank, desc}]"""
    lines = []
    for c in items:
        head = "%2d. [%s] %s  (%d 行, 文件内第 %d)" % (
            c["idx"], c["path"].rsplit("/", 1)[-1], c["qname"],
            c["nlines"], c["in_file_rank"])
        if with_desc and c.get("desc"):
            head += "\n    " + c["desc"]
        lines.append(head)
    cand_txt = "\n".join(lines)
    return (
        "你是软件缺陷定位专家。下面是一条 GitHub issue 和一个候选函数列表。\n\n"
        "请判断：**哪个函数最可能需要被修改**才能解决这个 issue。\n\n"
        "规则：\n"
        "1. 依据 issue 描述与每个候选的语义对应关系判断；\n"
        "2. 列表**编号顺序是随机的**，与相关性无关，不要因为编号靠前就选它；\n"
        "3. 函数体长度不代表相关，不要因为行数多就选它；\n"
        "4. 按可能性从高到低排序。\n\n"
        "=== ISSUE ===\n" + issue_text[:3000] + "\n\n"
        "=== 候选函数 ===\n" + cand_txt + "\n\n"
        "只输出 JSON，不要任何解释：\n"
        '{"ranking": [编号1, 编号2, 编号3, 编号4, 编号5]}  （按可能性降序）'
    )


def parse_ranking(text, n_cand):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return None
    r = obj.get("ranking")
    if not isinstance(r, list):
        return None
    out = []
    for x in r:
        try:
            i = int(x)
        except Exception:
            continue
        if 1 <= i <= n_cand and i not in out:
            out.append(i)
    return out or None


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tot = 0.0
    for i in range(k + 1):
        tot += math.comb(n, i)
    return min(1.0, 2.0 * tot / (2 ** n))


def main():
    print("=" * 92)
    print("PREREG（运行前冻结）")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))
    if not llm.available():
        print("!! LLM 未配置，退出")
        sys.exit(2)

    prep = ROOT / "scratch/prep_v2/rows.jsonl"
    if not prep.exists():
        print("!! 缺 scratch/prep_v2/rows.jsonl，先跑 2026-11-13-m8-funcprep-v2.py")
        sys.exit(2)

    gold = E.load_gold(P0.lite_ids())
    all_tasks = sorted(i for i in gold if gold[i]["targets"])
    gold_total_all = sum(len(gold[i]["targets"]) for i in all_tasks)

    # 题集：gold 在候选内（由 prep v2 精确给出）
    ok_iids = []
    with prep.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            b = r["by_nfile"].get(str(NFILE))
            if b and b["gold_in_cand"] > 0:
                ok_iids.append(r["iid"])
    ok_iids.sort()
    print()
    print("公平题集 %d 题（gold 落在前 %d 文件的非测试候选内）" % (len(ok_iids), NFILE))
    print("=" * 92, flush=True)

    spent = 0
    calls = 0
    samples = []
    skipped = []
    t_start = time.time()

    for ti, iid in enumerate(ok_iids, 1):
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid)
        w.build(terms, q_text=text)
        allf = w.all_functions()
        files = wfiles(allf, NFILE)
        fs = set(files)
        cand = [f for f in allf
                if f["path"] in fs and not P0._is_test_path(f["path"])]
        cand.sort(key=lambda f: f["s0_rank"])
        if not cand:
            skipped.append((iid, "no_cand"))
            continue
        tg = {(a, b) for a, b in gold[iid]["targets"]}
        golds = [t for t in tg if t in {(c["path"], c["qname"]) for c in cand}]
        if not golds:
            skipped.append((iid, "gold_not_in_cand"))
            continue

        # 候选原始记录（BM25 序），附描述
        dmax = desc_chars(len(cand))
        items = []
        for rank, c in enumerate(cand, 1):
            items.append({"qname": c["qname"], "path": c["path"],
                          "nlines": (c.get("end") or 0) - (c.get("start") or 0) + 1,
                          "in_file_rank": c.get("in_file_rank") or 0,
                          "desc": FD.describe_func(w, c, max_chars=dmax),
                          "bm25_rank": rank})

        # 呈现顺序打乱（每题稳定 seed，两臂共用同一顺序）
        # 必须用 crc32 而不是 hash()：Python 的 str hash 每进程随机化，
        # 用 hash() 会让两次运行得到不同顺序，结果不可复现。
        order = list(range(len(items)))
        random.Random(zlib.crc32(iid.encode("utf-8"))).shuffle(order)
        pres = []
        for idx, k in enumerate(order, 1):
            it = dict(items[k])
            it["idx"] = idx
            pres.append(it)

        rec = {"iid": iid, "n_cand": len(cand),
               "gold": [list(g) for g in golds], "arms": {}, "prompt_tok": {}}

        for arm in ARMS:
            with_desc = (arm == "L_desc")
            prompt = build_prompt(text, pres, with_desc)
            est = len(prompt) // 3
            if est > MAX_PROMPT_TOKENS:
                rec["arms"][arm] = None
                rec["prompt_tok"][arm] = est
                skipped.append((iid, "%s:prompt_too_long:%d" % (arm, est)))
                continue
            if spent >= TOTAL_TOKEN_CAP or calls >= MAX_CALLS:
                print("!! 达到成本上限，停止（已跑 %d 题）" % ti, flush=True)
                break

            t0 = time.time()
            try:
                txt, usage = llm.call_text(prompt, max_tokens=140, verbose=False)
            except Exception as e:
                skipped.append((iid, "%s:call_fail:%s" % (arm, str(e)[:60])))
                rec["arms"][arm] = None
                continue
            calls += 1
            spent += usage["prompt_tokens"] + usage["completion_tokens"]
            rec["prompt_tok"][arm] = usage["prompt_tokens"]
            rank = parse_ranking(txt, len(pres))
            if rank:
                m = {pres[i - 1]["qname"] + "\x00" + pres[i - 1]["path"]: pos
                     for pos, i in enumerate(rank, 1)}
            else:
                m = {}
            rec["arms"][arm] = m
            dt = time.time() - t0
            wait = max(0.0, SLEEP_BETWEEN - dt)
            if wait:
                time.sleep(wait)

        # **必须关**：不清 pool.Pool._cache 会按快照线性累积（见 RSS_LIMIT_MB）
        w.close()
        del w, allf
        gc.collect()
        if _rss_mb() > RSS_LIMIT_MB:
            print("!! RSS %.0f MB 超上限，主动退出（已落盘 %d 题）" % (_rss_mb(), len(samples)),
                  flush=True)
            break

        # 汇总样本（三臂统一以 (path, qname) 为键）
        bm = {it["qname"] + "\x00" + it["path"]: it["bm25_rank"] for it in items}
        for g in golds:
            key = g[1] + "\x00" + g[0]
            s = {"iid": iid, "gold": list(g), "bm25_rank": bm.get(key)}
            for arm in ARMS:
                a = rec["arms"].get(arm)
                s[arm + "_rank"] = None if not a else a.get(key)
            s["n_cand"] = rec["n_cand"]
            for arm in ("L_name", "L_desc"):
                s[arm + "_prompt_tok"] = rec["prompt_tok"].get(arm)
            samples.append(s)

        if ti % 5 == 0 or ti == len(ok_iids):
            print("  [%3d/%d] %-32s cand=%3d  %.1f 分钟  tok=%d"
                  % (ti, len(ok_iids), iid, len(cand),
                     (time.time() - t_start) / 60, spent), flush=True)
        if calls >= MAX_CALLS or spent >= TOTAL_TOKEN_CAP:
            break

    print()
    print("=" * 92)
    print("完成 %d 次调用，累计 token %d，样本 %d 条" % (calls, spent, len(samples)))
    if skipped:
        from collections import Counter
        print("跳过：", dict(Counter(w for _, w in skipped)))
    if not samples:
        print("!! 无有效样本，不写结论")
        sys.exit(3)

    # ---------------------------------------------------------------- 评估
    def hit(arm, k):
        return sum(1 for s in samples
                   if s[arm] is not None and s[arm] <= k)

    n = len(samples)
    print()
    print("%-6s %12s %12s %12s %10s %10s" %
          ("K", "B_bm25", "L_name", "L_desc", "desc-name", "desc-bm25"))
    res = {}
    for k in K_EVAL:
        b = hit("bm25_rank", k)
        ln = hit("L_name_rank", k)
        ld = hit("L_desc_rank", k)
        res[k] = {"bm25": b, "name": ln, "desc": ld}
        print("%-6d %6d(%5.2f%%) %6d(%5.2f%%) %6d(%5.2f%%) %+9.2fpp %+9.2fpp"
              % (k, b, 100.0 * b / n, ln, 100.0 * ln / n, ld, 100.0 * ld / n,
                 100.0 * (ld - ln) / n, 100.0 * (ld - b) / n))

    def mcnemar(a_arm, b_arm, k):
        only_a = only_b = 0
        for s in samples:
            ha = s[a_arm] is not None and s[a_arm] <= k
            hb = s[b_arm] is not None and s[b_arm] <= k
            if ha and not hb:
                only_a += 1
            elif hb and not ha:
                only_b += 1
        return only_a, only_b, mcnemar_exact(only_a, only_b)

    print()
    for k in (1, 3):
        a, b2, p = mcnemar("L_desc_rank", "L_name_rank", k)
        print("McNemar @%d  L_desc vs L_name : desc独有 %2d / name独有 %2d  p=%.4f"
              % (k, a, b2, p))
        a, b2, p = mcnemar("L_desc_rank", "bm25_rank", k)
        print("McNemar @%d  L_desc vs B_bm25 : desc独有 %2d / bm25独有 %2d  p=%.4f"
              % (k, a, b2, p))

    toks = [s["L_desc_prompt_tok"] for s in samples if s["L_desc_prompt_tok"]]
    toks_n = [s["L_name_prompt_tok"] for s in samples if s["L_name_prompt_tok"]]
    med = int(st.median(toks)) if toks else 0
    print()
    print("prompt token  L_name 中位 %s  L_desc 中位 %s  均值 %.0f  最大 %s"
          % (int(st.median(toks_n)) if toks_n else "-", med,
             st.mean(toks) if toks else 0, max(toks) if toks else "-"))

    cov = n / max(1, gold_total_all)
    print("覆盖率：%d / %d = %.2f%%（全部 294 题 gold）" % (n, gold_total_all, 100 * cov))

    d_ln = 100.0 * (res[3]["desc"] - res[3]["name"]) / n
    d_lb = 100.0 * (res[3]["desc"] - res[3]["bm25"]) / n
    _a, _b, p_ln = mcnemar("L_desc_rank", "L_name_rank", 3)
    P1 = d_ln >= 8.0
    P2 = p_ln < 0.05
    P3 = d_lb >= 10.0
    P4 = med <= 3000
    P5 = cov >= 0.60
    print()
    print("=== 判定 ===")
    print("  P-1 信息量净价值 L_desc-L_name R@3 %+.2fpp >= +8pp : %s"
          % (d_ln, "PASS" if P1 else "FAIL"))
    print("  P-2 McNemar(desc vs name) p=%.4f < 0.05          : %s"
          % (p_ln, "PASS" if P2 else "FAIL"))
    print("  P-3 对基线 L_desc-B_bm25 R@3 %+.2fpp >= +10pp    : %s"
          % (d_lb, "PASS" if P3 else "FAIL"))
    print("  P-4 prompt 中位 %d <= 3000                       : %s"
          % (med, "PASS" if P4 else "FAIL"))
    print("  P-5 覆盖率 %.2f%% >= 60%%                          : %s"
          % (100 * cov, "PASS" if P5 else "FAIL"))
    core = P1 and P2 and P3
    print("  => 核心三条（P-1/P-2/P-3）%s" % ("全过，方向成立" if core else "未全过"))

    out = {"prereg": PREREG, "n_samples": n, "n_tasks": len(ok_iids),
           "n_calls": calls, "spent_tokens": spent,
           "task_set": ok_iids, "res": {str(k): v for k, v in res.items()},
           "gold_total_all": gold_total_all, "coverage": cov,
           "prompt_tok": {"name_median": int(st.median(toks_n)) if toks_n else None,
                          "desc_median": med,
                          "desc_mean": st.mean(toks) if toks else None,
                          "desc_max": max(toks) if toks else None},
           "verdict": {"P-1": P1, "P-2": P2, "P-3": P3, "P-4": P4,
                       "P-5": P5, "core": core},
           "skipped": skipped, "samples": samples}
    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%dT%H%M")
    dst = ROOT / ("runs/early-probes/009-mechanism-library/%s-llm-funcrank3" % ts)
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", dst / "summary.json")


if __name__ == "__main__":
    main()
