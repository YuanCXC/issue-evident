"""Read-only review of 074 paired scores, output validity and actual API costs."""
from collections import Counter
from hashlib import sha256
import importlib.util
import json
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
OUT = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-review"


def read(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]


def sign(wins, losses):
    n = wins + losses
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2 ** n) if n else 1.0


def main():
    spec = importlib.util.spec_from_file_location("review074", ROOT / "scripts/2026-11-20-candidate-evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = read(SOURCE / "rows.jsonl")
    events = read(SOURCE / "requests.jsonl")
    starts = read(SOURCE / "started.jsonl")
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    assert len(rows) == len({r["iid"] for r in rows}) == 42
    assert len(events) == len({e["request_id"] for e in events}) == 84
    assert {e["request_id"] for e in events} == {e["request_id"] for e in starts}
    assert all(e["status"] == "ok" for e in events)
    ledger = {(e["iid"], e["stage"]): e for e in events}
    assert len(ledger) == 84
    details, costs = [], {}
    for arm in ("paths", "evidence"):
        es = [e for e in events if e["stage"] == arm]
        assert len(es) == 42
        prompt = sum(e["prompt_tokens"] for e in es)
        completion = sum(e["completion_tokens"] for e in es)
        costs[arm] = {"requests": len(es), "prompt_tokens": prompt,
                      "completion_tokens": completion, "total_tokens": prompt + completion}
    for row in rows:
        iid = row["iid"]
        input_path = SOURCE / "inputs" / (iid + ".json")
        assert sha256(input_path.read_bytes()).hexdigest() == manifest["input_hashes"][iid]
        record = json.loads(input_path.read_text(encoding="utf-8"))
        paths = [c["path"] for c in record["candidates"]]
        assert len(paths) == len(set(paths)) == 50
        target = set(record["gold_targets"])
        assert target == set(row["gold_targets"])
        detail = {"iid": iid, "ceiling_hit": bool(target & set(paths)),
                  "s1_hit": bool(target & set(paths[:5])), "arms": {}}
        for arm in ("paths", "evidence"):
            e = ledger[iid, arm]
            assert e["prompt_sha256"] == sha256(record["prompts"][arm].encode()).hexdigest()
            picks, audit = module.validate_pick(module.base.json_object(e["text"]), set(paths))
            assert picks == row["arms"][arm]["picks"]
            assert audit == row["arms"][arm]["audit"]
            assert set(row["arms"][arm]["hit"]) == target & set(picks)
            detail["arms"][arm] = {"hit": bool(target & set(picks)),
                                    "valid_picks": len(picks), "invalid_paths": len(audit["invalid"])}
        details.append(detail)
    arms = {}
    for arm in ("paths", "evidence"):
        wins = sum(d["arms"][arm]["hit"] and not d["s1_hit"] for d in details)
        losses = sum(d["s1_hit"] and not d["arms"][arm]["hit"] for d in details)
        arms[arm] = {"hits": sum(d["arms"][arm]["hit"] for d in details),
                     "vs_s1": {"wins": wins, "losses": losses, "ties": 42 - wins - losses,
                               "two_sided_exact_p": sign(wins, losses)},
                     "valid_picks": sum(d["arms"][arm]["valid_picks"] for d in details),
                     "invalid_paths": sum(d["arms"][arm]["invalid_paths"] for d in details),
                     **costs[arm]}
    summary = {"status": "PASS", "tasks": 42, "actual_model_calls_by_review": 0,
               "candidate_ceiling": sum(d["ceiling_hit"] for d in details),
               "s1_at5": sum(d["s1_hit"] for d in details), "arms": arms,
               "finish_reasons": dict(Counter(e.get("finish_reason") for e in events)),
               "actual_total_tokens": sum(v["total_tokens"] for v in costs.values()),
               "evidence_to_paths_token_ratio": costs["evidence"]["total_tokens"] / costs["paths"]["total_tokens"],
               "limitations": ["Development cohort selected for S1 misses; no independent validation.",
                               "Beyond-prefix hits exclude literal first-five copying, not all order effects.",
                               "The cause of the skeleton arm's lower score has not been isolated."]}
    OUT.mkdir(parents=True, exist_ok=True)
    for name, value in (("summary.json", summary), ("rows.jsonl", details)):
        path = OUT / name
        if path.exists():
            assert (read(path) if name.endswith("jsonl") else json.loads(path.read_text(encoding="utf-8"))) == value
        elif name.endswith("jsonl"):
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in value), encoding="utf-8")
        else:
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
