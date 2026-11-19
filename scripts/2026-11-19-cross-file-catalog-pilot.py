"""054 follow-up: one Qwen call may select any file in the full path catalog."""
from __future__ import annotations
from contextlib import closing
from datetime import datetime, timezone
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("catalog_pilot054", ROOT / "scripts/2026-11-19-cross-file-catalog.py")
catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catalog)
m = catalog.m


def main():
    m.coverage.memguard.watch(2400)
    out = m.BASE / "20261119-full-catalog-qwen12"
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    originals, _, snapshots, _ = m.corpus()
    previous = m.BASE / "20261119-clean-qwen-pilot"
    prior_manifest = json.loads((previous / "manifest.json").read_text(encoding="utf-8"))
    iids = prior_manifest["groups"]["miss12"]
    manifest = {"experiment": m.EXPERIMENT, "arm": "full_catalog", "model": m.MODEL, "iids": iids,
                "status": "Follow-up development diagnostic; not independent confirmation",
                "scope": "Full repository paths, 64/32/16/0 selective details; initial fine IDs preserved",
                "input_cap": 22000, "max_output": 1536, "request_timeout_s": 240,
                "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "catalog_script_sha256": sha256((ROOT / "scripts/2026-11-19-cross-file-catalog.py").read_bytes()).hexdigest(),
                "transport_script_sha256": sha256((ROOT / "scripts/2026-11-19-cross-file-search.py").read_bytes()).hexdigest()}
    if (out / "manifest.json").exists():
        assert json.loads((out / "manifest.json").read_text(encoding="utf-8")) == manifest
    else:
        m.save(out / "manifest.json", manifest)
    done = {r["iid"]: r for r in m.rows(out / "rows.jsonl")}
    client = m.Client(out)
    begin = time.monotonic()
    peak = m.coverage.memguard.rss_mb()
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as connection:
        for number, iid in enumerate(iids, 1):
            if iid in done:
                continue
            online = json.loads((m.BASE / "20261119-clean-offline299/inputs" / (iid + ".json")).read_text(encoding="utf-8"))
            paths = [p for (p,) in connection.execute(
                "SELECT m.path FROM snapshot_file_memberships m JOIN file_versions f USING(file_version_id) "
                "WHERE m.snapshot_id=? AND f.status='materialized_searchable' AND m.path LIKE '%.py' "
                "AND json_type(f.payload_json,'$.content')='text' ORDER BY m.path", (snapshots[iid],))
                     if not m.coverage._is_test_path(p)]
            # Preserve fine candidate IDs 1..64, rather than changing their order.
            fine = [c["path"] for c in online["cards"]]
            paths = m.unique(fine + paths)
            for fine_count in (64, 32, 16, 0):
                prompt = catalog.prompt(online, paths, fine_count, aligned_instruction=True)
                if m.estimate(prompt) <= 22000:
                    break
            assert m.estimate(prompt) <= 22000
            m.save(out / "inputs" / (iid + ".json"), {"prompt": prompt, "id_paths": paths,
                                                       "details": fine_count, "estimate": m.estimate(prompt)})
            started = time.monotonic()
            error = None
            invalid = 0
            prior_time = sum(e["latency_s"] for e in client.events if e["iid"] == iid)
            try:
                parsed = client.request(iid, "catalog_select", prompt)
                ranking, invalid = m.selection(parsed, [{"path": p} for p in paths])
                invalid += sum(p in online["seeds"] for p in ranking)
                ranking = [p for p in ranking if p not in online["seeds"]]
            except (RuntimeError, ValueError) as exc:
                ranking, error = [], str(exc)
                if client.events and client.events[-1].get("http") in (401, 402, 403, 404):
                    raise
            # Labels are used here only, after the complete model decision.
            targets = set(originals[iid]["gold_files"]) - set(online["seeds"])
            row = {"iid": iid, "ranking": ranking, "metrics": m.score(ranking, originals[iid]),
                   "candidate_files": len(paths), "details": fine_count, "estimate": m.estimate(prompt),
                   "invalid_ids": invalid, "error": error,
                   "decision_s": round(time.monotonic()-started+prior_time, 3),
                   "outside_fine_selected": [p for p in ranking if p not in fine],
                   "outside_fine_gold_at5": sorted((targets - set(fine)) & set(ranking[:5]))}
            m.append(out / "rows.jsonl", row)
            done[iid] = row
            peak = max(peak, m.coverage.memguard.rss_mb())
            gc.collect()
            m.coverage.memguard.check(2400, iid)
            print(f"{number}/{len(iids)} {iid} files={row['metrics']['5']['files']} "
                  f"rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)} "
                  f"elapsed={time.monotonic()-begin:.1f}s", flush=True)
    client.close()
    records = [done[iid] for iid in iids]
    events = m.rows(out / "requests.jsonl")
    summary = {"tasks": len(records), "model": m.MODEL, "requests": len(events),
               "at": {str(k): {key: sum(r["metrics"][str(k)][key] for r in records)
                               for key in ("files", "functions", "added")} for k in m.KS},
               "known_prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in events),
               "known_completion_tokens": sum(e.get("completion_tokens") or 0 for e in events),
               "unknown_usage_requests": sum(e["status"] == "outcome_unknown" for e in events),
               "errors": [{"iid": r["iid"], "error": r["error"]} for r in records if r["error"]],
               "outside_fine_gold_at5": [{"iid": r["iid"], "files": r["outside_fine_gold_at5"]}
                                         for r in records if r["outside_fine_gold_at5"]],
               "decision_s": round(sum(r["decision_s"] for r in records), 3),
               "wall_s": round(time.monotonic()-begin, 3), "sampled_peak_rss_mb": round(peak, 1)}
    m.save(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
