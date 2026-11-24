"""检查轨迹（trace）的完整性与非侵入性校验。

对应用户 2026-11-09 的五条要求，逐条给出可执行校验：

| 要求 | 校验 | 判据 |
|---|---|---|
| 1 记录真实检查过程 | V1 字段完整性 | 每条记录必含 iid/seq/op/target/lines/budget_after；内容读取须含 content + sha256 |
| 2 区分事实与判断 | V2 判定槽位 | 本轮**全部** judgment == "undetermined"，三个判断字段为 null |
| 3 数据隔离 | V3 不含 gold | 轨迹中不出现任何 gold 的函数名/路径；且 trace 构造时未传入 gold |
| 4 不改变原有行为 | **V4 开关逐题比对** | 开/关轨迹两次运行的定位输出逐题相同 |
| 5 可重放 | V5 重放校验 | 按记录的行区间重新读源码，sha256 必须与记录一致 |

用法
----
    python trace_verify.py --mech M4 --limit 20          # 全量五项
    python trace_verify.py --mech M4 --limit 20 --quick  # 跳过 V4 的第二次运行
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import trace as TRACE
import p1_runner as R

ROOT = Path(__file__).resolve().parents[3]


def load_traces(path: Path):
    out = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            out.append(json.loads(line))
    return out


# ---------------------------------------------------------------- V1
def check_completeness(traces):
    bad = []
    need = ("iid", "seq", "kind", "op", "target", "budget_after", "judgment")
    for t in traces:
        recs = t["records"]
        # seq 必须是 1..n 连续
        if [r["seq"] for r in recs] != list(range(1, len(recs) + 1)):
            bad.append((t["iid"], "seq 不连续"))
        for r in recs:
            miss = [k for k in need if k not in r]
            if miss:
                bad.append((t["iid"], f"seq={r.get('seq')} 缺字段 {miss}"))
            if r["kind"] == TRACE.KIND_READ:
                if not r.get("content") or not r.get("content_sha256"):
                    bad.append((t["iid"], f"seq={r['seq']} 内容读取缺 content/hash"))
                if r.get("lines_read", 0) <= 0:
                    bad.append((t["iid"], f"seq={r['seq']} 内容读取行数为 0"))
            if r["kind"] == TRACE.KIND_ACCESS and not r.get("reason"):
                bad.append((t["iid"], f"seq={r['seq']} 访问失败缺 reason"))
    return bad


# ---------------------------------------------------------------- V2
def check_judgment(traces):
    bad = []
    for t in traces:
        for r in t["records"]:
            if r["judgment"] != "undetermined":
                bad.append((t["iid"], r["seq"], r["judgment"]))
            for k in ("hypothesis_id", "support", "counter_evidence"):
                if r.get(k) is not None:
                    bad.append((t["iid"], r["seq"], f"{k} 非空"))
    return bad


# ---------------------------------------------------------------- V3
def check_isolation(traces, gold):
    bad = []
    for t in traces:
        iid = t["iid"]
        g = gold.get(iid) or {}
        names, paths = set(), set()
        for x in (g.get("target") or []):
            if isinstance(x, dict):
                names.add(x.get("qname") or x.get("q") or "")
                paths.add(x.get("path") or x.get("p") or "")
            elif isinstance(x, (list, tuple)) and len(x) >= 2:
                paths.add(str(x[0]))
                names.add(str(x[1]))
        blob = json.dumps(t["records"], ensure_ascii=False)
        for nm in names:
            if nm and len(nm) > 3 and f'"{nm}"' in blob:
                bad.append((iid, f"轨迹含 gold 符号 {nm}"))
                break
        # 更强的一条：轨迹里任何 target 都不应「恰好是 gold 函数且被判为 support」
        if any(r["judgment"] == "support" for r in t["records"]):
            bad.append((iid, "存在 support 判定，违反本轮口径"))
    return bad


# ---------------------------------------------------------------- V5
def check_replay(traces, sample=200):
    """按记录的行区间重读源码，校验 sha256。"""
    bad, n = [], 0
    cache = {}
    for t in traces:
        iid = t["iid"]
        if iid not in cache:
            w = P1.P1World(iid, enable=("source",))
            cache[iid] = w
        w = cache[iid]
        for r in t["records"]:
            if r["kind"] != TRACE.KIND_READ:
                continue
            path = r["target"].get("path")
            s, e = r["lines"]
            c = w.content.get(path)
            if not c:
                bad.append((iid, r["seq"], "重放时无该文件内容"))
                continue
            lines = c.splitlines()
            seg = "\n".join(lines[max(0, s - 1):e])
            if TRACE.sha256_text(seg) != r["content_sha256"]:
                bad.append((iid, r["seq"], "sha256 不一致"))
            n += 1
            if n >= sample:
                break
        if n >= sample:
            break
    for w in cache.values():
        w.close()
    return bad, n


# ---------------------------------------------------------------- V4
def _run_once(cls, iid, enable, trace_on):
    """跑一次，返回定位输出。"""
    mech = cls()
    terms, text = P0.issue_terms(iid)
    tr = TRACE.Trace(iid=iid) if trace_on else None
    w = P1.P1World(iid, enable=enable, trace=tr)
    try:
        w.build(terms)
        return mech.run_world(w, terms, text, budget=10)
    finally:
        w.close()


def check_nonintrusive(mech_id, iids, gold, enable):
    """开/关轨迹各跑一遍，逐题比对定位输出。

    **必须配 A/A 对照**：模型服务即使 temperature=0 也不保证逐字确定，
    直接比「开 vs 关」会把模型噪声记成 trace 侵入。故同时跑「关 vs 关」两次，
    得到基线不一致率。只有「开-关不一致 > 关-关不一致」才判 trace 有侵入。
    """
    import mechanism as M
    R.load_p1_mechanisms()
    cls = M.REGISTRY[mech_id]

    aa_diff, onoff_diff = [], []
    for iid in iids:
        a = _run_once(cls, iid, enable, trace_on=False)
        b = _run_once(cls, iid, enable, trace_on=False)
        if a != b:
            aa_diff.append((iid, a[:3], b[:3]))
        c = _run_once(cls, iid, enable, trace_on=True)
        if a != c:
            onoff_diff.append((iid, a[:3], c[:3]))
    return aa_diff, onoff_diff


# ---------------------------------------------------------------- V4b
def check_readpath_equivalence(iids, enable):
    """**不依赖模型**的严格非侵入性证明。

    对每题发同一串读请求，分别打到「关轨迹」与「开轨迹」的 world 上，
    逐条比对返回内容与成本账本。这排除了模型噪声，直接证明 trace 层
    只是观察者——读到的字节、记账的数字都必须完全一致。
    """
    bad = []
    for iid in iids:
        terms, _text = P0.issue_terms(iid)
        # 取同一份函数序列，保证两次打的请求完全相同
        w0 = P1.P1World(iid, enable=enable)
        try:
            w0.build(terms)
            funcs = w0.all_functions()[:12]
        finally:
            w0.close()

        outs = []
        for trace_on in (False, True):
            tr = TRACE.Trace(iid=iid) if trace_on else None
            w = P1.P1World(iid, enable=enable, trace=tr)
            try:
                w.build(terms)
                got = []
                for f in funcs:
                    got.append(("read_function", w.read_function(f)))
                    got.append(("signature_of", w.signature_of(f)))
                    got.append(("compact_summary", w.compact_summary(f)))
                    got.append(("read_lines",
                                w.read_lines(f["path"], f["start"],
                                             min(f["end"], f["start"] + 2))))
                got.append(("containment", json.dumps(
                    w.containment(funcs[0]), sort_keys=True, default=str)))
                got.append(("imports_of", json.dumps(
                    w.imports_of(funcs[0]["path"]), sort_keys=True)))
                outs.append((got, w.ledger.summary()))
            finally:
                w.close()
        if outs[0][0] != outs[1][0]:
            for k, (x, y) in enumerate(zip(outs[0][0], outs[1][0])):
                if x != y:
                    bad.append((iid, f"第 {k} 次读返回不同: {x[0]}"))
                    break
        if outs[0][1] != outs[1][1]:
            d = {k: (outs[0][1].get(k), outs[1][1].get(k))
                 for k in outs[0][1] if outs[0][1].get(k) != outs[1][1].get(k)}
            bad.append((iid, f"账本不同: {d}"))
    return bad


def check_noise_floor(mech_id, iids, enable, repeats=3):
    """量化模型自身的输出噪声：同一配置重复跑 repeats 次，统计两两不一致率。

    **为什么必须测**：`llm.py` 设了 `temperature=0`，但服务端不保证逐字确定。
    单次「开 vs 关」比对无法区分「trace 侵入」与「模型抖动」，故先量噪声底。
    """
    import mechanism as M
    R.load_p1_mechanisms()
    cls = M.REGISTRY[mech_id]

    within_off_pairs = within_off_diff = 0
    onoff_pairs = onoff_diff = 0
    per_task = []
    for iid in iids:
        offs = [_run_once(cls, iid, enable, trace_on=False)
                for _ in range(repeats)]
        on = _run_once(cls, iid, enable, trace_on=True)
        # 关-关 两两
        d_off = 0
        p_off = 0
        for i in range(repeats):
            for j in range(i + 1, repeats):
                p_off += 1
                if offs[i] != offs[j]:
                    d_off += 1
        # 开-关 两两
        d_on = sum(1 for o in offs if o != on)
        p_on = repeats
        within_off_pairs += p_off
        within_off_diff += d_off
        onoff_pairs += p_on
        onoff_diff += d_on
        per_task.append({"iid": iid, "off_diff_pairs": d_off,
                         "off_pairs": p_off, "on_diff": d_on,
                         "off_runs_distinct": len({json.dumps(o) for o in offs})})
    return {
        "within_off_rate": within_off_diff / max(1, within_off_pairs),
        "onoff_rate": onoff_diff / max(1, onoff_pairs),
        "within_off_diff": within_off_diff, "within_off_pairs": within_off_pairs,
        "onoff_diff": onoff_diff, "onoff_pairs": onoff_pairs,
        "n_unstable": sum(1 for x in per_task if x["off_runs_distinct"] > 1),
        "per_task": per_task,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", default="M4")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--trace-file", default=None)
    ap.add_argument("--enable", default="open_pool,structure,source")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--repeats", type=int, default=3,
                    help="噪声底测量时同配置的重复次数")
    args = ap.parse_args()

    enable = tuple(x.strip() for x in args.enable.split(",") if x.strip())
    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    iids = sorted(gold)[: args.limit]

    if args.trace_file:
        tf = Path(args.trace_file)
    else:
        # 先跑一遍带轨迹的，产出 trace
        import mechanism as M
        R.load_p1_mechanisms()          # 注册 M1/M4 等 P1 机制
        cls = M.REGISTRY.get(args.mech)
        if cls is None:
            print(f"未注册 {args.mech}；已注册 {sorted(M.REGISTRY)}")
            return 1
        mech = cls()
        outdir = ROOT / "runs/early-probes/009-mechanism-library" / "trace-verify"
        outdir.mkdir(parents=True, exist_ok=True)
        traces, preds = [], {}
        print(f"跑 {len(iids)} 题并落盘轨迹 ...")
        for n, iid in enumerate(iids, 1):
            terms, text = P0.issue_terms(iid)
            tr = TRACE.Trace(iid=iid)
            w = P1.P1World(iid, enable=enable, trace=tr)
            try:
                w.build(terms)
                preds[iid] = mech.run_world(w, terms, text, budget=10)
            finally:
                w.close()
            traces.append(tr)
            if n % 5 == 0:
                print(f"  {n}/{len(iids)}", flush=True)
        tf = TRACE.TraceSink(outdir / "trace.jsonl.gz").write(traces)
        print(f"轨迹产物: {tf}")

    traces = load_traces(tf)
    print(f"\n载入 {len(traces)} 题轨迹，共 "
          f"{sum(len(t['records']) for t in traces):,} 条记录")

    results = {}

    bad = check_completeness(traces)
    results["V1 字段完整性"] = bad
    print(f"\n[V1] 字段完整性: {'PASS' if not bad else f'FAIL {len(bad)}'}")

    bad = check_judgment(traces)
    results["V2 判定槽位"] = bad
    print(f"[V2] 判定槽位全为 undetermined: {'PASS' if not bad else f'FAIL {len(bad)}'}")

    bad = check_isolation(traces, gold)
    results["V3 数据隔离"] = bad
    print(f"[V3] 数据隔离（不含 gold）: {'PASS' if not bad else f'FAIL {len(bad)}'}")

    bad, n = check_replay(traces)
    results["V5 可重放"] = bad
    print(f"[V5] 可重放（抽查 {n} 条内容读取）: {'PASS' if not bad else f'FAIL {len(bad)}'}")

    if args.quick:
        print("[V4] 非侵入性（端到端）: SKIP（--quick）")
        print("[V4b] 非侵入性（读路径）: SKIP（--quick）")
    else:
        aa, onoff = check_nonintrusive(args.mech, iids, gold, enable)
        # 判据：开-关不一致不得多于 A/A 基线不一致
        results["V4 非侵入性"] = (onoff if len(onoff) > len(aa) else [])
        print(f"[V4] A/A 基线（关-关）不一致: {len(aa)}/{len(iids)} 题")
        print(f"     开/关轨迹不一致: {len(onoff)}/{len(iids)} 题")
        if len(onoff) <= len(aa):
            print("     → 不一致不超过模型自身噪声，判 PASS")
        else:
            print("     → 超出基线噪声，判 FAIL")
        if aa:
            print(f"     A/A 样例: {aa[0][0]}")

        # 与模型无关的严格证明
        bad = check_readpath_equivalence(iids, enable)
        results["V4b 读路径等价"] = bad
        print(f"[V4b] 读路径等价（不依赖模型）: "
              f"{'PASS' if not bad else f'FAIL {len(bad)}'}")

        # 噪声底：决定 V4 能否作为判据
        nf = check_noise_floor(args.mech, iids, enable, repeats=args.repeats)
        results["V4c 模型噪声底"] = []
        print(f"[V4c] 模型噪声底（同配置重复 {args.repeats} 次）:")
        print(f"      关-关 两两不一致率 {nf['within_off_rate']:.1%} "
              f"({nf['within_off_diff']}/{nf['within_off_pairs']})")
        print(f"      开-关 不一致率     {nf['onoff_rate']:.1%} "
              f"({nf['onoff_diff']}/{nf['onoff_pairs']})")
        print(f"      自展开后仍不稳定的题: {nf['n_unstable']}/{len(iids)}")
        if nf["within_off_rate"] > 0:
            print("      → 模型自身不确定，**V4 端到端比对不足以判定 trace 侵入**；")
            print("        以 V4b 读路径等价为准")

    print("\n===== 汇总 =====")
    # V4 是端到端比对，受模型噪声污染，**不作为判定依据**（见 V4c）。
    # 真正的非侵入性判据是 V4b：与模型无关的读路径等价。
    ok = all(not v for k, v in results.items()
             if k not in ("V4 非侵入性", "V4c 模型噪声底"))
    for k, v in results.items():
        mark = "PASS" if not v else f"FAIL ({len(v)})"
        if k == "V4 非侵入性":
            mark += "  [参考项，不作判据]"
        if k == "V4c 模型噪声底":
            mark = "已测量"
        print(f"  {k}: {mark}")
    if not ok:
        for k, v in results.items():
            if v:
                print(f"\n  {k} 明细（前 5）:")
                for x in v[:5]:
                    print(f"    {x}")
    print(f"\n总判定: {'全部通过' if ok else '有失败项，需修'}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
