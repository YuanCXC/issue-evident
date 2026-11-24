
"""B2 可行性检查（零模型调用）：先回答「是选择能力问题，还是候选组织问题」。

用户 turn 18 的判据写死为二分：
  (A) 60 个窗口内未读 gold 若**都在**第二批可选列表里 -> 瓶颈是选择能力，值得测 B2
  (B) 若其中有一部分根本不在可选列表里 -> 先修候选组织，不加模型判断

同时测「信息分层」：name-only / signature-only / body 三种可见范围在
同一候选池、同一读预算下的恢复率，给 B1（只看名称签名）一个可比的零调用上界。

产物：runs/early-probes/009-mechanism-library/20261110T1700-b2feas/summary.json
"""
from __future__ import annotations
import json, random, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

CAND_F_FILES = 15
K = 4


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []


def sig_of(P, f):
    """签名：起始行到冒号的那一行（def / async def）。"""
    rows = P.line_cache.get(f["path"])
    if not rows:
        return []
    for ln, toks in rows:
        if f["start"] <= ln <= f["end"]:
            return toks
    return []


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    rng = random.Random(20261112)

    rows = []
    pool_sizes = []
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt or not read:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        window = set(P.s0_paths[:CAND_F_FILES])
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        read_files = {f["path"] for f in read_funcs}

        cand = [f for f in P.functions
                if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
        cand_keys = [(f["path"], f["qname"]) for f in cand]
        cand_set = set(cand_keys)
        missed_window = tgt & cand_set
        missed_all = tgt - read_keys
        if not missed_all:
            P.close(); continue

        pool_sizes.append(len(cand))
        rows.append({
            "iid": iid,
            "n_missed_all": len(missed_all),
            "n_missed_window": len(missed_window),
            "n_pool": len(cand),
            "n_read_files": len(read_files),
            "missed_in_read_file": len([k for k in missed_window if k[0] in read_files]),
            "missed_in_other_window_file": len([k for k in missed_window if k[0] not in read_files]),
            "_cand": cand,
            "_missed_window": missed_window,
            "_terms": list(terms),
            "_P": P,
        })

    print("tasks with missed gold:", len(rows))
    tot_all = sum(r["n_missed_all"] for r in rows)
    tot_win = sum(r["n_missed_window"] for r in rows)
    in_read_file = sum(r["missed_in_read_file"] for r in rows)
    in_other = sum(r["missed_in_other_window_file"] for r in rows)
    print("  missed (all)              :", tot_all)
    print("  missed within F15 window  :", tot_win, "= %.1f%%" % (100*tot_win/tot_all))
    print("     在「已读过函数的文件」内:", in_read_file)
    print("     在「窗口内但无读过的文件」:", in_other)
    print()
    ps = sorted(pool_sizes)
    print("第二批可选池规模：median", ps[len(ps)//2], " min", ps[0], " max", ps[-1])
    pl = [r["n_pool"] for r in rows]
    print("  池中位数 > K(=4) 的题:", sum(1 for x in pl if x > K), "/", len(rows))
    print("  池 <= K 的题:", sum(1 for x in pl if x <= K), "/", len(rows), "（这些题第二批几乎只能全读）")
    print()

    # 选择难度：遗漏 gold 在池中的名次（三种可见范围）
    def order_by(P, cand, toks):
        cnts, lens = [], []
        for f in cand:
            cnts.append(Counter(toks(f))); lens.append(max(1, len(toks(f))))
        bm = pool.BM25(cnts, lens)
        sc = bm.score_query(list(order_by.q))
        return sorted(range(len(cand)), key=lambda i: (-sc[i], i))

    def measure(mode):
        hits = 0
        tot = 0
        rand_hits = 0
        for r in rows:
            P, cand = r["_P"], r["_cand"]
            missed = r["_missed_window"]
            if not missed:
                continue
            tot += len(missed)
            order_by.q = r["_terms"]
            if mode == "issue":
                toks = lambda f: pool.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
            elif mode == "name":
                toks = lambda f: pool.tokenize_text(f["qname"] or "")
            elif mode == "sig":
                toks = lambda f: pool.tokenize_text(f["qname"] or "") + sig_of(P, f)
            elif mode == "name_sig":
                toks = lambda f: pool.tokenize_text(f["qname"] or "") * 2 + sig_of(P, f)
            idx = order_by(P, cand, toks)
            top = [cand[i] for i in idx[:K]]
            hits += len([k for k in top if (k["path"], k["qname"]) in missed])
            # 随机对照
            sample = rng.sample(cand, min(K, len(cand)))
            rand_hits += len([k for k in sample if (k["path"], k["qname"]) in missed])
        return hits, tot, rand_hits

    print("同一候选池（窗口内未读）、同一读预算 K=%d：" % K)
    print("  %-10s %8s %8s" % ("可见范围", "恢复", "占比"))
    res = {}
    for mode in ("name", "sig", "name_sig", "issue"):
        h, t, rh = measure(mode)
        res[mode] = (h, t)
        print("  %-10s %3d/%3d %7.1f%%" % (mode, h, t, 100*h/max(1,t)), " (随机 %d)" % rh)
    print()
    print("  oracle 上界：每池顶多恢复 min(K, n_missed_window) =",
          sum(min(K, r["n_missed_window"]) for r in rows), "/", tot_win)

    for r in rows:
        r.pop("_P", None); r.pop("_cand", None)
        r.pop("_missed_window", None); r.pop("_terms", None)
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1700-b2feas"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"k": K, "cand_f_files": CAND_F_FILES, "tasks": len(rows),
         "n_missed_all": tot_all, "n_missed_window": tot_win,
         "missed_in_read_file": in_read_file,
         "missed_in_other_window_file": in_other,
         "pool_size_median": ps[len(ps)//2],
         "layers": {k: {"hit": v[0], "den": v[1]} for k, v in res.items()},
         "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)


main()
