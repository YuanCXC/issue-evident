"""087 zero-call: is callee_count a real mechanism, or a size proxy found by shopping?

086 compared six orderings on the same 42 tasks and callee_count came first at 8/42. That
is exactly the pattern the error log calls "picking the best arm after seeing gold": six
candidates, one winner, no independent reason to trust it. This checks two things 086 did
not, before any of it is used as a mechanism.

  C1 size confound. callee_count counts distinct called names landing in a file. A large
     file defines more functions, so more names can land in it, so it may simply be
     rewarding big files. Test: correlate callee_count with file size, and re-rank with
     callee_count normalised by size.
  C2 specificity. A name called from many places is not evidence about any one file. The
     079 specificity idea failed on caller side, but on the callee side the prediction is
     concrete: weight each called name by 1/(files bearing that name) and see whether it
     beats the raw count.

If C1 explains the gain, callee_count is a size prior and the 086 result is a nuisance
correlation rather than a mechanism. If the gain survives normalisation, it is at least
not size.

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import math
from collections import defaultdict
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov087", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind087", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/087-callee-count-check/20261121-checks42"
TOPK = 5


def spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos + 1.0
        return r
    rx, ry = ranks(xs), ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            seed_set = set(seeds)
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set][0]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                modules = binding.module_index(repo.source)
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                # global name -> owning files, for specificity weighting
                name_owners = defaultdict(set)
                for sym in repo.symbols.values():
                    name_owners[sym.name.rsplit(".", 1)[-1]].add(sym.path)
                tables = {}
                for p in seeds:
                    try:
                        tables[p] = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
                    except SyntaxError:
                        tables[p] = {}
                callee_names = defaultdict(set)
                for p in seeds:
                    table = tables[p]
                    for sid in repo.by_file.get(p, []):
                        for callee in repo.raw_calls.get(sid, ()):
                            root = callee.split(".")[0]
                            if root == "self" or root not in table:
                                continue
                            bound = table[root]
                            full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                            for q in binding.resolve_module(full, modules):
                                if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                                    continue
                                callee_names[q].add(callee.rsplit(".", 1)[-1])
                pool = set(callee_names)
                if not pool:
                    rows.append({"iid": iid, "pool": 0})
                    continue
                size = {q: max(1, len(repo.source.get(q, "").splitlines())) for q in pool}
                symcount = {q: len(repo.by_file.get(q, [])) for q in pool}
                raw = {q: len(callee_names[q]) for q in pool}
                per_line = {q: raw[q] / size[q] * 100 for q in pool}
                per_sym = {q: raw[q] / max(1, symcount[q]) for q in pool}
                spec = {q: sum(1.0 / max(1, len(name_owners[t])) for t in callee_names[q]) for q in pool}

                def rank_of(scores):
                    order = sorted(pool, key=lambda q: (-scores[q], q))
                    return order.index(target) + 1 if target in order else None

                o = {k: rank_of(v) for k, v in
                     (("raw", raw), ("per_line", per_line), ("per_sym", per_sym), ("specificity", spec))}
                rows.append({
                    "iid": iid, "pool": len(pool), "target_in": target in pool,
                    "ranks": o,
                    "target_size_lines": size.get(target), "target_syms": symcount.get(target),
                    "median_size": statistics.median(size.values()),
                    "median_syms": statistics.median(symcount.values()),
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} pool={rows[-1]['pool']} ranks={rows[-1].get('ranks')}",
                      flush=True)

    cov = [r for r in rows if r.get("target_in")]
    summary = {"tasks": len(rows), "covered": len(cov), "orderings": {}}
    for key in ("raw", "per_line", "per_sym", "specificity"):
        vals = [r["ranks"][key] for r in cov if r["ranks"].get(key)]
        summary["orderings"][key] = {
            "hit5": sum(1 for v in vals if v <= TOPK),
            "median_rank": statistics.median(vals) if vals else None,
            "top1": sum(1 for v in vals if v == 1),
        }
    # C1: does raw callee_count track file size?
    sizes = [r["median_size"] for r in cov]
    raws = [r["ranks"]["raw"] for r in cov]
    summary["C1_size_confound"] = {
        "spearman_pool_size_vs_raw_rank": round(spearman([r["pool"] for r in cov], raws), 3),
        "target_is_larger_than_median": sum(
            1 for r in cov if r["target_size_lines"] and r["target_size_lines"] > r["median_size"]),
        "target_has_more_symbols_than_median": sum(
            1 for r in cov if r["target_syms"] and r["target_syms"] > r["median_syms"]),
        "hit5_raw_vs_per_line": {
            "raw": summary["orderings"]["raw"]["hit5"],
            "per_line": summary["orderings"]["per_line"]["hit5"],
            "per_sym": summary["orderings"]["per_sym"]["hit5"],
        },
    }
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
