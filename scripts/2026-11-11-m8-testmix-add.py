"""C 组的公平版本：调用名只做**加分**，不取代 BM25 排序。

为什么需要这一步：首版 C 把「调用名命中」当作**主排序键**，
结果是把 BM25 序整个换掉，等于用一个二值标志取代了相关性打分。
那样测到的不是「测试线索有用吗」，而是「用二值标志换掉 BM25 会怎样」。
本脚本改为 score' = score + λ·1[命中]，λ 取 BM25 正分中位数的一个比例。
"""
import argparse, json, re, sqlite3, sys
import statistics as st
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")
import evaluate as E, pool as P0
import importlib.util
spec = importlib.util.spec_from_file_location("tm", ROOT / "scripts/2026-11-11-m8-testmix.py")
M = importlib.util.module_from_spec(spec)
_argv_saved = list(sys.argv)
sys.argv = ["x"]
spec.loader.exec_module(M)
sys.argv = _argv_saved

FR = M.load_firstread()
GOLD = E.load_gold(P0.lite_ids())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--lambdas", default="0.1,0.25,0.5,1.0")
    ap.add_argument("--tag", default="add")
    a = ap.parse_args()
    lams = [float(x) for x in a.lambdas.split(",") if x.strip()]
    iids = sorted(i for i in FR if FR[i].get("n_read"))
    if a.limit:
        iids = iids[:a.limit]
    print("题数 %d   λ 比例 %s" % (len(iids), lams))

    rows = []
    for n, iid in enumerate(iids, 1):
        read = {tuple(k) for k in (FR[iid].get("read_keys") or [])}
        g = GOLD.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        unseen = tgt - read
        if not unseen:
            continue
        try:
            terms, _ = P0.issue_terms(iid)
            P = P0.Pool(iid).build(terms)
        except Exception:
            continue
        try:
            order = M.build_cand(P, read, terms)
            if not order:
                continue
            A = M.pick_by_file(order, lambda c: True, budget=10 ** 9)
            budget = len(M.keys_of(A))
            Bp = M.pick_by_file(order, lambda c: not c["is_test"], budget)
            Bk = M.keys_of(Bp)

            wins = [c for c in order if not c["is_test"]]
            pos = [c["score"] for c in wins if c["score"] > 0]
            unit = st.median(pos) if pos else 1.0

            window = list(P.s0_paths[:M.CAND_F_FILES])
            tpaths = [p for p in window if M.is_test_entity(p, "")]
            raw = M.raw_contents(M.snapshot_of(iid), tpaths)
            calls = set()
            for txt in raw.values():
                calls.update(M.CALL.findall(txt or ""))

            def mk(lam):
                def f(c):
                    hit = 1.0 if (c["qname"] or "").split(".")[-1] in calls else 0.0
                    return c["score"] + lam * unit * hit
                return f

            def top4(keys, scorefn=None):
                """取前 4。**必须用该组自己的排序键**。

                首版这里固定用 BM25 的 order，导致四档 λ 的前 4 命中完全相同（都是 38），
                看起来像「加性线索毫无作用」，实际上是排序键根本没生效——
                那是实现错误，不是实验结论。
                """
                if scorefn is None:
                    sel = [c for c in order if (c["path"], c["qname"]) in keys][:M.TOPK]
                else:
                    sel = sorted([c for c in order if (c["path"], c["qname"]) in keys],
                                 key=lambda c: (-scorefn(c), -c["score"],
                                                c["path"], c["qname"]))[:M.TOPK]
                return {(c["path"], c["qname"]) for c in sel}

            rec = {"iid": iid, "n_unseen": len(unseen),
                   "B_reach": len(unseen & Bk), "B_top4": len(unseen & top4(Bk))}
            for lam in lams:
                f = mk(lam)
                seq = sorted(order, key=lambda c: (-f(c), -c["score"], c["path"], c["qname"]))
                out, total = {}, 0
                for c in seq:
                    if c["is_test"]:
                        continue
                    lst = out.setdefault(c["path"], [])
                    if len(lst) >= M.PER_FILE:
                        continue
                    lst.append(c)
                    total += 1
                    if total >= budget:
                        break
                k = M.keys_of(out)
                rec["L%s_reach" % lam] = len(unseen & k)
                rec["L%s_top4" % lam] = len(unseen & top4(k, f))
            rows.append(rec)
        finally:
            P.close()
        if n % 40 == 0:
            print("  %d/%d" % (n, len(iids)), flush=True)

    out = ROOT / "runs/early-probes/009-mechanism-library" / ("20261111-testmix-%s.json" % a.tag)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    NU = sum(r["n_unseen"] for r in rows)
    print()
    print("可判题 %d，未读 gold %d" % (len(rows), NU))
    print("%-8s %8s %9s %9s %9s" % ("组", "可达", "可达率", "前4命中", "前4率"))
    print("%-8s %8d %8.1f%% %9d %8.1f%%"
          % ("B", sum(r["B_reach"] for r in rows),
             100.0 * sum(r["B_reach"] for r in rows) / NU,
             sum(r["B_top4"] for r in rows),
             100.0 * sum(r["B_top4"] for r in rows) / NU))
    for lam in lams:
        rk, tk = "L%s_reach" % lam, "L%s_top4" % lam
        print("%-8s %8d %8.1f%% %9d %8.1f%%"
              % ("+%.2f" % lam, sum(r[rk] for r in rows),
                 100.0 * sum(r[rk] for r in rows) / NU,
                 sum(r[tk] for r in rows),
                 100.0 * sum(r[tk] for r in rows) / NU))
    print()
    from math import comb
    def mcn(b, c):
        nn = b + c
        if nn == 0:
            return 1.0
        k = min(b, c)
        return min(1.0, 2 * sum(comb(nn, i) for i in range(k + 1)) / (2.0 ** nn))
    for lam in lams:
        tk = "L%s_top4" % lam
        w = l = t = 0
        for r in rows:
            if r[tk] > r["B_top4"]: w += 1
            elif r[tk] < r["B_top4"]: l += 1
            else: t += 1
        print("λ=%.2f  vs B: 赢 %d / 输 %d / 平 %d   McNemar p=%.4f"
              % (lam, w, l, t, mcn(w, l)))
    print()
    for lam in lams:
        rk = "L%s_reach" % lam
        drop = sum(1 for r in rows if r[rk] < r["B_reach"])
        print("λ=%.2f 可达低于 B 的题: %d / %d（B 合计 %d，该档 %d）"
              % (lam, drop, len(rows),
                 sum(r["B_reach"] for r in rows if r[rk] < r["B_reach"]),
                 sum(r[rk] for r in rows if r[rk] < r["B_reach"])))
    print()
    print("-> %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())