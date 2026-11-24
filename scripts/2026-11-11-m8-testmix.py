"""测试实体三组零调用消融：A 混合 / B 仅过滤 / C 过滤＋测试线索。

用户指定的三组：
  A 原始检索      测试与生产混合排序（复现 F_10x15）
  B 仅过滤测试    只保留生产函数，补齐到与 A 同一候选预算
  C 过滤＋测试辅助 在生产候选上，用测试代码的**调用名**加分后再选

为什么必须补齐预算（用户原话）：过滤应发生在前 K 个候选确定之前，
否则过滤掉测试函数却没补上后面的生产函数，候选数量反而减少 ——
那样「过滤后指标下降」就分不清是过滤有害还是预算被砍。

C 组的线索来源与我们试过的三种（都不行，已记入协议 §4.18）：
  1. 测试文件的 import 模块名 -> 路径前缀：前缀会把几乎所有生产候选命中
     （Django 的 .forms/.models 相对导入被解析成 /forms、/models，
     与任何路径都匹配），区分度为 0，已废弃；
  2. 测试文件的全部词元集合：覆盖 14.5% 的生产候选，但其中含大量注释与
     字符串里的常用词，且需要全仓扫描，信息优势无法与 B 组对齐；
  3. **调用名（本脚本采用）**：正则抽 test 文件里 `name(` 形式的被调用名，
     再与生产候选的裸函数名匹配。这是「测试说明该函数被调用」的直接证据，
     也是任何静态分析都能免费得到的，两组信息量可对齐。

纪律：测试代码只取快照内已存在文件，不读 patch / test_patch / FAIL_TO_PASS。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

FIRSTREAD = ROOT / "runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300"
SNAP_CACHE = ROOT / "runs/early-probes/002/20261108T0117-mtcensus/features_source.jsonl"
CAND_F_FILES = 15
PER_FILE = 10
TOPK = 4
NL = chr(10)
CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def is_test_entity(path, qname):
    p = (path or "")
    q = (qname or "")
    low = p.lower()
    base = low.split("/")[-1]
    if low.startswith("tests/") or "/tests/" in low or "conftest" in low:
        return True
    if base.startswith("test_") or base.endswith("_test.py") or base == "test.py":
        return True
    parts = q.split(".")
    if parts and parts[-1].startswith("test_"):
        heads = parts[:-1]
        return any(h.startswith("Test") or h.endswith("Tests") or h.endswith("TestCase")
                   for h in heads)
    return False


def load_firstread():
    out = {}
    for line in (FIRSTREAD / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["iid"]] = r
    return out


def snapshot_of(iid):
    for line in SNAP_CACHE.read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        if d.get("iid") == iid:
            return d["snapshot_id"]
    return None


def raw_contents(sid, paths):
    """按路径取快照内的原始文本。只读 base commit 的文件内容。"""
    if not sid or not paths:
        return {}
    con = sqlite3.connect(P0.DB, uri=True)
    out = {}
    try:
        cur = con.cursor()
        for p in paths:
            rows = cur.execute(
                "SELECT f.payload_json FROM snapshot_file_memberships m "
                "JOIN file_versions f ON f.file_version_id = m.file_version_id "
                "WHERE m.snapshot_id = ? AND m.path = ?", (sid, p)).fetchall()
            for (pj,) in rows:
                try:
                    out[p] = json.loads(pj).get("content") or ""
                except Exception:
                    out[p] = ""
    finally:
        con.close()
    return out


def build_cand(P, read, terms):
    window = list(P.s0_paths[:CAND_F_FILES])
    cand = []
    for path in window:
        units = P.units_by_path.get(path) or []
        rows = P.line_cache.get(path)
        if not rows:
            continue
        for u in units:
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                continue
            qn = u.get("qualified_name") or u.get("symbol") or ""
            if (path, qn) in read:
                continue
            toks = P0.tokenize_text(qn) * 2 + P0.slice_tokens(rows, s, e)
            if not toks:
                continue
            cand.append({"path": path, "qname": qn, "toks": Counter(toks),
                         "n": max(1, len(toks)),
                         "is_test": is_test_entity(path, qn)})
    if not cand:
        return []
    bm = P0.BM25([c["toks"] for c in cand], [c["n"] for c in cand])
    sc = bm.score_query(list(terms))
    for i, c in enumerate(cand):
        c["score"] = float(sc[i])
    return sorted(cand, key=lambda c: (-c["score"], c["path"], c["qname"]))


def pick_by_file(order, keep, budget, boost=None):
    seq = order
    if boost is not None:
        seq = sorted(order, key=lambda c: (-boost(c), -c["score"], c["path"], c["qname"]))
    out = {}
    total = 0
    for c in seq:
        if not keep(c):
            continue
        lst = out.setdefault(c["path"], [])
        if len(lst) >= PER_FILE:
            continue
        lst.append(c)
        total += 1
        if total >= budget:
            break
    return out


def keys_of(pick):
    return {(c["path"], c["qname"]) for lst in pick.values() for c in lst}


def render(pick):
    lines = []
    for p in sorted(pick):
        names = [c["qname"] for c in pick[p]]
        lines.append("%s (%d): %s" % (p, len(names), ", ".join(names)))
    return NL.join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--tag", default="full")
    a = ap.parse_args()

    fr = load_firstread()
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(i for i in fr if fr[i].get("n_read"))
    if a.limit:
        iids = iids[:a.limit]
    print("题数 %d（有首轮读集合者）" % len(iids))

    rows = []
    for n, iid in enumerate(iids, 1):
        read = {tuple(k) for k in (fr[iid].get("read_keys") or [])}
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        unseen = tgt - read
        if not unseen:
            continue
        try:
            terms, _ = P0.issue_terms(iid)
            P = P0.Pool(iid).build(terms)
        except Exception as e:
            print("[跳过] %s: %s" % (iid, e))
            continue
        try:
            order = build_cand(P, read, terms)
            if not order:
                continue
            A = pick_by_file(order, lambda c: True, budget=10 ** 9)
            budget = len(keys_of(A))
            Bp = pick_by_file(order, lambda c: not c["is_test"], budget)

            window = list(P.s0_paths[:CAND_F_FILES])
            tpaths = [p for p in window if is_test_entity(p, "")]
            raw = raw_contents(snapshot_of(iid), tpaths)
            calls = set()
            for txt in raw.values():
                calls.update(CALL.findall(txt or ""))

            def boost(c):
                return 1.0 if (c["qname"] or "").split(".")[-1] in calls else 0.0

            Cp = pick_by_file(order, lambda c: not c["is_test"], budget, boost)

            def top4(keys):
                sel = [c for c in order if (c["path"], c["qname"]) in keys][:TOPK]
                return {(c["path"], c["qname"]) for c in sel}

            Ak, Bk, Ck = keys_of(A), keys_of(Bp), keys_of(Cp)
            rows.append({
                "iid": iid, "n_unseen": len(unseen),
                "n_cand": len(order),
                "n_test": sum(1 for c in order if c["is_test"]),
                "n_calls": len(calls), "n_tfiles": len(tpaths),
                "budget": budget,
                "A_n": len(Ak), "A_reach": len(unseen & Ak), "A_top4": len(unseen & top4(Ak)),
                "B_n": len(Bk), "B_reach": len(unseen & Bk), "B_top4": len(unseen & top4(Bk)),
                "C_n": len(Ck), "C_reach": len(unseen & Ck), "C_top4": len(unseen & top4(Ck)),
                "A_tok": len(render(A)), "B_tok": len(render(Bp)), "C_tok": len(render(Cp)),
            })
        finally:
            P.close()
        if n % 20 == 0:
            print("  %d/%d" % (n, len(iids)), flush=True)

    out = ROOT / "runs/early-probes/009-mechanism-library" / ("20261111-testmix-%s.json" % a.tag)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    NU = sum(r["n_unseen"] for r in rows)
    print()
    print("可判题 %d，未读 gold %d" % (len(rows), NU))
    print("候选池中测试实体 %.1f%%"
          % (100.0 * sum(r["n_test"] for r in rows) / max(1, sum(r["n_cand"] for r in rows))))
    print()
    print("%-4s %9s %8s %9s %9s %9s" % ("组", "候选总数", "可达", "可达率", "前4命中", "前4率"))
    for arm in ["A", "B", "C"]:
        nn = sum(r[arm + "_n"] for r in rows)
        rr = sum(r[arm + "_reach"] for r in rows)
        t4 = sum(r[arm + "_top4"] for r in rows)
        print("%-4s %9d %8d %8.1f%% %9d %8.1f%%"
              % (arm, nn, rr, 100.0 * rr / NU, t4, 100.0 * t4 / NU))
    print()
    print("平均短名单字符: A %d / B %d / C %d"
          % (sum(r["A_tok"] for r in rows) // len(rows),
             sum(r["B_tok"] for r in rows) // len(rows),
             sum(r["C_tok"] for r in rows) // len(rows)))
    print()
    print("-> %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())