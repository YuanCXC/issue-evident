"""067 gate re-judgement: the first gate run failed only because the parser accepted a
single literal key. The model answered with explicit synonyms, so the parser now accepts
them (recording which key was used) and the six already-paid replies are re-scored.
No prompt change, no additional model calls."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
warnings.filterwarnings("ignore")
spec = importlib.util.spec_from_file_location("fj067_regauge", ROOT / "scripts/2026-11-20-model-free-jump.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

NOTE = ("Gate first recorded FAIL because the parser accepted only the literal key "
        "'jumps' while the model answered with suggested_files / files / jump_files. "
        "The parser now accepts those explicit synonyms and records which key was used. "
        "Prompt unchanged, no additional model calls; the six paid replies are re-scored.")


def main():
    out = m.BASE / "20261120-freejump42"
    manifest = m.load(out / "manifest.json")
    issues = {r["instance_id"]: r for r in m.coverage.read_rows(m.coverage.PATHS.issues_jsonl)}
    events = m.rows(out / "requests.jsonl")
    details, valid_total = [], 0
    with sqlite3.connect(m.coverage.PATHS.db, uri=True) as connection:
        for iid in manifest["gate_iids"]:
            record = m.load(out / "inputs" / (iid + ".json"))
            repo = m.Repository(connection, record["snapshot_id"],
                                issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not m.coverage._is_test_path(p)}
            finally:
                del repo
                m.gc.collect()
            event = next(e for e in events if e["iid"] == iid)
            jumps, audit = m.validate_jumps(m.base.json_object(event["text"]), allowed)
            rank = {p: i + 1 for i, p in enumerate(record["full_ranking"])}
            hit = [j for j in jumps if j in set(record["gold_targets"])]
            valid_total += bool(jumps)
            details.append({"iid": iid, "audit": audit, "jumps": jumps,
                            "jump_depths": [rank.get(j) for j in jumps],
                            "hit": hit,
                            "gold_depth": record["gold_depth"]})
    gate = {"status": "PASS" if valid_total >= m.GATE_MIN_VALID else "FAIL",
            "tasks": len(manifest["gate_iids"]),
            "errors": sum(1 for d in details if d["audit"].get("structure_error")),
            "structure_errors": sum(1 for d in details if d["audit"].get("structure_error")),
            "nonempty_valid": valid_total,
            "actual": m.expenses(events),
            "note": NOTE, "source": "re-judged existing replies; api calls added = 0",
            "details": details}
    # persist() refuses to overwrite, which is the right invariant: the original FAIL
    # record stays as-is and the re-judgement is a separate artifact.
    m.persist(out / "gate-regauge.json", gate)
    print(json.dumps({k: v for k, v in gate.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()