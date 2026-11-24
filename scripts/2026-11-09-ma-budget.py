"""M-A 预算匹配对照：在相同「检查函数数」预算下，比较三种策略的 gold 召回。

三种策略
  MA  从 issue 触发入口做调用图 BFS，按跳数由近到远取到预算为止
  FF  文件优先：按 S0 文件序，把文件内函数依次加入，直到预算
  G   全仓 S0 函数序：按全仓 BM25 函数序取前 budget 个（现有最强免费基线）

预算：50 / 100 / 200 / 500 / 1000 / 2000

入口抽取与调用图构造与 `2026-11-09-ma-reach-probe.py` 完全一致（同函数复用）。
"""
import gzip, json, statistics as st, sys, time, warnings
from collections import Counter, defaultdict
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
_m = SourceFileLoader("ma_reach", str(ROOT / "scripts/2026-11-09-ma-reach-probe.py")).load_module()

OUT = ROOT / "runs/early-probes/007-预研/20261109T1620-ma-budget"
OUT.mkdir(parents=True, exist_ok=True)
BUDGETS = (50, 100, 200, 500, 1000, 2000)
warnings.filterwarnings("ignore", category=SyntaxWarning)


def main():
    gold = {}
    for line in _m.XC.open(encoding="utf-8"):
        r = json.loads(line)
        gold[r["iid"]] = r["per_gf"]
    pools = {}
    with gzip.open(_m.PC, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            pools[d["iid"]] = d
    text = {}
    with _m.TEST.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["instance_id"] in gold:
                text[d["instance_id"]] = d.get("problem_statement") or ""

    by_sid = defaultdict(list)
    for iid in gold:
        p = pools.get(iid)
        if p and iid in text:
            by_sid[p["snapshot_id"]].append(iid)

    recs = []
    t0 = time.time()
    for k, (sid, iids) in enumerate(sorted(by_sid.items()), 1):
        content, funcs = _m.load_snapshot(sid)
        if not funcs:
            continue
        adj, _ = _m.build_graph(content, funcs)
        qn_idx = defaultdict(list)
        for i, f in enumerate(funcs):
            qn_idx[_m.last_seg(f["qname"])].append(i)
        path_funcs = defaultdict(list)
        for i, f in enumerate(funcs):
            path_funcs[f["path"]].append(i)
        s0_order = list(range(len(funcs)))          # 占位，下面每题按 s0_paths 重排

        for iid in iids:
            p = pools[iid]
            gfs = gold[iid]
            efiles, esyms, _src = _m.extract_entries(text[iid])

            entry = set()
            for s in esyms:
                entry.update(qn_idx.get(s, ()))
            for fp in efiles:
                norm = fp.lstrip("./")
                for path, idxs in path_funcs.items():
                    if path == norm or path.endswith("/" + norm):
                        entry.update(idxs)

            gold_idx = set()
            for g in gfs:
                for i in qn_idx.get(_m.last_seg(g["q"]), ()):
                    if funcs[i]["path"] == g["p"]:
                        gold_idx.add(i)

            rec = {"iid": iid, "n_gold": len(gfs), "gold_mapped": len(gold_idx),
                   "has_entry": bool(entry)}

            # MA：按 BFS 距离由近到远排成序列
            ma_seq = []
            if entry:
                dist = _m.bfs(adj, entry, 3)
                ma_seq = sorted(dist, key=lambda i: (dist[i], i))

            # FF：S0 文件序，文件内函数按 start 行
            ff_seq = []
            for path in p["s0_paths"]:
                for i in sorted(path_funcs.get(path, ()),
                                key=lambda j: funcs[j]["start"]):
                    ff_seq.append(i)

            # G：全仓 S0 函数序（pool 里就是全仓序）
            g_seq = []
            seen = set()
            for f in p["pool"]:
                for i in qn_idx.get(_m.last_seg(f["qname"]), ()):
                    if i not in seen and funcs[i]["path"] == f["path"] \
                            and funcs[i]["start"] == f["start"]:
                        seen.add(i)
                        g_seq.append(i)
            # pool 只存前 N 条；不足时补文件优先，保证达到最大预算
            if len(g_seq) < max(BUDGETS):
                for i in ff_seq:
                    if i not in seen:
                        seen.add(i)
                        g_seq.append(i)

            for b in BUDGETS:
                rec[f"ma@{b}"] = len(set(ma_seq[:b]) & gold_idx)
                rec[f"ff@{b}"] = len(set(ff_seq[:b]) & gold_idx)
                rec[f"g@{b}"] = len(set(g_seq[:b]) & gold_idx)
            recs.append(rec)
        print(f"  [{k}/{len(by_sid)}] 累计 {len(recs)} 题 ({time.time()-t0:.0f}s)", flush=True)

    with (OUT / "budget_records.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    E = [r for r in recs if r["has_entry"]]
    print(f"\n===== 预算匹配（分母 A：有入口的 {len(E)} 题，gold 函数 "
          f"{sum(r['gold_mapped'] for r in E)} 个）=====")
    print(f"{'预算':>6} {'MA召回':>8} {'FF召回':>8} {'G召回':>8} {'MA全覆盖':>9} {'FF全覆盖':>9}")
    for b in BUDGETS:
        gt = sum(r["gold_mapped"] for r in E)
        ma = sum(r[f"ma@{b}"] for r in E)
        ff = sum(r[f"ff@{b}"] for r in E)
        g = sum(r[f"g@{b}"] for r in E)
        maf = sum(1 for r in E if r["gold_mapped"] and r[f"ma@{b}"] == r["gold_mapped"])
        fff = sum(1 for r in E if r["gold_mapped"] and r[f"ff@{b}"] == r["gold_mapped"])
        print(f"{b:>6} {ma/max(1,gt):>7.1%} {ff/max(1,gt):>7.1%} {g/max(1,gt):>7.1%} "
              f"{maf/len(E):>8.1%} {fff/len(E):>8.1%}")

    print(f"\n===== 分母 B：全部 {len(recs)} 题 =====")
    for b in BUDGETS:
        gt = sum(r["gold_mapped"] for r in recs)
        ma = sum(r[f"ma@{b}"] for r in recs)
        ff = sum(r[f"ff@{b}"] for r in recs)
        g = sum(r[f"g@{b}"] for r in recs)
        print(f"{b:>6} MA {ma/max(1,gt):>6.1%}  FF {ff/max(1,gt):>6.1%}  G {g/max(1,gt):>6.1%}")

    print(f"\n总耗时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
