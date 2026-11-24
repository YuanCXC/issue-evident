# -*- coding: utf-8 -*-
"""由候选责任审计产物生成「困难候选责任辨别」实验的 pairs spec。

零模型调用。真实标签只写进 spec 的 truth 字段，由离线评测端读取；
执行端（2026-11-12-m8-responsibility-discriminate.py）的 build_prompt 签名里
拿不到 truth，且每次组完 prompt 会断言 path / qname 不出现在 prompt 里。

配对构造（对应 §4.32.4 的 E3 / E4 两类）
----------------------------------------
对每道困难题造一个函数级 (干扰, 真实目标) 对：

  真实目标  该题 gold 函数里**全仓函数序最靠前**的一个（机制在现场真能读到的）
  干扰      W1 第一名文件里 **s0_rank 最高**、且不属于 gold 的函数

两边都裁到同一个词元上限 TOKEN_CAP，避免「谁长谁赢」的伪信号。
**为什么用函数级不用文件级**：文件级两边的长度差可达 5 倍（实测 top1 中位
5270 词元 vs gold 993），模型只要判「哪个更长」就能蒙对，会直接污染 D-1。

两种视图
--------
raw   函数体原文（裁到 TOKEN_CAP）
skel  骨架：签名行 + docstring 首行 + 被调用的函数名，不含实现体

用法
----
    python scripts/2026-11-12-m8-make-responsibility-pairs.py
"""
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
import p1_access as P1
import pool as P0

TOKEN_CAP = 400
"""两侧各裁到多少词元。取 400：gold 文件中位 993 词元，单函数远小于此；
干扰侧的大函数会被裁掉，从而压掉长度信号。"""

WINDOW = 15
"""在文件序前多少个文件里找干扰候选。与 §4.32 的 W1 口径一致。"""


def _is_test_path(path):
    """测试文件判定。直接复用 pool._is_test_path，保证只有一处实现。"""
    return P0._is_test_path(path)


SKEL_MIN = 12
"""骨架视图至少要有多少词元，低于此判不出责任，直接跳过并计数。"""

LEN_BAND = (0.5, 2.0)
"""长度配对的容许比。两侧词元数之比须落在此区间，否则本次配对记 weak。"""

CALL_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
CALL_STOP = {"if", "for", "while", "return", "print", "len", "range", "str",
             "int", "list", "dict", "set", "tuple", "isinstance", "super"}


class ContentStore:
    """按 (snapshot_id, path) 取文件原文。pool 只缓存分词结果，不缓存原文。"""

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


def trim_tokens(text, cap=TOKEN_CAP):
    """按词元上限裁切源码，返回 (裁后文本, 是否被裁)。"""
    if len(P0.tokenize_text(text)) <= cap:
        return text, False
    out, n = [], 0
    for line in text.splitlines():
        k = len(P0.tokenize_text(line))
        if n + k > cap:
            break
        out.append(line)
        n += k
    return "\n".join(out), True


def first_doc_line(body):
    """取函数 docstring 的第一行非空内容。没有就返回空串。"""
    for q in ('"""', chr(39) * 3):
        i = body.find(q)
        if i < 0:
            continue
        j = body.find(q, i + 3)
        if j < 0:
            continue
        for ln in body[i + 3:j].splitlines():
            if ln.strip():
                return ln.strip()[:200]
    return ""


def make_skeleton(body):
    """骨架：签名行 + docstring 首行 + 被调用的函数名，不含实现体。"""
    lines = body.splitlines()
    if not lines:
        return ""
    sk = [lines[0]]
    d = first_doc_line(body)
    if d:
        sk.append('    """' + d + '"""')
    calls = []
    for c in CALL_RE.findall(body):
        if c in CALL_STOP or c in calls:
            continue
        calls.append(c)
    if calls:
        sk.append("    # 调用: " + ", ".join(calls[:12]))
    txt, _ = trim_tokens("\n".join(sk), cap=150)
    return txt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    base = Path(args.run) if args.run else (
        ROOT / "runs/early-probes/009-mechanism-library/20261112T1825-resp-audit")
    audit = json.loads((base / "audit2.json").read_text(encoding="utf-8"))
    want = [r for r in audit["rows"]
            if r["type"] in ("E3_lexical_shared", "E4_lexical_absent")]
    if args.limit:
        want = want[:args.limit]
    print("候选题 %d（E3 %d / E4 %d）" % (
        len(want),
        sum(1 for r in want if r["type"] == "E3_lexical_shared"),
        sum(1 for r in want if r["type"] == "E4_lexical_absent")))

    gold = E.load_gold(P0.lite_ids())
    outdir = Path(args.out) if args.out else (
        ROOT / "runs/early-probes/009-mechanism-library/20261112T1900-resp-pairs")
    outdir.mkdir(parents=True, exist_ok=True)

    store = ContentStore()
    pairs, skipped = [], Counter()
    shown_exc = 0
    for n, r in enumerate(want, 1):
        iid = r["iid"]
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            p0 = w._p0
            sid = p0.snapshot_id
            allf = w.all_functions()
            gset = set(gold[iid]["targets"])

            # 真实目标：gold 函数里**词元最多**的一个。
            # 第一版取「全仓序最靠前」的，结果常常是 6 个词元的 __init__，
            # 与干扰侧（中位 129 词元）长度差 20 倍，模型只要判「哪个长」就能蒙对，
            # 长度混淆会直接污染 D-1。改为取最实质的那个。
            gfs = [f for f in allf if (f["path"], f["qname"]) in gset]
            if not gfs:
                skipped["gold函数不在全仓序"] += 1
                continue
            gold_f = max(gfs, key=lambda f: (f["n_tok"], -f["s0_rank"]))

            # 干扰：W1 第一名文件里、词元数与真实目标**最接近**的非 gold 函数。
            # 先按长度比筛到 [0.5, 2.0] 区间，再取 s0_rank 最高的那个；
            # 区间内没有候选就放宽到最接近的一个，并记 matched=weak。
            # 干扰候选**必须排除测试文件**。
            # 第一版没排除，抽到 FileStorageTests.test_file_get_modified_time 这类
            # 测试函数当干扰。而 gold 函数落在测试文件里的是 0/372，模型只要认出
            # "这是测试" 就能答对——那测的是「会不会认测试」，不是「能不能判责任」。
            # 窗口文件按 s0 序依次尝试，取第一个有非测试候选的。
            cand, t1 = [], None
            for pth in p0.s0_paths[:WINDOW]:
                if _is_test_path(pth):
                    continue
                pool_cand = [f for f in allf
                             if f["path"] == pth and (f["path"], f["qname"]) not in gset]
                if pool_cand:
                    cand, t1 = pool_cand, pth
                    break
            if not cand:
                skipped["前15文件均无可用非测试函数"] += 1
                continue
            gt_n = max(1, gold_f["n_tok"])
            band = [f for f in cand if 0.5 <= f["n_tok"] / gt_n <= 2.0]
            if band:
                dis_f = min(band, key=lambda f: f["s0_rank"])
                matched = "strong"
            else:
                dis_f = min(cand, key=lambda f: (abs(f["n_tok"] - gt_n), f["s0_rank"]))
                matched = "weak"

            def span(f):
                txt = store.get(sid, f["path"])
                if not txt:
                    return ""
                return "\n".join(txt.splitlines()[f["start"] - 1:f["end"]])

            g_raw, d_raw = span(gold_f), span(dis_f)
            if not g_raw.strip() or not d_raw.strip():
                skipped["函数体为空"] += 1
                continue

            gb, gcut = trim_tokens(g_raw)
            db_, dcut = trim_tokens(d_raw)
            gsk, dsk = make_skeleton(gb), make_skeleton(db_)
            # 骨架太短就判不出责任（第一版出现过 2 个词元的骨架），直接跳过并计数
            if len(P0.tokenize_text(gsk)) < SKEL_MIN or len(P0.tokenize_text(dsk)) < SKEL_MIN:
                skipped["骨架过短"] += 1
                continue

            for view, gt, dt, cut in (("raw", gb, db_, gcut or dcut),
                                      ("skel", gsk, dsk, False)):
                pairs.append({
                    "pid": "%s-%s" % (iid, view),
                    "iid": iid,
                    "issue": text,
                    "a": {"path": dis_f["path"], "qname": dis_f["qname"], "code": dt},
                    "b": {"path": gold_f["path"], "qname": gold_f["qname"], "code": gt},
                    "truth": "b",
                    "stratum": r["type"],
                    "view": view,
                    "truncated": bool(cut),
                    "matched": matched,
                    "a_tokens": len(P0.tokenize_text(dt)),
                    "b_tokens": len(P0.tokenize_text(gt)),
                })
        except Exception as e:
            # **不允许静默吞异常**。第一版这里只计数，结果 cs 变量被遮蔽导致
            # 44 题全部 AttributeError，却只显示成 "异常:AttributeError 44"，
            # 看不出根因。现在把前 3 条的完整信息打出来。
            key = "异常:" + type(e).__name__
            skipped[key] += 1
            if shown_exc < 3:
                shown_exc += 1
                import traceback
                print("  !! 异常 %s: %s" % (iid, e))
                traceback.print_exc()
        finally:
            if w is not None:
                w.close()
            del w
            import gc
            gc.collect()
        if n % 10 == 0:
            print("  %2d/%d  Pool._cache=%d" % (n, len(want), len(P0.Pool._cache)),
                  flush=True)

    op = outdir / "pairs.jsonl"
    with op.open("w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2] if xs else None

    stats = {
        "n_pairs": len(pairs),
        "by_view": dict(Counter(p["view"] for p in pairs)),
        "by_stratum": dict(Counter(p["stratum"] for p in pairs)),
        "n_truncated": sum(1 for p in pairs if p["truncated"]),
        "matched": dict(Counter(p["matched"] for p in pairs)),
        "len_ratio_median": med([round(p["a_tokens"] / max(1, p["b_tokens"]), 3)
                                 for p in pairs]),
        "a_tokens_median": med([p["a_tokens"] for p in pairs]),
        "b_tokens_median": med([p["b_tokens"] for p in pairs]),
        "skipped": dict(skipped),
        "distractor_excludes_test_files": True,
        "token_cap": TOKEN_CAP,
        "truth_note": "truth 恒为 b：构造上真实目标固定在 b 位，执行端负责左右交换。"
                      "评测端必须用 truth 判分；执行端 build_prompt 拿不到它。",
    }
    (outdir / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    for k, v in stats.items():
        print("  %-18s %s" % (k, v))
    print()
    print("产物：%s" % op)
    store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())