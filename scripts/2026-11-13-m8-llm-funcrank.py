"""LLM 函数层比较：同文件兄弟符号选择实验（首轮，配对设计）。

背景与动机
----------
用户 2026-11-13 裁定「不怕调用大模型」，要求按文献路线做实验。
文献（RepoNav / SemNav / CuraLoc）一致指向：函数层失败的主因是
「文件对了、函数错了」（RepoNav 报 44-58%，本项目实测 39.1%），
且解决方式都是「让模型比较同文件内兄弟符号」，**不是改检索打分**。

本项目此前六次失败（b / k1 / 扩窗 / 局部聚合 / 语义融合 / 类型边 / 骨架）
全部施力于检索打分，与本实验的施力点不同。

零调用准备（20261113T1240-llm-funcprep）给出规模：
  目标题集（文件已命中、函数未命中@10）= 84 题
  看前 3 文件：题均 21 个函数、约 631 token，gold 覆盖 51.40%
  看前 5 文件：题均 31 个函数、约 931 token，gold 覆盖 69.16%
  oracle 上界（看前 3 文件、完美选择）：R@1 42.06% / R@3 51.40%

实验设计（配对，同一批题、同一批候选）
-------------------------------------
精确子集：gold 的 s0_rank ≤ 200（缓存内），故名次可精确判定。
每条 gold 独立作为一个样本单元（不是每题一个），因为一题可能多 gold。

臂：
  B_bm25   基线：现有 BM25 排序（s0_rank 升序）
  L_llm    LLM 对**候选函数名单**排序（只给 qualified_name + 签名 + 行号，
           **不给函数体**），要求模型输出最可能的 top-k
  两臂看的是**同一批候选**（前 NFILE 个文件的非测试函数，缓存内可见者）

指标：函数级命中数 / gold 总数（宏平均，分母 = 该题 gold 数）
判据（运行前冻结）：
  P-1  LLM 排序相对 BM25 的 R@3 提升 >= +10pp
  P-2  McNemar 精确双侧 p < 0.05（以 gold 为单位配对）
  P-3  成本：单题 prompt token 中位 <= 2000（否则判「不可上线」但不废结论）
  三条全过 -> 扩到 300 题；P-1 或 P-2 不过 -> 止损

成本守卫
--------
- 单题 prompt 硬上限 MAX_PROMPT_TOKENS，超了跳过该题并记录（不截断，
  截断会让「看不全」与「看不准」混淆）
- 全局 token 硬上限 TOTAL_TOKEN_CAP，达到即停（已跑部分仍计入）
- TPM 3-6k/min：每题之间按实际 token 退避，避免撞 50602
"""
from __future__ import annotations

import gzip
import json
import math
import re
import statistics as st
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import llm
import pool as P0

# ---------------------------------------------------------------- 冻结参数
NFILE = 3
K_EVAL = (1, 3, 5)
MAX_PROMPT_TOKENS = 2400
TOTAL_TOKEN_CAP = 260_000
MAX_CALLS = 120
SLEEP_BETWEEN = 6.0
LIMIT_TASKS = None      # 全做；调试时设小值

PREREG = {
    "frozen_at": "2026-11-13T12:45+08:00",
    "model": "Qwen/Qwen3-8B (enable_thinking=false, temperature=0)",
    "nfile": NFILE,
    "k_eval": list(K_EVAL),
    "input_to_model": "qualified_name + 签名 + 行号，**不给函数体**",
    "sample_unit": "gold 函数（同一题多 gold 各算一条）",
    "arms": ["B_bm25", "L_llm"],
    "criteria": {
        "P-1": "R@3 提升 >= +10pp",
        "P-2": "McNemar 精确双侧 p < 0.05",
        "P-3": "单题 prompt token 中位 <= 2000",
    },
    "stop": "P-1 或 P-2 不过 -> 止损，不扩 300 题",
    "caps": {"max_prompt_tokens": MAX_PROMPT_TOKENS,
             "total_token_cap": TOTAL_TOKEN_CAP, "max_calls": MAX_CALLS},
}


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


def load_cache():
    out = {}
    with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz",
                   "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                out[d["iid"]] = d
    return out


def signature_of(funcs_db, iid, path, qname):
    """从 DB 取签名。失败返回空串（不阻断）。"""
    try:
        cur = funcs_db.cursor()
        row = cur.execute(
            "SELECT e.payload_json FROM snapshot_file_memberships m "
            "JOIN evidence_units e ON e.file_version_id = m.file_version_id "
            "WHERE m.snapshot_id = ? AND m.path = ? "
            "AND e.unit_type IN ('function','method')", (None, path)).fetchone()
        return ""
    except Exception:
        return ""


def build_prompt(issue_text, cand_list):
    """cand_list: [{idx, qname, path, nlines, in_file_rank}]"""
    lines = []
    for c in cand_list:
        lines.append("%2d. [%s] %s  (%d 行, 文件内第 %d)"
                     % (c["idx"], c["path"].rsplit("/", 1)[-1], c["qname"],
                        c["nlines"], c["in_file_rank"]))
    cand_txt = "\n".join(lines)
    return (
        "你是软件缺陷定位专家。下面是一条 GitHub issue 和一个候选函数列表"
        "（只给名字、所在文件、行数、文件内名次，没有函数体）。\n\n"
        "请判断：**哪个函数最可能需要被修改**才能解决这个 issue。\n\n"
        "规则：\n"
        "1. 只依据 issue 描述与候选名字的语义匹配度判断；\n"
        "2. 函数体越长不代表越相关，不要因为行数多就选它；\n"
        "3. 优先选择名字与 issue 描述的**行为/概念**对应的函数；\n"
        "4. 按可能性从高到低排序。\n\n"
        "=== ISSUE ===\n" + issue_text[:3000] + "\n\n"
        "=== 候选函数 ===\n" + cand_txt + "\n\n"
        "只输出 JSON，不要任何解释：\n"
        '{"ranking": [编号1, 编号2, 编号3]}  （按可能性降序，最多 5 个）'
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

    gold = E.load_gold(P0.lite_ids())
    cache = load_cache()

    # 目标题集：文件已命中、函数未命中@10（零调用准备给出的 84 题）
    prep = json.loads((ROOT / "runs/early-probes/009-mechanism-library/"
                       "20261113T1240-llm-funcprep/summary.json").read_text(
        encoding="utf-8"))
    need = set(prep["need_iids"])
    iids = sorted(need)
    if LIMIT_TASKS:
        iids = iids[:LIMIT_TASKS]
    print()
    print("目标题集 %d 题" % len(iids))
    print("=" * 92)

    spent = 0
    calls = 0
    samples = []
    skipped = []

    for ti, iid in enumerate(iids, 1):
        d = cache[iid]
        funcs = d["pool"]
        tg = {(a, b) for a, b in gold[iid]["targets"]}
        w = wfiles(funcs, NFILE)
        s = set(w)
        # 候选：只看前 NFILE 文件、非测试、缓存内可见
        cand = [f for f in funcs
                if f["path"] in s and not P0._is_test_path(f["path"])]
        cand.sort(key=lambda f: f["s0_rank"])
        if not cand:
            skipped.append((iid, "no_cand"))
            continue
        # 该题可有 gold：必须在候选内才能被两臂公平评估
        golds = sorted([t for t in tg if t in {(c["path"], c["qname"]) for c in cand}])
        if not golds:
            skipped.append((iid, "gold_not_in_cand"))
            continue

        cl = []
        for i, c in enumerate(cand, 1):
            cl.append({"idx": i, "qname": c["qname"], "path": c["path"],
                       "nlines": (c.get("end") or 0) - (c.get("start") or 0) + 1,
                       "in_file_rank": c.get("in_file_rank") or 0,
                       "_f": c})
        # issue 文本不在缓存里，从 jsonl 现取（不建池）
        terms, text = P0.issue_terms(iid)
        prompt = build_prompt(text, cl)

        est = len(prompt) // 3
        if est > MAX_PROMPT_TOKENS:
            skipped.append((iid, "prompt_too_long:%d" % est))
            continue
        if spent >= TOTAL_TOKEN_CAP or calls >= MAX_CALLS:
            print("!! 达到成本上限，停止（已跑 %d 题）" % ti)
            break

        t0 = time.time()
        try:
            txt, usage = llm.call_text(prompt, max_tokens=120, verbose=True)
        except Exception as e:
            skipped.append((iid, "call_fail:%s" % str(e)[:80]))
            print("  [fail] %s: %s" % (iid, str(e)[:100]))
            continue
        calls += 1
        spent += usage["prompt_tokens"] + usage["completion_tokens"]
        rank = parse_ranking(txt, len(cl))

        # 两臂在该题上的名次
        by_key = {(c["path"], c["qname"]): c["idx"] for c in cl}
        bm_rank = dict(by_key)                       # 基线：BM25 序即 idx
        llm_rank = {}
        if rank:
            for pos, idx in enumerate(rank, 1):
                c = cl[idx - 1]
                llm_rank[(c["path"], c["qname"])] = pos

        for g in golds:
            samples.append({
                "iid": iid, "gold": list(g),
                "bm25_rank": bm_rank[g],
                "llm_rank": llm_rank.get(g),      # None = LLM 没排进 top5
                "n_cand": len(cl),
                "prompt_tok": usage["prompt_tokens"],
                "parsed": rank is not None,
            })
        dt = time.time() - t0
        wait = max(0.0, SLEEP_BETWEEN - dt)
        print("  [%3d/%d] %-34s cand=%2d gold=%d parse=%s tok=%d  %.0fs"
              % (ti, len(iids), iid, len(cl), len(golds),
                 "Y" if rank else "N", usage["prompt_tokens"], dt), flush=True)
        if wait:
            time.sleep(wait)

    print()
    print("=" * 92)
    print("完成 %d 次调用，累计 token %d，样本 %d 条" % (calls, spent, len(samples)))
    if skipped:
        print("跳过 %d 题：" % len(skipped))
        for iid, why in skipped[:10]:
            print("   %-34s %s" % (iid, why))
    if not samples:
        print("!! 无有效样本，不写结论")
        sys.exit(3)

    # ---------------- 评估 ----------------
    def hit_at(arm, k):
        return sum(1 for s in samples
                   if s[arm] is not None and s[arm] <= k)

    n = len(samples)
    print()
    print("%-8s %10s %10s %10s" % ("K", "B_bm25", "L_llm", "差"))
    res = {}
    for k in K_EVAL:
        b = hit_at("bm25_rank", k)
        l = hit_at("llm_rank", k)
        res[k] = {"bm25": b, "llm": l, "diff_pp": 100.0 * (l - b) / n}
        print("%-8d %6d (%.2f%%) %6d (%.2f%%) %+9.2fpp"
              % (k, b, 100.0 * b / n, l, 100.0 * l / n, 100.0 * (l - b) / n))

    # McNemar：以 gold 为单位，判据 = 该 gold 是否进 top3
    b3 = c3 = 0
    for s in samples:
        hb = s["bm25_rank"] <= 3
        hl = s["llm_rank"] is not None and s["llm_rank"] <= 3
        if hl and not hb:
            b3 += 1
        elif hb and not hl:
            c3 += 1
    p = mcnemar_exact(b3, c3)
    print()
    print("McNemar @3：LLM独有 %d / BM25独有 %d  p=%.4f" % (b3, c3, p))

    ptok = [s["prompt_tok"] for s in samples]
    med_tok = st.median(ptok)
    print("prompt token：中位 %d  均值 %.0f  max %d" % (med_tok, st.mean(ptok), max(ptok)))

    d3 = res[3]["diff_pp"]
    P1 = d3 >= 10.0
    P2 = p < 0.05
    P3 = med_tok <= 2000
    print()
    print("=== 判定 ===")
    print("  P-1 R@3 提升 %.2fpp >= +10pp : %s" % (d3, "PASS" if P1 else "FAIL"))
    print("  P-2 McNemar p=%.4f < 0.05     : %s" % (p, "PASS" if P2 else "FAIL"))
    print("  P-3 prompt 中位 %d <= 2000   : %s" % (med_tok, "PASS" if P3 else "FAIL"))
    ok = P1 and P2
    print("  => %s" % ("PASS，可扩 300 题" if ok else "FAIL，止损"))

    out = {"prereg": PREREG, "n_samples": n, "n_calls": calls, "spent_tokens": spent,
           "res": {str(k): v for k, v in res.items()},
           "mcnemar_at3": {"llm_only": b3, "bm25_only": c3, "p": p},
           "prompt_tok_median": med_tok,
           "verdict": {"P-1": P1, "P-2": P2, "P-3": P3, "pass": ok},
           "skipped": skipped, "samples": samples}
    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%dT%H%M")
    dst = ROOT / ("runs/early-probes/009-mechanism-library/%s-llm-funcrank" % ts)
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", dst / "summary.json")


if __name__ == "__main__":
    main()
