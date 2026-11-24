"""骨架方案矩阵：枚举可能的「函数体压缩表示」，用零调用指标先筛。

为什么先零调用：
  骨架化的风险不在「省了多少 token」，而在「丢掉的标识符是否正好是
  定位下一步要用的那批」。这个量的上界可以纯程序算出，不必花模型调用。

定义 8 个方案（S0 为现状基线）：

  S0  full          全文（现状）
  S1  norm          去注释 / 去空行 / 去 docstring
  S2  sig           仅 def/class/装饰器签名
  S3  ctrl          签名 + 控制流骨架（if/for/try/return 保留关键字与形状）
  S4  calls         签名 + 被调用者集合（保留所有 "name(" 的名字）
  S5  sig_assign    签名 + 顶层赋值/属性写入目标（self.x = ...）
  S6  rare          稀有标识符保留（按语料 IDF 取 top-K 个标识符，不保留结构）
  S7  ctrl_calls    控制流骨架 + 被调用者集合（S3 与 S4 的并集）
  S8  hybrid        归一化全文 + 截断到预算（L3 后按行截断，保留头尾）

对每个方案算三类量：
  A. 压缩率       token / L0 token
  B. 信息保留     issue 之外标识符的保留率（区分「全部标识符」与「稀有标识符」）
  C. 任务相关性   **该方案的 token 集合里，还剩下多少「指向未读 gold」的线索**
                 线索定义：未读 gold 的裸函数名出现在方案文本里

C 是决定性指标：它直接回答「骨架化之后，还能不能判断下一步该读谁」。

用法：python scripts/2026-11-11-m8-skeleton-matrix.py [--limit N]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
KW_CTRL = ("if ", "elif ", "else:", "for ", "while ", "try:", "except ",
           "with ", "finally:", "return ", "yield ", "raise ", "assert ",
           "await ", "async with ", "async for ")
CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def s0_full(txt):
    return txt or ""


def s1_norm(txt):
    """去注释、空行、docstring。保留全部代码。"""
    out, in_doc, q = [], False, None
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if not in_doc:
            for qq in (chr(34) * 3, chr(39) * 3):
                if s.startswith(qq):
                    in_doc, q = True, qq
                    rest = s[len(qq):]
                    if qq in rest:
                        in_doc = False
                    break
            if in_doc:
                continue
        else:
            if q and q in s:
                in_doc = False
            continue
        if s.startswith("#"):
            continue
        out.append(ln.rstrip())
    return "\n".join(out)


def s2_sig(txt):
    out = []
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if s.startswith(("def ", "async def ", "class ", "@")):
            out.append(ln.rstrip())
    return "\n".join(out)


def s3_ctrl(txt):
    """签名 + 控制流形状（保留缩进，去掉表达式细节）。"""
    out = []
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith(("def ", "async def ", "class ", "@")):
            out.append(ln.rstrip())
            continue
        if s.startswith(KW_CTRL):
            ind = ln[:len(ln) - len(ln.lstrip())]
            head = s.split(":", 1)[0] if ":" in s else s.split("(", 1)[0]
            out.append(ind + head.strip() + ":")
    return "\n".join(out)


def s4_calls(txt):
    """签名 + 被调用者集合。"""
    names = []
    seen = set()
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if s.startswith(("def ", "async def ", "class ")):
            names.append(s.split("(")[0].strip())
            continue
        for m in CALL.finditer(ln):
            n = m.group(1)
            if n not in seen and n not in ("if", "for", "while", "return", "print"):
                seen.add(n)
                names.append(n)
    return "\n".join(names)


def s5_sig_assign(txt):
    """签名 + 顶层赋值与属性写入目标。"""
    out = []
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith(("def ", "async def ", "class ", "@")):
            out.append(ln.rstrip())
            continue
        if "=" in s and not s.startswith(("if ", "elif ", "while ")):
            lhs = s.split("=", 1)[0].strip()
            if lhs and not lhs.startswith("#"):
                ind = ln[:len(ln) - len(ln.lstrip())]
                out.append(ind + lhs)
    return "\n".join(out)


def s6_rare(txt, idf, topk=40):
    """只保留 IDF 最高的 top-K 标识符（丢掉全部结构）。"""
    ids = [x for x in ID.findall(txt or "")]
    if not ids:
        return ""
    uniq = sorted(set(ids), key=lambda z: -idf.get(z, 0.0))[:topk]
    return " ".join(uniq)


def s7_ctrl_calls(txt):
    a = s3_ctrl(txt)
    b = s4_calls(txt)
    return a + "\n" + b


def s8_hybrid(txt, budget_tok=180):
    """归一化后按行截断，保留头尾各一半（廉价近似「预算控制」）。"""
    t = s1_norm(txt)
    lines = t.splitlines()
    est = max(1, len(P0.tokenize_text(t)))
    if est <= budget_tok:
        return t
    keep = max(2, int(len(lines) * budget_tok / est))
    h = keep // 2
    return "\n".join(lines[:h] + ["    ..."] + lines[-(keep - h):])


SCHEMES = [
    ("S0_full", s0_full),
    ("S1_norm", s1_norm),
    ("S2_sig", s2_sig),
    ("S3_ctrl", s3_ctrl),
    ("S4_calls", s4_calls),
    ("S5_sig_assign", s5_sig_assign),
    ("S7_ctrl_calls", s7_ctrl_calls),
    ("S8_hybrid", s8_hybrid),
]


def bare(qn):
    return qn.split(".")[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--cache", default="runs/early-probes/009-mechanism-library/bodies-cache.json")
    a = ap.parse_args()

    cache = json.loads((ROOT / a.cache).read_text(encoding="utf-8"))
    if a.limit:
        cache = cache[:a.limit]
    gold = E.load_gold(P0.lite_ids())
    print("题数 %d" % len(cache))

    # 语料 IDF：用本批全部函数体估算
    df = Counter()
    docs = 0
    for rec in cache:
        for b in rec["bodies"]:
            docs += 1
            for t in set(ID.findall(b["text"] or "")):
                df[t] += 1
    idf = {t: math.log((docs + 1) / (c + 1)) + 1.0 for t, c in df.items()}
    print("语料文档数 %d，唯一标识符 %d" % (docs, len(df)))
    print()

    agg = {name: {"tok": 0, "id_all": 0, "id_rare": 0, "cue": 0, "cue_den": 0}
           for name, _ in SCHEMES}
    agg["S6_rare"] = {"tok": 0, "id_all": 0, "id_rare": 0, "cue": 0, "cue_den": 0}

    base_tok = 0
    base_ids = 0
    base_rare = 0
    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unseen = tgt - read
        unseen_bare = {bare(q) for (_, q) in unseen}

        for b in rec["bodies"]:
            txt = b["text"] or ""
            ids = set(ID.findall(txt))
            rare_thr = 3.0
            rare = {x for x in ids if idf.get(x, 0) >= rare_thr}
            base_tok += len(P0.tokenize_text(txt))
            base_ids += len(ids)
            base_rare += len(rare)
            for name, fn in SCHEMES:
                s = fn(txt)
                toks = len(P0.tokenize_text(s))
                sid = set(ID.findall(s))
                agg[name]["tok"] += toks
                agg[name]["id_all"] += len(ids & sid)
                agg[name]["id_rare"] += len(rare & sid)
                agg[name]["cue"] += len(unseen_bare & sid)
                agg[name]["cue_den"] += len(unseen_bare)
            s = s6_rare(txt, idf)
            agg["S6_rare"]["tok"] += len(P0.tokenize_text(s))
            sid = set(ID.findall(s))
            agg["S6_rare"]["id_all"] += len(ids & sid)
            agg["S6_rare"]["id_rare"] += len(rare & sid)
            agg["S6_rare"]["cue"] += len(unseen_bare & sid)
            agg["S6_rare"]["cue_den"] += len(unseen_bare)

    print("%-16s %8s %8s %10s %10s %12s" % (
        "方案", "token", "压缩率", "标识符保留", "稀有保留", "可用线索"))
    print("-" * 78)
    rows = []
    for name, _ in SCHEMES + [("S6_rare", None)]:
        d = agg[name]
        tok = max(1, d["tok"])
        comp = 100.0 * tok / max(1, base_tok)
        ka = 100.0 * d["id_all"] / max(1, base_ids)
        kr = 100.0 * d["id_rare"] / max(1, base_rare)
        cue = 100.0 * d["cue"] / max(1, d["cue_den"])
        print("%-16s %8d %7.1f%% %9.1f%% %9.1f%% %11.1f%%" % (
            name, tok, comp, ka, kr, cue))
        rows.append({"scheme": name, "tokens": tok, "compress_pct": round(comp, 2),
                     "id_keep_pct": round(ka, 2), "rare_keep_pct": round(kr, 2),
                     "cue_pct": round(cue, 2)})
    print()
    print("读法：")
    print("  压缩率 = 该方案 token / 全文 token，越小越省")
    print("  标识符保留 = 全文标识符在该方案里还剩多少（含常见词）")
    print("  稀有保留   = IDF>=3.0 的标识符还剩多少（这才是有效信息）")
    print("  可用线索   = 该方案文本里出现的「未读 gold 函数名」占全部未读 gold 名的比例")
    print("              **这一项直接决定骨架化后还能不能判断下一步读谁**")

    out = ROOT / "runs/early-probes/009-mechanism-library/skeleton-matrix.json"
    out.write_text(json.dumps({"n_tasks": len(cache), "base_tokens": base_tok,
                               "base_ids": base_ids, "base_rare": base_rare,
                               "schemes": rows}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print()
    print("->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
