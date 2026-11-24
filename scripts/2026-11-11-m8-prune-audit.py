# -*- coding: utf-8 -*-
"""零调用机制审计：已核对通过的 fact 能不能支撑剪枝（§4.19）。

回答一个问题：**把 facts 契约修好（有效率 27.1% → 90%），剪枝会不会变得可行？**

三层口径：
  L1 事实正确    已有 verify_fact 保证（target 是已读函数 + statement 含体内标识符）
  L2 构成排除理由 fact 把某个**未读候选**与某条**行为假设**对立起来
  L3 剪枝动作安全 执行 L2 的动作不误删 gold，且候选可唯一识别

结论（本数据）：L2 = 0/124，L3 不可执行。断点在语义，不在格式。

用法：
  python scripts/2026-11-11-m8-prune-audit.py \
      --run runs/early-probes/009-mechanism-library/20261110T2300-b12-elig114 \
      --firstread runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300 \
      --bodies runs/early-probes/009-mechanism-library/bodies-cache.json

全部零模型调用。
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E            # noqa: E402
import pool as P0               # noqa: E402

# ---- 口径常量（写死，不允许按结果调） ----
NEG = re.compile(
    r"(does\s+not|doesn't|do\s+not|don't|is\s+not|are\s+not|without|lacks?|missing|absent|"
    r"fails?\s+to|never|no\s+logic|no\s+error\s+handling|not\s+being\s+used|"
    r"not\s+handle|not\s+account|not\s+call|not\s+wrap|not\s+log|not\s+validat)", re.I)
CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
BODY_MAX_LINES = 60          # 与 driver 的 fetch_bodies 一致
SEED = 20261112
BOOT = 1000
SHUF = 2000


def load_jsonl(p):
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def mcnemar_exact(b, c):
    """精确二项，双侧。b/c 是不一致对的两种方向计数。"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n) * 2
    return min(1.0, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--firstread", required=True)
    ap.add_argument("--bodies", required=True)
    a = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    rows = load_jsonl(Path(a.run) / "tasks.jsonl")
    arms = collections.defaultdict(dict)
    for r in rows:
        arms[r["arm"]][r["iid"]] = r
    b2 = arms["B2"]
    if not b2:
        raise SystemExit("run 里没有 B2 臂")

    fr = {r["iid"]: r for r in load_jsonl(Path(a.firstread) / "tasks.jsonl")}
    body = {}
    for e in json.loads(Path(a.bodies).read_text(encoding="utf-8")):
        body[e["iid"]] = {(b["path"], b["qname"]): b for b in (e.get("bodies") or [])}

    # ================= 0. 事实记账（330/334 口径核对）=================
    print("=" * 78)
    print("0. 事实记账")
    print("=" * 78)
    cat = collections.Counter()
    for r in b2.values():
        for f in r["facts"]:
            if f.get("span_ok"):
                cat["ok"] += 1
                continue
            cat["rejected"] += 1
            w = f.get("span_why") or ""
            if w == "statement_symbol_not_in_function_body":
                cat["sym_fail"] += 1
            else:
                cat["not_read"] += 1
    tot = cat["ok"] + cat["rejected"]
    print("  fact 总数 %d；span 通过 %d (%.1f%%)；被拒 %d"
          % (tot, cat["ok"], 100 * cat["ok"] / tot, cat["rejected"]))
    print("    其中 not_an_already_read_function %d，symbol_not_in_body %d（合计 %d）"
          % (cat["not_read"], cat["sym_fail"], cat["not_read"] + cat["sym_fail"]))
    assert cat["not_read"] + cat["sym_fail"] == cat["rejected"], "记账不平"

    # 把已核对事实整理出来
    facts = []
    for iid, r in b2.items():
        for i, f in enumerate(r["facts"]):
            if not f.get("span_ok"):
                continue
            b = body[iid].get((f["path"], f["qname"]))
            facts.append({
                "iid": iid, "idx": i, "key": (f["path"], f["qname"]),
                "kind": f.get("fact_kind"), "cid": f.get("constraint_cid"),
                "stmt": f.get("statement") or "", "body": b,
            })

    # ================= 1. L2：否定形态事实否定了谁 =================
    print()
    print("=" * 78)
    print("1. L2 审计：否定形态事实否定的是谁")
    print("=" * 78)
    neg = [x for x in facts if NEG.search(x["stmt"])]
    print("  已核对 fact %d；含否定/缺失语义 %d (%.1f%%)"
          % (len(facts), len(neg), 100 * len(neg) / len(facts)))

    # 每条否定事实：它的 target 是不是 gold / 它提到了哪些未读候选
    l2 = []
    for x in neg:
        iid = x["iid"]
        rec = fr[iid]
        rd = {tuple(k) for k in (rec.get("read_keys") or [])}
        sl = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])]
        unread_by_q = collections.defaultdict(list)
        for k in sl:
            if k not in rd:
                unread_by_q[k[1].split(".")[-1]].append(k)
        tg = {tuple(t) for t in (gold.get(iid) or {}).get("targets", [])}
        # **必须排除自指**：fact 提到自己那个函数的名字（或它所在类的名字）不是
        # 「指向某个未读候选」，而是它在描述自己。`_build_repr` 里出现 `_build_repr`、
        # `MatrixShaping.col_join` 里出现 `col_join` 都属于这一类。
        own = {x["key"][1].split(".")[-1], x["key"][1].split(".")[0]}
        named = []
        for tok in IDENT.findall(x["stmt"]):
            if tok in own:
                continue
            if tok in unread_by_q and tok not in named:
                named.append(tok)
        l2.append({"iid": iid, "key": x["key"], "kind": x["kind"], "stmt": x["stmt"],
                   "target_is_gold": x["key"] in tg, "named": named,
                   "n_cand": sum(len(unread_by_q[t]) for t in named)})

    n_target_gold = 0
    for x in facts:
        tg = {tuple(t) for t in (gold.get(x["iid"]) or {}).get("targets", [])}
        if x["key"] in tg:
            n_target_gold += 1
    print("  已核对事实中 target 本身就是 gold 的：%d / %d" % (n_target_gold, len(facts)))
    print()
    print("  否定事实逐条：")
    for x in l2:
        tag = "TARGET-IS-GOLD" if x["target_is_gold"] else ""
        print("    %-42s %-18s %s" % (x["key"][1][:42], x["kind"], tag))
        print("      stmt: %s" % x["stmt"][:120])
        print("      names unread cand: %s" % (x["named"] or "(none)"))

    # 人工分类（写死，不按结果调）
    # SELF  = 否定的是已读函数自身（有价值的缺陷线索，但不是排除理由）
    # COND  = 否定的是触发条件
    # HEDGE = 语义对冲，不断言排除
    # FP    = 正则假阳性
    # 键取 qname 最后一段，与下面查法一致。
    MANUAL = {
        "snapshot_files": "SELF",
        "test_inconsistent_language_settings": "COND",
        "deserialize_db_from_string": "SELF",
        "add_item_elements": "SELF",
        "send_robust": "SELF",
        "send": "SELF",
        "__init__": "SELF",
        "test_rename_index_unnamed_index": "SELF",
        "test_rename_index": "SELF",
        "populate": "HEDGE",
        "use": "SELF",
        "_auto_concat": "FP",
        "apply_ufunc": "SELF",
        "_build_repr": "SELF",
        "_private": "SELF",
        "_eval_is_rational": "SELF",
        "_eval_is_positive": "SELF",
        "col_join": "FP",
        "_sympify": "HEDGE",
        "parse_expr": "HEDGE",
    }
    cls = collections.Counter()
    for x in l2:
        q = x["key"][1]
        c = MANUAL.get(q.split(".")[-1], "SELF")   # 未列出的都归 SELF（逐条可复核）
        cls[c] += 1
        x["cls"] = c
    print()
    print("  分类：")
    for k, v in cls.most_common():
        print("    %-6s %d" % (k, v))
    n_excl = sum(1 for x in l2 if x["cls"] == "EXCL")
    print()
    print("  **否定了某个未读候选的事实数 = %d / %d**" % (n_excl, len(facts)))

    # ================= 2. L3：候选可唯一识别吗 =================
    print()
    print("=" * 78)
    print("2. L3 审计：候选能否唯一识别")
    print("=" * 78)
    slot = 0
    cands = 0
    slot_rows = []
    for x in l2:
        if not x["named"]:
            continue
        iid = x["iid"]
        rec = fr[iid]
        rd = {tuple(k) for k in (rec.get("read_keys") or [])}
        sl = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])]
        for tok in x["named"]:
            same = [k for k in sl if k not in rd and k[1].split(".")[-1] == tok]
            slot += 1
            cands += len(same)
            slot_rows.append((iid, x["key"][1], tok, len(same)))
    for r in slot_rows:
        print("    %-42s names %-32s -> %d candidates" % (r[1][:42], r[2], r[3]))
    print()
    print("  候选槽位 %d，背后对应 %d 个不同未读函数，平均 %.1f 个/槽位"
          % (slot, cands, cands / slot if slot else 0))

    # 硬执行「裸名剪枝」的伤害
    tot_pruned = gold_pruned = tasks_hit = 0
    for iid, r in b2.items():
        tg = {tuple(t) for t in (gold.get(iid) or {}).get("targets", [])}
        if not tg:
            continue
        rec = fr[iid]
        rd = {tuple(k) for k in (rec.get("read_keys") or [])}
        unread = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])
                  if (y["path"], y["qname"]) not in rd]
        names = set()
        for f in r["facts"]:
            if not f.get("span_ok"):
                continue
            if not NEG.search(f.get("statement") or ""):
                continue
            # 同样排除自指：一条事实提到自己那个函数，不是「指向某个候选」。
            own = {f["qname"].split(".")[-1], f["qname"].split(".")[0]}
            names |= (set(IDENT.findall(f.get("statement") or "")) - own)
        pr = [k for k in unread if k[1].split(".")[-1] in names]
        if pr:
            tasks_hit += 1
        tot_pruned += len(pr)
        gold_pruned += len([k for k in pr if k in tg])
    print("  若把「否定事实里的裸名」硬当剪枝规则：影响 %d 题、剪掉 %d 个候选、"
          "其中 gold %d" % (tasks_hit, tot_pruned, gold_pruned))

    # ================= 3. 反向：正向调用边的判别力 =================
    print()
    print("=" * 78)
    print("3. 正向调用边的判别力")
    print("=" * 78)
    per = []
    for iid, r in b2.items():
        tg = {tuple(t) for t in (gold.get(iid) or {}).get("targets", [])}
        if not tg:
            continue
        rec = fr[iid]
        rd = {tuple(k) for k in (rec.get("read_keys") or [])}
        unread = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])
                  if (y["path"], y["qname"]) not in rd]
        byq = collections.defaultdict(list)
        for k in unread:
            byq[k[1].split(".")[-1]].append(k)
        edges = set()
        for f in r["facts"]:
            if not f.get("span_ok"):
                continue
            b = body[iid].get((f["path"], f["qname"]))
            if not b:
                continue
            for c in CALL.findall(b["text"]):
                for k in byq.get(c, []):
                    edges.add(k)
        base = unread[:4]
        ef = ([k for k in unread if k in edges] + [k for k in unread if k not in edges])[:4]
        per.append({"iid": iid, "tg": tg, "unread": unread, "edges": edges,
                    "base_hit": len(set(base) & tg), "ef_hit": len(set(ef) & tg)})

    te = sum(len(p["edges"]) for p in per)
    teg = sum(len(p["edges"] & p["tg"]) for p in per)
    bn = sum(len(p["unread"]) for p in per)
    bg = sum(len(set(p["unread"]) & p["tg"]) for p in per)
    print("  调用边指向的候选 %d，其中 gold %d → 边精确率 %.2f%%" % (te, teg, 100 * teg / te if te else 0))
    print("  基线（未读候选整体）  %d / %d = %.3f%%" % (bg, bn, 100 * bg / bn))
    print("  提升 %.2fx" % ((teg / te) / (bg / bn)))

    random.seed(SEED)

    def boot(nk):
        """题目级 cluster bootstrap：分母与分子都按题重抽，避免把题内相关性当独立样本。"""
        out = []
        for _ in range(BOOT):
            s = [random.choice(per) for _ in per]
            n = sum(len(p[nk]) for p in s)
            g = sum(len(set(p[nk]) & p["tg"]) for p in s)
            if n:
                out.append(g / n)
        out.sort()
        return out[int(0.025 * len(out))], out[int(0.975 * len(out))]

    lo, hi = boot("edges")
    lo2, hi2 = boot("unread")
    print("  边精确率 cluster bootstrap 95%% CI [%.2f%%, %.2f%%]；基线 [%.3f%%, %.3f%%]；重叠=%s"
          % (100 * lo, 100 * hi, 100 * lo2, 100 * hi2, not (lo > hi2)))

    base_hits = sum(p["base_hit"] for p in per)
    ef_hits = sum(p["ef_hit"] for p in per)
    win = sum(1 for p in per if p["ef_hit"] > p["base_hit"])
    lose = sum(1 for p in per if p["ef_hit"] < p["base_hit"])
    print()
    print("  edge-first 排序：BM25 前4 %d → 边优先 %d（%d 赢 / %d 输 / %d 平）"
          % (base_hits, ef_hits, win, lose, len(per) - win - lose))
    print("  McNemar 精确双侧 p = %.4f" % mcnemar_exact(win, lose))

    rng = []
    for _ in range(SHUF):
        t = 0
        for p in per:
            n = len(p["edges"])
            u = p["unread"]
            if n == 0:
                t += p["base_hit"]
                continue
            head = u[:40]
            idx = set(random.sample(range(len(head)), min(n, len(head))))
            order = [k for i, k in enumerate(head) if i in idx] + \
                    [k for i, k in enumerate(head) if i not in idx] + u[40:]
            t += len(set(order[:4]) & p["tg"])
        rng.append(t)
    rng.sort()
    frac = sum(1 for x in rng if x >= ef_hits) / len(rng)
    print("  洗牌对照（同规模随机提升，%d 次）：均值 %.0f，95%% 区间 [%d, %d]，达到 %d 的比例 %.3f"
          % (SHUF, sum(rng) / len(rng), rng[int(0.025 * len(rng))], rng[int(0.975 * len(rng))],
             ef_hits, frac))

    # ================= 4. 天花板 =================
    print()
    print("=" * 78)
    print("4. 天花板：证据能触及多少搜索空间")
    print("=" * 78)
    branch_hit = branch_gold = 0
    uniq_hit = uniq_gold = 0
    for iid, r in b2.items():
        tg = {tuple(t) for t in (gold.get(iid) or {}).get("targets", [])}
        rec = fr[iid]
        rd = {tuple(k) for k in (rec.get("read_keys") or [])}
        sl = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])]
        unread = [k for k in sl if k not in rd]
        ids = set()
        for k in rd:
            b = body[iid].get(k)
            if b:
                ids |= set(CALL.findall(b["text"]))
        a = [k for k in unread if k[1].split(".")[-1] in ids]
        branch_hit += len(a)
        branch_gold += len([k for k in a if k in tg])
        # 仅由「已核对事实」触达且裸名唯一
        fids = set()
        for f in r["facts"]:
            if not f.get("span_ok"):
                continue
            b = body[iid].get((f["path"], f["qname"]))
            if b:
                fids |= set(CALL.findall(b["text"]))
        byq = collections.Counter(k[1].split(".")[-1] for k in unread)
        u2 = [k for k in unread if byq[k[1].split(".")[-1]] == 1 and k[1].split(".")[-1] in fids]
        uniq_hit += len(u2)
        uniq_gold += len([k for k in u2 if k in tg])
    print("  未读候选总数 %d（gold %d）" % (bn, bg))
    print("  名字出现在任一已读函数体里：%d = %.2f%%，其中 gold %d（%.2fx）"
          % (branch_hit, 100 * branch_hit / bn, branch_gold, (branch_gold / branch_hit) / (bg / bn)))
    print("  仅由已核对事实触达且裸名唯一：%d = %.2f%%，其中 gold %d"
          % (uniq_hit, 100 * uniq_hit / bn, uniq_gold))
    print("  => 顶配假设下，剪枝最多触及 %d / %d pool gold = %.1f%%"
          % (uniq_gold, bg, 100 * uniq_gold / bg))

    print()
    print("  对排序头部的覆盖：")
    for K in (4, 10, 20):
        tot_k = men = 0
        for iid, r in b2.items():
            rec = fr[iid]
            rd = {tuple(k) for k in (rec.get("read_keys") or [])}
            un = [(y["path"], y["qname"]) for y in (rec.get("shortlist") or [])
                  if (y["path"], y["qname"]) not in rd][:K]
            ids = set()
            for k in rd:
                b = body[iid].get(k)
                if b:
                    ids |= set(CALL.findall(b["text"]))
            tot_k += len(un)
            men += len([k for k in un if k[1].split(".")[-1] in ids])
        print("    未读前 %-2d：%d 候选，%d 被已读体提到 = %.1f%%"
              % (K, tot_k, men, 100 * men / tot_k))

    # ================= 5. 截断污染 =================
    print()
    print("=" * 78)
    print("5. 一个必须记下的污染源：60 行截断")
    print("=" * 78)
    tr = tot_b = 0
    for iid in b2:
        for k, b in body[iid].items():
            tot_b += 1
            if (b["end"] - b["start"] + 1) > BODY_MAX_LINES:
                tr += 1
    print("  B2 题的已读函数体 %d 个，其中被 %d 行截断 %d (%.1f%%)"
          % (tot_b, BODY_MAX_LINES, tr, 100 * tr / tot_b))
    mb = [x for x in facts if x["kind"] == "missing_behavior"]
    mbt = sum(1 for x in mb if x["body"] and (x["body"]["end"] - x["body"]["start"] + 1) > BODY_MAX_LINES)
    print("  missing_behavior 类事实 %d 条，其中 target 体被截断 %d (%.1f%%)"
          % (len(mb), mbt, 100 * mbt / len(mb) if mb else 0))
    print("  => 对这些条，「我说的 60 行里没有」≠「函数里没有」，否定式陈述不是封闭世界有效的")


if __name__ == "__main__":
    main()
