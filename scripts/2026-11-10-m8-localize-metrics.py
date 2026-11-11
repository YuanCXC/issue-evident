"""S2a / S2a_3 统一评测器：定位能力 + 排序 + 难例 + 机制 + 效率。

指标定义（函数为分析单位，文件层另算）：
  Recall@K        真实 gold 函数中被命中的比例（跨题累加后求总比率）
  Acc@K           题级「全部 gold 函数都被命中」的比例 = 完整命中率
  NDCG@K          二值相关下的排序质量
  File MRR        预测文件序中第一个 gold 文件的倒数名次
  FullCoverage@K  仅 m>=2 的多目标题上的 Recall，避免被单目标题稀释
  New Gold@4      第二批选中的函数里，属于 gold 且首批未读的个数
  Recovery@4      首批未读 gold 中，第二批找回的比例

**预算口径必须写清**：A2 真实管线只读 6 个函数；三臂读 6+4=10 个。
不得把 @6 与 @10 混算，同一行内 K 恒定。

用法：
  python scripts/2026-11-10-m8-localize-metrics.py --firstread <dir>
  python scripts/2026-11-10-m8-localize-metrics.py --firstread <dir> --run <dir>
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0


def load_jsonl(p):
    p = Path(p)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def mrr_files(pred, gold_files):
    """预测文件序（按首次出现去重）里第一个 gold 文件的倒数名次。"""
    if not gold_files:
        return None
    seen = []
    for path, _q in pred:
        if path not in seen:
            seen.append(path)
    for i, path in enumerate(seen, 1):
        if path in gold_files:
            return 1.0 / i
    return 0.0


def ndcg(pred, gold, k):
    """二值相关的 NDCG@k。"""
    if not gold:
        return None
    top = pred[:k]
    dcg = 0.0
    for i, key in enumerate(top, 1):
        if key in gold:
            dcg += 1.0 / math.log2(i + 1)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(k, len(gold)) + 1))
    return dcg / idcg if idcg > 0 else 0.0


def score_task(pred_keys, gold, gold_files, k):
    """单题读数。pred_keys 已按输出顺序。"""
    gold = set(gold)
    top = pred_keys[:k]
    hit = [x for x in top if x in gold]
    return {
        "n_gold": len(gold),
        "n_hit": len(hit),
        "recall": (len(hit) / len(gold)) if gold else None,
        "full": (len(hit) == len(gold)) if gold else None,
        "ndcg": ndcg(top, gold, k),
        "file_mrr": mrr_files(top, set(gold_files)),
    }


def aggregate(rows):
    """rows: [(iid, per-task dict)]，以题为权重累加。"""
    fn = [(i, r) for i, r in rows if r["n_gold"] > 0]
    out = {"n_tasks": len(rows), "n_func_tasks": len(fn)}
    if fn:
        tot_g = sum(r["n_gold"] for _, r in fn)
        tot_h = sum(r["n_hit"] for _, r in fn)
        out["gold_total"] = tot_g
        out["hit_total"] = tot_h
        out["recall"] = tot_h / tot_g if tot_g else None
        out["acc"] = sum(1 for _, r in fn if r["full"]) / len(fn)
        nd = [r["ndcg"] for _, r in fn if r["ndcg"] is not None]
        out["ndcg"] = sum(nd) / len(nd) if nd else None
    fm = [r["file_mrr"] for _, r in rows if r["file_mrr"] is not None]
    out["file_mrr"] = sum(fm) / len(fm) if fm else None
    out["n_file_tasks"] = len(fm)
    return out


def fmt(v, pct=True):
    if v is None:
        return "—"
    return ("%.2f%%" % (100 * v)) if pct else ("%.4f" % v)


def block(title, m, k, multi_note=True):
    print("  Function Recall@%d = %s  (%d/%d)"
          % (k, fmt(m.get("recall")), m.get("hit_total") or 0, m.get("gold_total") or 0))
    print("  Function Acc@%d    = %s（全部 gold 都被命中的题占比）" % (k, fmt(m.get("acc"))))
    print("  Function NDCG@%d   = %s" % (k, fmt(m.get("ndcg"), pct=False)))
    print("  File MRR          = %s（%d 题）"
          % (fmt(m.get("file_mrr"), pct=False), m["n_file_tasks"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--firstread", required=True)
    ap.add_argument("--run", default=None)
    ap.add_argument("--k", type=int, default=10)
    a = ap.parse_args()

    gold_all = E.load_gold(P0.lite_ids())
    fr = load_jsonl(Path(a.firstread) / "tasks.jsonl")
    print("首轮记录 %d 条" % len(fr))
    print("指标 K = %d" % a.k)
    print()

    print("=" * 78)
    print("一、A2 真实管线（首读，预算 6 读）")
    print("=" * 78)
    rows = []
    for r in fr:
        iid = r["iid"]
        g = gold_all.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        gf = g.get("gold_files") or []
        pred = [tuple(x) for x in (r.get("read_keys") or [])]
        rows.append((iid, score_task(pred, tgt, gf, a.k)))
    m6 = aggregate(rows)
    print("  题数 %d（含函数级 gold %d），gold 函数合计 %d"
          % (m6["n_tasks"], m6["n_func_tasks"], m6.get("gold_total") or 0))
    block("A2", m6, a.k)

    multi = [(i, r) for i, r in rows if r["n_gold"] >= 2]
    if multi:
        tg = sum(r["n_gold"] for _, r in multi)
        th = sum(r["n_hit"] for _, r in multi)
        fc = sum(1 for _, r in multi if r["full"]) / len(multi)
        print("  Multi-target FullCoverage@%d = %s（%d 题 / %d gold；题级全命中 %s）"
              % (a.k, fmt(th / tg if tg else None), len(multi), tg, fmt(fc)))
        print("    对照全量 Recall %s —— 落差即单目标题的稀释量" % fmt(m6.get("recall")))

    tw = sum(x.get("wall_s") or 0 for x in fr)
    prompts = sum((x.get("tokens") or {}).get("prompt", 0) for x in fr)
    outs = sum((x.get("tokens") or {}).get("output", 0) for x in fr)
    calls = sum(x.get("gen_calls_real") or 0 for x in fr)
    uniq = sum(len({tuple(y) for y in (x.get("read_keys") or [])}) for x in fr)
    print()
    print("  效率：调用 %d 次 | prompt %d tok | output %d tok | 合计 %d tok"
          % (calls, prompts, outs, prompts + outs))
    print("        唯一读取函数 %d（%.2f/题）| 端到端 %.0f 秒（%.1f 分，均 %.1f 秒/题）"
          % (uniq, uniq / max(1, len(fr)), tw, tw / 60, tw / max(1, len(fr))))

    if not a.run:
        print()
        print("（未给 --run，跳过三臂部分）")
        return 0

    print()
    print("=" * 78)
    print("二、三臂（首读 6 + 第二批 4 = 10 读）")
    print("=" * 78)
    tr = load_jsonl(Path(a.run) / "tasks.jsonl")
    arms = sorted({r["arm"] for r in tr})
    print("  记录 %d 条，臂 %s" % (len(tr), arms))
    print()

    first_sets = {}
    sl_sets = {}
    for r in fr:
        first_sets[r["iid"]] = [tuple(x) for x in (r.get("read_keys") or [])]
        # **短名单从首轮记录取，不从三臂记录取**。三臂记录里没有 shortlist 字段
        # （它只落 pool / chosen 等派生量），早期版本直接读 r["shortlist"] 会恒为空，
        # 使 Recovery@4 显示 0/0——那是解析取错字段，不是模型没找回。
        sl_sets[r["iid"]] = {(x["path"], x["qname"])
                             for x in (r.get("shortlist") or [])}

    summary = {}
    for arm in arms:
        rr = [r for r in tr if r["arm"] == arm and r.get("status") == "ok"]
        rows_a = []
        ng4 = 0
        rec_pool = 0
        rec_hit = 0
        for r in rr:
            iid = r["iid"]
            g = gold_all.get(iid) or {}
            tgt = {(p, q) for (p, q) in g.get("targets", [])}
            gf = g.get("gold_files") or []
            first = first_sets.get(iid, [])
            chosen = [tuple(x) for x in (r.get("chosen") or [])]
            pred = first + chosen
            rows_a.append((iid, score_task(pred, tgt, gf, a.k)))
            pool = (tgt - set(first)) & sl_sets.get(iid, set())
            ng4 += len([x for x in chosen if x in tgt and x not in set(first)])
            rec_pool += len(pool)
            rec_hit += len([x for x in chosen if x in pool])
        ma = aggregate(rows_a)
        summary[arm] = ma
        print("  [%s] n=%d  题集 %d，gold %d"
              % (arm, len(rr), ma["n_func_tasks"], ma.get("gold_total") or 0))
        block(arm, ma, a.k)
        if arm != "B0":
            print("  New Gold@4     = %d 个（第二批选中的 gold 且首批未读）" % ng4)
            print("  Recovery@4     = %s  (%d/%d)"
                  % (fmt(rec_hit / rec_pool if rec_pool else None), rec_hit, rec_pool))
        print()

    if "B0" in summary:
        print("  差值（相对 B0′，同在 10 读预算下）：")
        for arm in arms:
            if arm == "B0":
                continue
            d_r = (summary[arm]["recall"] or 0) - (summary["B0"]["recall"] or 0)
            d_a = (summary[arm]["acc"] or 0) - (summary["B0"]["acc"] or 0)
            d_n = (summary[arm]["ndcg"] or 0) - (summary["B0"]["ndcg"] or 0)
            d_m = (summary[arm]["file_mrr"] or 0) - (summary["B0"]["file_mrr"] or 0)
            print("    %s - B0′: Recall %+.2fpp | Acc %+.2fpp | NDCG %+.4f | FileMRR %+.4f"
                  % (arm, 100 * d_r, 100 * d_a, d_n, d_m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
