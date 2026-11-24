
"""零调用探针：**只有源码体内出现、issue 里没有的标识符** 能否把 gold 拉进下一批候选。

动机（用户 turn 17 提出的新流程）：
  若「第二批候选」用的词项仍全部来自 issue 文本，BC 臂与 BM25 同源，重复 S1d 的失败。
  真正在「读源码之前不存在」的信息只有一类：**函数体里出现、issue 里从未出现的标识符**。
  本探针直接测这一类信息的上界——零模型调用。

产物：runs/early-probes/009-mechanism-library/<ts>-bodyclue-reach/summary.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

import pool  # noqa: E402
import evaluate as E  # noqa: E402

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def body_tokens(P, path, s, e):
    rows = P.line_cache.get(path)
    if not rows:
        return []
    return pool.slice_tokens(rows, s, e)


def func_vectors(P):
    """全仓函数 -> (key, Counter)。按 snapshot 缓存。"""
    sid = P.snapshot_id
    if sid in func_vectors._cache:
        return func_vectors._cache[sid]
    out = []
    for f in P.functions:
        tk = pool.tokenize_text(f["qname"] or "") * 2 + body_tokens(P, f["path"], f["start"], f["end"])
        if not tk:
            continue
        out.append(((f["path"], f["qname"]), Counter(tk), max(1, len(tk))))
    func_vectors._cache[sid] = out
    return out


func_vectors._cache = {}


def run(iids, topn, tag):
    tasks = {}
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    if tp.exists():
        for line in tp.open(encoding="utf-8"):
            if line.strip():
                d = json.loads(line)
                tasks[d["iid"]] = d
    gold = E.load_gold(pool.lite_ids())

    rows = []
    for i, iid in enumerate(sorted(iids), 1):
        t0 = time.time()
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception as exc:
            rows.append({"iid": iid, "error": str(exc)[:120]})
            continue
        iss = set(terms)
        rec = tasks.get(iid) or {}
        read = list(rec.get("read_order") or [])
        fv = func_vectors(P)
        read_keys = {(f["path"], f["qname"]) for f in P.functions if f["qname"] in read}

        # 由已读函数体取「issue 里没有」的标识符词项
        clue = Counter()
        n_body_tok = 0
        for f in P.functions:
            if f["qname"] not in read:
                continue
            tk = body_tokens(P, f["path"], f["start"], f["end"])
            n_body_tok += len(tk)
            for t in tk:
                if t in iss or t in pool_lex_common():
                    continue
                if not IDENT.match(t) or len(t) < 4:
                    continue
                clue[t] += 1
        if not clue:
            rows.append({"iid": iid, "n_clue": 0, "skip": "no_clue"})
            continue

        cnts = [c for (_, c, _) in fv]
        lens = [n for (_, _, n) in fv]
        bm = pool.BM25(cnts, lens)
        toks = [t for t, _ in clue.most_common(40)]
        sc = bm.score_query(toks)
        order = sorted(range(len(fv)), key=lambda j: (-sc[j], j))

        newc = []
        for j in order:
            k = fv[j][0]
            if k in read_keys:
                continue
            newc.append(k)
            if len(newc) >= topn:
                break

        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        missed = tgt - read_keys
        hit = [k for k in newc if k in missed]
        rows.append({
            "iid": iid,
            "n_read": len(read),
            "n_body_tok": n_body_tok,
            "n_clue": len(clue),
            "n_clue_kept": len(toks),
            "n_targets": len(tgt),
            "n_missed_after_batch1": len(missed),
            "n_new_cand": len(newc),
            "n_missed_recovered": len(hit),
            "recovered": hit[:5],
            "wall_s": round(time.time() - t0, 2),
        })
        print("[%d/%d] %s clue=%d missed=%d recovered=%d (%.1fs)"
              % (i, len(iids), iid, len(clue), len(missed), len(hit), time.time() - t0),
              flush=True)
        P.close()

    out = ROOT / "runs/early-probes/009-mechanism-library" / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(
        json.dumps({"tag": tag, "topn": topn, "rows": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return rows


def pool_lex_common():
    import m8_state as S
    return S.LEX_COMMON


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--topn", type=int, default=8)
    ap.add_argument("--tag", default="20261110T1500-bodyclue")
    ap.add_argument("--iids-from", default="",
                    help="从某个 tasks.jsonl 取 iid（保持该批次的题集，不与 Lite 前缀混用）")
    a = ap.parse_args()
    if a.iids_from:
        ids = []
        with open(a.iids_from, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    ids.append(json.loads(line)["iid"])
        ids = sorted(ids)[: a.limit]
    else:
        ids = sorted(pool.lite_ids())[: a.limit]
    rows = run(ids, a.topn, a.tag)
    ok = [r for r in rows if "error" not in r and r.get("n_missed_after_batch1")]
    print("---")
    print("tasks:", len(rows), "usable:", len(ok))
    print("gold missed after batch1:", sum(r["n_missed_after_batch1"] for r in ok))
    print("recovered by body-clue:", sum(r["n_missed_recovered"] for r in ok))
