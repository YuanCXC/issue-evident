"""Independently audit a stopped 057 gate; no model or source-index calls."""
from __future__ import annotations
import argparse
from collections import Counter
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("action057_audit", ROOT / "scripts/2026-11-19-action-interface.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
m, d = a.m, a.d


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    manifest, gate, completion = [d.load(out / name) for name in ("manifest.json", "gate.json", "completion.json")]
    assert completion["status"] == "gate_failed"
    assert all(d.digest(ROOT / path) == value for path, value in manifest["dependencies"].items())
    assert d.digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    events, starts = m.rows(out / "requests.jsonl"), m.rows(out / "started.jsonl")
    assert len(events) == len({e["request_id"] for e in events})
    assert {e["request_id"] for e in events} == {e["request_id"] for e in starts}
    assert all(e["stage"] == "plan" and e["status"] == "ok" for e in events)
    assert {e["iid"] for e in events} == set(manifest["gate_iids"])
    assert not m.rows(out / "rows.jsonl") and not list((out / "decisions").glob("*.json"))
    lookup = {e["request_id"]: e for e in events}
    counts, details, invalid_total, nonempty = Counter(), [], 0, 0
    for iid in manifest["gate_iids"]:
        prepared = d.load(out / "inputs" / (iid+".json"))
        planned = d.load(out / "planner-replies" / (iid+".json"))
        event = planned["reply"]["event"]
        assert event == lookup[event["request_id"]]
        assert event["prompt_sha256"] == prepared["prompt_sha256"] == sha256(prepared["prompt"].encode()).hexdigest()
        assert d.digest(a.PRIOR / "inputs" / (iid+".json")) == prepared["source_056_input_sha256"]
        seeds = set(prepared["online"]["seeds"])
        allowed = {"READ::"+action["path"]: action["path"] for action in prepared["actions"]}
        assert not seeds & set(allowed.values())
        values = json.loads(event["text"])["read_keys"]
        assert isinstance(values, list) and len(values) <= 3
        selected, seen, items, invalid = [], set(), [], 0
        for value in values:
            path = value[6:] if isinstance(value, str) and value.startswith("READ::") else value
            if isinstance(value, str) and value in allowed and value not in seen:
                category = "valid"
                selected.append(allowed[value]); seen.add(value)
            else:
                invalid += 1
                category = "initial_file" if isinstance(path, str) and path in seeds else "other_invalid"
            counts[category] += 1
            items.append({"key": value, "category": category})
        assert selected == planned["directed"] and invalid == planned["audit"]["invalid"]
        assert not planned["error"] and not planned["query_error"]
        invalid_total += invalid
        nonempty += bool(selected)
        details.append({"iid": iid, "proposals": items, "executed_directed_selection": selected})
    assert gate["invalid"] == invalid_total and gate["nonempty"] == nonempty and gate["failures"] == 0
    assert gate["status"] == "FAIL" and (invalid_total > manifest["gate"]["invalid_max"] or nonempty < manifest["gate"]["nonempty_min"])
    tokens = sum((e.get("prompt_tokens") or 0)+(e.get("completion_tokens") or 0) for e in events)
    assert tokens == completion["known_tokens"] and len(events) == completion["actual_requests"]
    result = {"audit_status": "PASS", "experiment_status": "gate_failed", "api_calls_added_by_audit": 0,
              "gate_tasks": len(details), "proposal_categories": dict(counts), "nonempty_valid_tasks": nonempty,
              "actual_requests": len(events), "known_tokens": tokens,
              "unknown_usage_requests": sum(e.get("prompt_tokens") is None for e in events),
              "main_comparison_tasks": 0, "details": details}
    m.save(out / "gate-verification.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
