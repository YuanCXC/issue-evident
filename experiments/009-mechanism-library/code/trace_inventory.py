"""清点轨迹里**真实存在**的证据类型，为 P1 / 边际收益实验的启动条件提供依据。

不做参数扫描，只回答一个事实问题：落盘的轨迹里到底有什么。

输出
  1. 记录类型分布（内容读取 / 访问失败）与失败原因
  2. 每题的读取规模分布
  3. 判断槽位分布（预期全部 undetermined）
  4. **重复读取检测**：同一函数被读多次的比例 —— 这是「边际收益递减」的
     唯一离线可见痕迹，也是下一步「读取后是否产生新信息」的对照基线
  5. 读取覆盖：读过的函数占全仓函数的比例

用法
    python trace_inventory.py --trace-file <path> --gold-from-lite
"""
from __future__ import annotations

import argparse
import gzip
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import trace as TRACE

ROOT = Path(__file__).resolve().parents[3]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace-file", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    path = Path(args.trace_file)
    traces = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            # 兼容两种落盘格式：带 stats 的（TraceSink）与只有 records 的
            if "stats" not in d:
                tr = TRACE.Trace(iid=d["iid"])
                tr.records = d["records"]
                d["stats"] = tr.stats()
            traces.append(d)

    print(f"轨迹文件 {path}")
    print(f"题数 {len(traces)}\n")

    # 1. 记录类型
    kinds = Counter()
    reasons = Counter()
    ops = Counter()
    for t in traces:
        for r in t["records"]:
            kinds[r["kind"]] += 1
            ops[r["op"]] += 1
            if r["kind"] == TRACE.KIND_ACCESS:
                reasons[r.get("reason") or "?"] += 1
    print("===== 1. 记录类型 =====")
    print(f"  内容读取 {kinds[TRACE.KIND_READ]:,}  访问失败 {kinds[TRACE.KIND_ACCESS]:,}")
    print(f"  调用来源: {dict(ops)}")
    if reasons:
        print(f"  失败原因: {dict(reasons)}")

    # 2. 规模分布
    print("\n===== 2. 每题读取规模 =====")
    nrec = [len(t["records"]) for t in traces]
    nread = [t["stats"]["n_reads"] for t in traces]
    chars = [t["stats"]["chars"] for t in traces]
    print(f"  记录数  中位 {st.median(nrec):.0f}  最小 {min(nrec)}  最大 {max(nrec)}")
    print(f"  内容读取 中位 {st.median(nread):.0f}  最小 {min(nread)}  最大 {max(nread)}")
    print(f"  字符数  中位 {st.median(chars):,.0f}  合计 {sum(chars):,}")

    # 3. 判断槽位
    print("\n===== 3. 判断槽位 =====")
    jud = Counter()
    for t in traces:
        for r in t["records"]:
            jud[r["judgment"]] += 1
    print(f"  {dict(jud)}")
    if set(jud) == {"undetermined"}:
        print("  → 全部 undetermined：检查器只读了源码，**没有产生任何解释级判断**")
        print("     这正是用户指出的情况。P1 所需的「明确反证」目前不存在，")
        print("     必须另建独立判定过程才能谈论证据反驳剪枝。")

    # 4. 重复读取
    print("\n===== 4. 重复读取（边际收益递减的唯一离线痕迹）=====")
    dup_tasks = 0
    dup_pairs = 0
    tot_reads = 0
    reuse_hist = Counter()
    for t in traces:
        seen = Counter()
        for r in t["records"]:
            if r["kind"] != TRACE.KIND_READ:
                continue
            key = (r["target"].get("path"), r["target"].get("qname"),
                   tuple(r["lines"]))
            seen[key] += 1
            tot_reads += 1
        if any(v > 1 for v in seen.values()):
            dup_tasks += 1
        dup_pairs += sum(v - 1 for v in seen.values() if v > 1)
        for v in seen.values():
            reuse_hist[v] += 1
    print(f"  有重复读取的题: {dup_tasks}/{len(traces)}")
    print(f"  重复读取次数（超出首次的部分）: {dup_pairs}/{tot_reads} = "
          f"{dup_pairs/max(1,tot_reads):.1%}")
    print(f"  同一 (path,qname,行区间) 被读次数分布: {dict(sorted(reuse_hist.items()))}")

    # 5. 覆盖
    print("\n===== 5. 读取覆盖 =====")
    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    rows = []
    for t in traces:
        iid = t["iid"]
        funcs = {(r["target"].get("path"), r["target"].get("qname"))
                 for r in t["records"]
                 if r["kind"] == TRACE.KIND_READ and r["target"].get("qname")}
        g = gold.get(iid) or {}
        tg = set()
        for x in (g.get("target") or []):
            if isinstance(x, dict):
                tg.add((x.get("path") or x.get("p"), x.get("qname") or x.get("q")))
            elif isinstance(x, (list, tuple)) and len(x) >= 2:
                tg.add((x[0], x[1]))
        rows.append({"iid": iid, "n_funcs_read": len(funcs),
                     "n_gold": len(tg), "n_gold_read": len(funcs & tg)})
    print(f"  每题读到的不同函数数 中位 "
          f"{st.median([r['n_funcs_read'] for r in rows]):.0f}")
    print(f"  读到了 gold 的题: {sum(1 for r in rows if r['n_gold_read'])}/{len(rows)}")
    print(f"  其中读全全部 gold 的题: "
          f"{sum(1 for r in rows if r['n_gold'] and r['n_gold_read'] == r['n_gold'])}")

    out = Path(args.out) if args.out else path.parent / "inventory.json"
    out.write_text(json.dumps({
        "n_tasks": len(traces),
        "kinds": dict(kinds), "ops": dict(ops), "reasons": dict(reasons),
        "judgments": dict(jud),
        "reads_median": st.median(nread),
        "dup_read_tasks": dup_tasks, "dup_reads": dup_pairs,
        "total_reads": tot_reads,
        "cover_rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物 {out}")


if __name__ == "__main__":
    main()
