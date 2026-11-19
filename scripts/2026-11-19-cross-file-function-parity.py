"""Check source-derived 054 function ranking against Pool; never read gold."""
from __future__ import annotations
from contextlib import closing
import gc
import importlib.util
from pathlib import Path
import sqlite3
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("search054parity", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
from pool import Pool, issue_terms


def main():
    m.coverage.memguard.watch(2400)
    out = m.BASE / "20261119-function-parity"
    out.mkdir(parents=True, exist_ok=True)
    issues = {r["instance_id"]: r for r in m.rows(m.coverage.PATHS.issues_jsonl)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in m.rows(m.coverage.PATHS.derived_snapshot_map)}
    iids = ("psf__requests-1963", "django__django-11964", "sympy__sympy-15308")
    done = {r["iid"]: r for r in m.rows(out / "rows.jsonl")}
    cache_path = out / "derived-cache.sqlite3"
    begin = time.monotonic()
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as connection, closing(sqlite3.connect(cache_path)) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for iid in iids:
            if iid in done:
                continue
            index = m.Index(connection, cache, snapshots[iid])
            terms, _ = issue_terms(iid)
            rebuilt = index.function_rank(terms)
            index.close()
            del index
            gc.collect()
            pool = Pool(iid)
            try:
                pool.build(terms)
                reference = [(f["path"], f["qname"]) for f in pool.functions if not m.coverage._is_test_path(f["path"])][:400]
                exact = rebuilt == reference
                # Rounded floating point sums may only permute numerical ties.
                mismatches = sum(a != b for a, b in zip(rebuilt, reference)) + abs(len(rebuilt) - len(reference))
                assert exact, (iid, "function ranking differs", mismatches,
                               [(a, b) for a, b in zip(rebuilt, reference) if a != b][:3])
                row = {"iid": iid, "top400_exact": exact, "count": len(rebuilt),
                       "reconstructed": rebuilt, "reference": reference,
                       "rss_mb": round(m.coverage.memguard.rss_mb(), 1)}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
            finally:
                pool.close()
                del pool
                Pool._cache.clear()
                gc.collect()
            print(f"PASS {iid} top400 exact; rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(Pool._cache)}", flush=True)
    m.save(out / "summary.json", {"tasks": len(done), "all_exact": all(r["top400_exact"] for r in done.values()),
                                 "gold_read": False, "elapsed_s": round(time.monotonic()-begin, 3)})
    assert cache_path.resolve().parent == out.resolve()
    cache_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
