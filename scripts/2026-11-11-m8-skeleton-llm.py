"""骨架方案的真实模型对照（Qwen3-8B）。

设计：
  同一批题、同一首轮读集合、同一短名单、同一输出契约，
  唯一变量是**已读函数体的渲染方案**。让模型从短名单里挑 4 个。

  若某方案真的伤定位能力，表现应是「选中 gold 的交集变小」，
  不是「输出更丑」。

方案（从零调用矩阵里选 6 个，覆盖四个象限）：
  S0_full        全文（基线）
  S1_norm        归一化（省 32%）
  S3_ctrl        控制流骨架（省 84%）
  S4_calls       被调用者集合（省 86%）
  S7_ctrl_calls  控制流 + 调用（省 70%）
  S6_rare        稀有标识符（省 59%）

判据（**运行前写死**）：
  - 只有在「S0 的命中数 ≥ 3」时才判该方案，否则样本不足，报不可判
  - 方案 X 判定为「可用」当且仅当：命中数不低于 S0 − 1，且 token 省 ≥ 50%
  - 若所有方案都低于 S0 − 1，结论是「骨架化伤定位能力」，不得报「S0 更优」了事

成本控制：
  - 默认 40 题 × 6 方案 = 240 次调用
  - --limit 控制题数，--schemes 控制方案子集
  - 每次调用间隔 4 秒，失败重试 3 次

用法：
  python scripts/2026-11-11-m8-skeleton-llm.py --limit 40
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
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import llm

ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
BT3 = chr(96) * 3
K = 4

KW_CTRL = ("if ", "elif ", "else:", "for ", "while ", "try:", "except ",
           "with ", "finally:", "return ", "yield ", "raise ", "assert ",
           "await ", "async with ", "async for ")
CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def s0_full(t, idf=None):
    return t or ""


def s1_norm(t, idf=None):
    out, in_doc, q = [], False, None
    for ln in (t or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if not in_doc:
            started = False
            for qq in (chr(34) * 3, chr(39) * 3):
                if s.startswith(qq):
                    in_doc, q, started = True, qq, True
                    if qq in s[len(qq):]:
                        in_doc = False
                    break
            if started:
                continue
        else:
            if q and q in s:
                in_doc = False
            continue
        if s.startswith("#"):
            continue
        out.append(ln.rstrip())
    return "\n".join(out)


def s3_ctrl(t, idf=None):
    out = []
    for ln in (t or "").splitlines():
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


def s4_calls(t, idf=None):
    names, seen = [], set()
    for ln in (t or "").splitlines():
        s = ln.strip()
        if s.startswith(("def ", "async def ", "class ")):
            nm = s.split("(")[0].strip()
            if nm not in seen:
                seen.add(nm); names.append(nm)
            continue
        for m in CALL.finditer(ln):
            n = m.group(1)
            if n not in seen and n not in ("if", "for", "while", "return"):
                seen.add(n); names.append(n)
    return "\n".join(names)


def s7_ctrl_calls(t, idf=None):
    return s3_ctrl(t) + "\n" + s4_calls(t)


def s6_rare(t, idf=None):
    ids = ID.findall(t or "")
    if not ids:
        return ""
    top = sorted(set(ids), key=lambda z: -(idf or {}).get(z, 0.0))[:40]
    return " ".join(top)


SCHEMES = {"S0_full": s0_full, "S1_norm": s1_norm, "S3_ctrl": s3_ctrl,
           "S4_calls": s4_calls, "S7_ctrl_calls": s7_ctrl_calls,
           "S6_rare": s6_rare}

HEAD = """你是仓库级缺陷定位的检查规划器。

已完成**第一批源码检查**：下面给出读取到的函数（按某种视图呈现），以及已从 issue 拆出的约束。
现在请从**候选短名单**中，为**第二批检查**挑出最值得读的 4 个函数。

重要限制：
1. 短名单只能看到路径与函数名，你无法看到它们的函数体。
2. 判断必须基于**已读函数的真实代码**与 issue/约束的对应关系。
3. 不要只是重复已有排序；请说明为什么这 4 个是「尚未被解释的行为」最可能的所在。

**输出**：只输出 JSON，形如
{"picks":[{"path":"...","qname":"...","reason":"..."}]}

- picks 必须恰好 4 条，按推荐优先级排序。
- **只能从「候选短名单」里选**，不得选「已读函数」里的函数。
"""


def fmt_cons(cons):
    out = []
    for c in cons:
        out.append("[%s] 适用: %s" % (c.get("cid"), c.get("trigger") or ""))
        out.append("     修复前: %s" % (c.get("actual") or ""))
        out.append("     应有  : %s" % (c.get("expected") or ""))
    return "\n".join(out)


def fmt_bodies(bodies, scheme, idf):
    fn = SCHEMES[scheme]
    out = []
    for b in bodies:
        s = fn(b["text"], idf)
        out.append("### %s :: %s" % (b["path"], b["qname"]))
        out.append(BT3 + "python")
        out.append(s if s.strip() else "(空)")
        out.append(BT3)
    return "\n".join(out)


def fmt_shortlist(sl):
    byf = {}
    for x in sl:
        byf.setdefault(x["path"], []).append(x["qname"])
    return "\n".join("%s (%d): %s" % (p, len(v), ", ".join(v))
                     for p, v in sorted(byf.items()))


def build_prompt(rec, bodies, scheme, idf, issue_text, cons):
    return "\n".join([
        HEAD,
        "## issue", issue_text,
        "", "## 约束", fmt_cons(cons) or "(无)",
        "", "## 第一批已读函数（视图：%s）" % scheme,
        fmt_bodies(bodies, scheme, idf),
        "", "## 候选短名单（仅路径与名称）",
        fmt_shortlist(rec.get("shortlist") or []),
    ])


def parse_picks(obj, sl_set):
    out = []
    if not isinstance(obj, dict):
        return out
    for it in (obj.get("picks") or [])[:K]:
        if not isinstance(it, dict):
            continue
        k = (str(it.get("path") or "").strip(), str(it.get("qname") or "").strip())
        if k in sl_set:
            out.append(k)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--schemes", default="S0_full,S1_norm,S3_ctrl,S4_calls,S7_ctrl_calls,S6_rare")
    ap.add_argument("--sleep", type=float, default=4.0)
    ap.add_argument("--tag", default="skel")
    a = ap.parse_args()

    schemes = [s.strip() for s in a.schemes.split(",") if s.strip()]
    for s in schemes:
        if s not in SCHEMES:
            print("未知方案 %r" % s)
            return 2

    cache = json.loads((ROOT / "runs/early-probes/009-mechanism-library/bodies-cache.json")
                       .read_text(encoding="utf-8"))
    gold = E.load_gold(P0.lite_ids())

    # 只取「短名单内有未读 gold」的题，否则该题上所有方案都命中 0，无信息
    picked = []
    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        sl = {(x["path"], x["qname"]) for x in rec.get("shortlist") or []}
        pool = (tgt - read) & sl
        if pool:
            picked.append((rec, tgt, pool))
    print("可判题 %d（短名单内含未读 gold）" % len(picked))
    picked = picked[:a.limit]
    print("本轮跑 %d 题 × %d 方案 = %d 次调用" % (len(picked), len(schemes),
                                                  len(picked) * len(schemes)))

    # IDF
    df = Counter(); docs = 0
    for rec in cache:
        for b in rec["bodies"]:
            docs += 1
            for t in set(ID.findall(b["text"] or "")):
                df[t] += 1
    idf = {t: (docs / (c + 1)) for t, c in df.items()}

    ts = time.strftime("%Y%m%dT%H%M%S")
    out = ROOT / "runs/early-probes/009-mechanism-library" / ("%s-%s" % (ts, a.tag))
    out.mkdir(parents=True, exist_ok=True)
    store = out / "tasks.jsonl"
    print("-> %s" % out)

    with store.open("a", encoding="utf-8") as f:
        for i, (rec, tgt, pool) in enumerate(picked, 1):
            iid = rec["iid"]
            try:
                terms, issue_text = P0.issue_terms(iid)
            except Exception as e:
                print("[跳过] %s: %s" % (iid, e))
                continue
            fr = [json.loads(l) for l in
                  (ROOT / "runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300/tasks.jsonl")
                  .read_text(encoding="utf-8").splitlines() if l.strip()]
            cons = next((r.get("constraints") or [] for r in fr if r["iid"] == iid), [])
            sl_set = {(x["path"], x["qname"]) for x in rec.get("shortlist") or []}

            for scheme in schemes:
                prompt = build_prompt(rec, rec["bodies"], scheme, idf,
                                      issue_text, cons)
                obj, usage, err = None, {}, None
                t0 = time.time()
                for attempt in range(1, 4):
                    try:
                        txt, u = llm.call_text(prompt, max_tokens=1600)
                        obj, kinds = llm._extract_json_ex(txt)
                        usage = u or {}
                        if isinstance(obj, dict):
                            break
                        err = "not_dict"
                    except Exception as e:
                        err = "%s: %s" % (type(e).__name__, e)
                        time.sleep(15 * attempt)
                picks = parse_picks(obj, sl_set)
                hit = [k for k in picks if k in pool]
                row = {
                    "iid": iid, "scheme": scheme,
                    "status": "ok" if isinstance(obj, dict) else "fail",
                    "error": err,
                    "n_pool_gold": len(pool),
                    "n_hit": len(hit),
                    "hit": [list(k) for k in hit],
                    "chosen": [list(k) for k in picks],
                    "n_picks": len(picks),
                    "prompt_chars": len(prompt),
                    "max_tokens": 1600,
                    "wall_s": round(time.time() - t0, 2),
                    "tokens": {"prompt": usage.get("prompt_tokens", 0),
                               "output": usage.get("completion_tokens", 0)},
                }
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                print("[%d/%d] %-30s %-14s hit=%d/%d picks=%d %s"
                      % (i, len(picked), iid, scheme, len(hit), len(pool),
                         len(picks), row["status"]), flush=True)
                time.sleep(a.sleep)

    # 汇总
    rows = [json.loads(l) for l in store.read_text(encoding="utf-8").splitlines() if l.strip()]
    print()
    print("== 方案对照 ==")
    print("%-14s %6s %8s %8s %10s %10s" % ("方案", "n", "命中", "分母", "命中率", "平均prompt"))
    s0_hit = None
    summary = {}
    for scheme in schemes:
        rs = [r for r in rows if r["scheme"] == scheme and r["status"] == "ok"]
        if not rs:
            continue
        h = sum(r["n_hit"] for r in rs)
        d = sum(r["n_pool_gold"] for r in rs)
        pt = sum(r["tokens"]["prompt"] for r in rs) / len(rs)
        print("%-14s %6d %8d %8d %9.1f%% %10.0f" % (
            scheme, len(rs), h, d, 100.0 * h / max(1, d), pt))
        summary[scheme] = {"n": len(rs), "hit": h, "den": d,
                           "rate": round(h / max(1, d), 4),
                           "avg_prompt_tok": round(pt, 1)}
        if scheme == "S0_full":
            s0_hit = h
    print()
    if s0_hit is not None:
        if s0_hit < 3:
            print("**判据未触发**：S0 命中 %d < 3，样本不足，本轮所有方案判「不可判」" % s0_hit)
        else:
            for scheme in schemes:
                if scheme == "S0_full" or scheme not in summary:
                    continue
                h = summary[scheme]["hit"]
                saved = 1.0 - summary[scheme]["avg_prompt_tok"] / max(
                    1e-9, summary["S0_full"]["avg_prompt_tok"])
                ok = (h >= s0_hit - 1) and (saved >= 0.50)
                print("  %-14s 命中 %d vs S0 %d（差 %+d）；省 %.1f%% token -> %s"
                      % (scheme, h, s0_hit, h - s0_hit, 100 * saved,
                         "可用" if ok else "不可用"))
            print()
            print("判据：命中不低于 S0−1 且省 >=50% token 才判「可用」。")

    (out / "summary.json").write_text(
        json.dumps({"schemes": summary, "s0_hit": s0_hit,
                    "n_tasks": len(picked)}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
