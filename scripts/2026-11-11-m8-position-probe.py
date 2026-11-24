"""位置专项实验：位置效应有多大，随机化能不能救回后段位置。

为什么需要它
-------------
S2e 真实管线第 1 批（25 题）位置偏置断言失败（rho=-0.2128）。进一步量化发现：

    位置   gold resp率        非gold resp率
    F1     75.0% (9/12)      13.5% (7/52)
    F2     83.3% (5/6)        8.6% (5/58)
    F3     33.3% (1/3)        1.6% (1/61)
    F4      0.0% (0/3)        4.9% (3/61)
    F5      -                 0.0% (0/64)
    F6      0.0% (0/3)        0.0% (0/61)

**非 gold 的 F5/F6 responsible 率也是 0.0%**，而非 gold 里不存在
「哪段更可能是 gold」的问题 —— 所以这不是数据性质，是**模型自身的位置倾向**：
越往后越倾向给 unknown。

实验设计（Lead 2026-11-10 指定）
---------------------------------
同一批已读函数体，**只改变送给模型的顺序**，其余完全相同：
  A 组：原始顺序（gold 原本在 F1）
  B 组：把 gold 移到 F5（后段）
  C 组：完全随机顺序
各跑 10 个「gold 原本在 F1」的题，看同一题在不同顺序下 gold 是否都被判出来。

关键对照：若 A 组 gold 判出率高、B 组显著下降 -> 位置效应主导，
随机化（C 组）也救不回后段。若 C 组接近 A 组 -> 位置效应可被随机化摊平。

用法
----
    python scripts/2026-11-11-m8-position-probe.py --n 10 --dry-mock
    python scripts/2026-11-11-m8-position-probe.py --n 10
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import m8_constraint_adaptive as M8
from m8_state import M8State

SEED = 20261109
BOOTSTRAP_SEED = 20261113
ARMS = ("F1", "F3", "F5", "R")   # gold 固定位置 F1/F3/F5 + R（F1 固定、其后随机）
# v1 的 A/B/C 已废弃：C 组「完全随机」会打乱 start_key(F1)，
# 实测 C 组解析失败率 75%（A 25%、B 0%），三组不可比。详见 build_orders_v2 注释。
GOLD_TARGET_POS = 5      # B 组把 gold 放到第 5 位（1-based）

class ProbeArm(M8.M8Mechanism):
    """A2 原样，只改变**读序**（发给模型的函数顺序），其余不动。

    不覆盖 judge()，提示词逐字节一致。
    """

    ARM = "A2"
    READ_ORDER = []        # [(path, qname)]，由脚本按 A/B/C 组填入

    def _run_ladder(self, world, q_terms, text, budget, plan):
        spec = M8.ARMS[self.ARM]
        cons = self.last_constraints or []
        _files, seeds, allf = self.build_candidates(world)
        st = M8State(cons, link_mode=M8.LINK_MODE)
        reader = lambda f: world.read_function(f, max_lines=M8.BODY_MAX_LINES)
        eng = M8.ActionEngine(world=world, state=st, enable=(), reader=reader,
                              expand_per_route=M8.EXPAND_PER_ROUTE,
                              max_expand_cids=M8.MAX_EXPAND_CIDS,
                              max_expand_added=M8.MAX_EXPAND_ADDED)
        eng.add_many(seeds)
        eng.add_many(allf[:M8.POOL_FLOOR])

        # **按脚本指定的顺序读**，这是本实验唯一的干预
        read_keys = []
        for f in self.READ_ORDER:
            k = (f["path"], f["qname"])
            if k not in eng.cands:
                eng.add(f)
            eng.read_now(k)
            read_keys.append(k)
        eng.current = read_keys[0] if read_keys else None

        self.last_judge_ok = None
        judgments = []
        if spec.judge and read_keys and cons:
            js, rej, fmap, usage = self.judge(world, cons, read_keys, eng,
                                              plan.get("hypothesis"))
            self.last_judge_rejected = rej
            if js is None:
                self.last_judge_ok = False
            else:
                self.last_judge_ok = True
                judgments = js
                for j in js:
                    k = (j["func"]["path"], j["func"]["qname"])
                    st.install(j["func"], j["cid"], j["verdict"],
                               j["evidence"], eng.st.funcs[k].body_raw)
        self.last_judgments = judgments
        st.certify()
        self.last_downgraded = list(st.downgraded)
        self.last_retracted = list(st.retracted)
        ranked = st.rank(list(eng.cands))[:budget]
        self.last_state = st
        self.last_arm_report = {
            "arm": self.ARM, "cand_mode": M8.CAND_MODE,
            "gen_calls": self.gen_calls,
            "plan_ok": True, "judge_ok": self.last_judge_ok,
            "n_constraints": len(cons), "n_read": len(read_keys),
            "n_judgments": len(judgments),
            "read_keys": [list(k) for k in read_keys],
        }
        return [(a, b) for a, b in ranked]


def get_read_set(world, gold_targets, per_task=6):
    """复现 A2 的自然读集合与其**原始顺序**（不强制 gold）。"""
    m = M8.get_arm("A2")()
    allf = world.all_functions()
    by_key = {(f["path"], f["qname"]): f for f in allf}
    return by_key


def build_orders(base_keys, gold_keys, iid):
    """构造 A/B/C 三组的读序。base_keys 是 A2 自然读序（含 gold 位置信息）。"""
    gk = [k for k in base_keys if k in gold_keys]
    nk = [k for k in base_keys if k not in gold_keys]
    orders = {}
    # A：原始顺序
    orders["A"] = list(base_keys)
    # B：把 gold 移到第 5 位（后段）
    b = [k for k in nk]
    g0 = gk[0] if gk else None
    if g0 is not None:
        ins = min(GOLD_TARGET_POS - 1, len(b))
        b = b[:ins] + [g0] + b[ins:]
    orders["B"] = b
    # C：完全随机（按题派生 seed）
    c = list(base_keys)
    random.Random(zlib.crc32(("%s|C|%d" % (iid, BOOTSTRAP_SEED)).encode())).shuffle(c)
    orders["C"] = c
    return orders


def run_one(iid, gold_targets, arm, order_keys, by_key, dry_mock=False):
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = ProbeArm()
        m.READ_ORDER = [by_key[k] for k in order_keys if k in by_key]
        if dry_mock:
            m.caller = make_mock_caller()
        m.run_world(w, terms, text, budget=10)
        st = m.last_state
        rep = m.last_arm_report or {}
    finally:
        w.close()
    read_keys = [tuple(k) for k in (rep.get("read_keys") or [])]
    gidx = [i for i, k in enumerate(read_keys, 1) if k in gold_targets]
    per = {}
    for j in (m.last_judgments or []):
        k = (j["func"]["path"], j["func"]["qname"])
        d = per.setdefault(k, {"is_gold": k in gold_targets, "resp": 0})
        if j["verdict"] == "responsible":
            d["resp"] = 1
    gold_resp = [d["resp"] for k, d in per.items() if d["is_gold"]]
    return {
        "iid": iid, "arm": arm,
        "read_order": [k[1] for k in read_keys],
        "gold_idx": gidx,
        "n_read": len(read_keys),
        "n_judged": len(per),
        "n_gold_judged": len(gold_resp),
        "gold_resp": int(any(gold_resp)) if gold_resp else 0,
        "n_resp_total": sum(d["resp"] for d in per.values()),
        "judge_ok": m.last_judge_ok,
    }


def make_mock_caller():
    """dry-mock：只答第一个函数为 responsible，用于验证链路（不代表真实行为）。"""
    import re

    def caller(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            syms = re.findall(r"\[(S\d+)\] (\S+)", prompt)
            start = syms[0][0] if syms else "S1"
            cons = [{"cid": "C%d" % (i + 1), "trigger": "t", "actual": "a",
                     "expected": "e", "anchors": ["main"],
                     "source_span": "s"} for i in range(3)]
            return ({"constraints": cons, "start_symbol": start,
                     "relation": "contain", "edit_hypothesis": "h"}, {})
        fmap = {k: (p, s) for k, p, s in re.findall(
            r"\[(F\d+)\] path=(\S+) symbol=(\S+)", prompt)}
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        js = []
        for fk in sorted(fmap, key=lambda x: int(x[1:])):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in sorted(cmap):
                js.append({"f": fk, "c": ck,
                           "verdict": "responsible" if ev else "unknown",
                           "evidence": ev})
        return ({"judgments": js}, {})
    return caller

def build_orders_v2(base_keys, gold_keys, iid):
    """v2 设计（Lead 2026-11-10 修正）。

    为什么改：v1 的 C 组「完全随机」把 F1 也打乱了，而 F1 是 A2 的 start_key，
    改动它等于换了一个语义场景，不是纯粹的「位置偏移」。v1 实测 C 组解析失败率 75%
    （A 组 25%、B 组 0%），三组不可比。

    新三组：
      F1  gold 固定在 F1（原始状态）
      F3  gold 固定在 F3
      F5  gold 固定在 F5
      R   gold 位置随机，但 **F1 保持不动**（只打乱 F2 以后）
    这样「位置」是唯一被操纵的变量。
    """
    gk = [k for k in base_keys if k in gold_keys]
    nk = [k for k in base_keys if k not in gold_keys]
    head = base_keys[0] if base_keys else None    # F1 固定不动
    g0 = gk[0] if gk else None
    rest = [k for k in nk if k != head]

    def place(pos):
        """把 gold 放到 1-based 的第 pos 位，其余保持相对顺序。"""
        if g0 is None or head is None:
            return list(base_keys)
        if pos == 1:
            return [g0] + [k for k in base_keys if k != g0]
        slots = [k for k in ([head] + rest) if k != g0]
        out = list(slots)
        ins = min(pos - 1, len(out))
        out.insert(ins, g0)
        return out

    orders = {
        "F1": place(1),
        "F3": place(3),
        "F5": place(5),
    }
    # R：F1 固定，只打乱其后
    if head is not None:
        tail = [k for k in base_keys if k != head]
        random.Random(zlib.crc32(("%s|R|%d" % (iid, BOOTSTRAP_SEED)).encode())).shuffle(tail)
        orders["R"] = [head] + tail
    return orders
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--dry-mock", action="store_true")
    ap.add_argument("--sleep-between", type=float, default=25.0)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    assert "judge" not in ProbeArm.__dict__, "ProbeArm 不得覆盖 judge"
    assert ProbeArm.judge is M8.M8Mechanism.judge, "judge 必须同一对象"

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / ("runs/early-probes/009-mechanism-library/%s-position-probe" % ts))
    outdir.mkdir(parents=True, exist_ok=True)

    print("=" * 78)
    print("位置专项实验（%s）" % ("DRY-MOCK" if args.dry_mock else "真模型"))
    print("  A=原始顺序  B=gold 移到 F%d  C=完全随机" % GOLD_TARGET_POS)
    print("  输出 %s" % outdir)
    print("=" * 78)

    gold = E.load_gold(P0.lite_ids())
    # 优先挑「第 1 批里 gold 原本在 F1」的题，最能体现位置效应
    cand = []
    src = sorted(ROOT.glob("runs/early-probes/009-mechanism-library/*S2e-real100b"))
    if src:
        for line in (src[-1] / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            g = r.get("gold_order_idx") or []
            if r.get("effective") and g and g[0] == 1:
                cand.append(r["iid"])
    if not cand:
        print("[提示] 没有找到「gold 在 F1」的历史题，退化为任意有 gold 的题")
        cand = [i for i in sorted(gold) if (gold[i] or {}).get("targets")][:40]
    cand = cand[:args.n]
    print("  选中 %d 题（gold 原本在 F1）" % len(cand))
    for c in cand:
        print("    %s" % c)
    print()

    recs = []
    for iid in cand:
        gs = {(t[0], t[1]) for t in (gold.get(iid) or {}).get("targets") or []
              if isinstance(t, (list, tuple)) and len(t) >= 2}
        terms, _t = P0.issue_terms(iid)
        w = P1.P1World(iid)
        try:
            w.build(terms)
            by_key = {(f["path"], f["qname"]): f for f in w.all_functions()}
            # 取 A2 自然读序作为基准
            base = []
            for line in (sorted(ROOT.glob("runs/early-probes/009-mechanism-library/*S2e-real100b"))[-1] / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("iid") == iid:
                    base = [(j["path"], j["qname"]) for j in (r.get("judgments") or [])]
                    break
            seen, base_keys = set(), []
            for k in base:
                if k not in seen and k in by_key:
                    seen.add(k)
                    base_keys.append(k)
            if not base_keys:
                print("  %-32s 无基准读序，跳过" % iid[:32])
                continue
            orders = build_orders_v2(base_keys, gs, iid)
        finally:
            w.close()

        for arm in ARMS:
            try:
                rec = run_one(iid, gs, arm, orders[arm], by_key,
                              dry_mock=args.dry_mock)
            except Exception as ex:
                print("  [FAIL] %s %s -> %s" % (iid[:28], arm, ex))
                rec = {"iid": iid, "arm": arm, "error": str(ex)}
            recs.append(rec)
            with (outdir / "probe.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print("  %-30s %s  gold_idx=%-8s gold_resp=%s  n_resp=%s"
                  % (iid[:30], arm, rec.get("gold_idx"),
                     rec.get("gold_resp"), rec.get("n_resp_total")))
            if args.sleep_between and not args.dry_mock:
                time.sleep(args.sleep_between)

    summarize(recs, outdir, args)
    return 0


def summarize(recs, outdir, args):
    ok = [r for r in recs if "error" not in r]
    print()
    print("=" * 78)
    print("结果汇总（%d 条有效）" % len(ok))
    print("=" * 78)
    # **按 arm 报解析失败率**（Lead 要求：必须一开始就报，不能等 summary 才看出来）
    by, failed = {}, {}
    for r in recs:
        if "error" in r:
            continue
        if (r.get("n_judged") or 0) == 0:
            failed.setdefault(r["arm"], []).append(r)
        else:
            by.setdefault(r["arm"], []).append(r)
    print("  arm | 总数 | 解析失败(n_judged=0) | 失败率 | 有效 | gold_resp | 剔除后率")
    print("  " + "-" * 74)
    for arm in ARMS:
        rs, fl = by.get(arm) or [], failed.get(arm) or []
        tot = len(rs) + len(fl)
        if not tot:
            continue
        hit = sum(r["gold_resp"] for r in rs)
        print("  %-3s | %-4d | %-3d | %-6s | %-4d | %-3d | %s"
              % (arm, tot, len(fl),
                 "%.0f%%" % (100.0 * len(fl) / tot),
                 len(rs), hit,
                 "%.0f%%" % (100.0 * hit / len(rs)) if rs else "-"))
    print()
    for arm in ARMS:
        rs = by.get(arm) or []
        if not rs:
            continue
        gpos = [r["gold_idx"][0] for r in rs if r.get("gold_idx")]
        print("  %s 组有效记录 gold 平均位置 %.2f" % (
            arm, sum(gpos) / len(gpos) if gpos else 0))
    print()
    # 逐题对照表
    print("逐题对照（1 = gold 被判出）")
    print("  %-34s %s" % ("iid", "  ".join(ARMS)))
    seen = []
    for r in ok:
        if r["iid"] not in seen:
            seen.append(r["iid"])
    for iid in seen:
        vals = {r["arm"]: r["gold_resp"] for r in ok if r["iid"] == iid}
        print("  %-34s %s" % (iid[:34],
                              "  ".join(str(vals.get(a, "-")) for a in ARMS)))
    print()
    # 位置 - responsible 率（合并三组，验证位置效应）
    pos_cnt = {}
    for r in ok:
        for i, qn in enumerate(r.get("read_order") or [], 1):
            pass
    summary = {"n_records": len(ok),
               "by_arm": {a: {"n": len(v),
                              "gold_resp_rate": (sum(x["gold_resp"] for x in v)
                                                 / len(v) if v else None)}
                          for a, v in by.items()}}
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("产物 %s" % outdir)


if __name__ == "__main__":
    sys.exit(main())
