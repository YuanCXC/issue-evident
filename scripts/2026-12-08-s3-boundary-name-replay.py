"""Resolve a uniquely shown function name to its ID and replay the same Qwen replies."""

from __future__ import annotations

import argparse
import json
import runpy
import shutil
from pathlib import Path


HERE = Path(__file__).resolve()
M = runpy.run_path(str(HERE.with_name("2026-12-08-s3-boundary-admission.py")))
E, X, P, F, R, S = (M[name] for name in ("E", "X", "P", "F", "R", "S"))
STRICT = M["decode_plan"]


def decode(iid, event, packet):
    try:
        answer = json.loads(event.get("text", ""))
    except (TypeError, ValueError):
        return STRICT(iid, event, packet)
    boundary = answer.get("boundaries") if isinstance(answer, dict) else None
    if not isinstance(boundary, list):
        return STRICT(iid, event, packet)
    changes = []
    for n, row in enumerate(boundary[:M["MAX_BOUNDARIES"]]):
        if not isinstance(row, dict):
            continue
        for side in ("caller", "callee"):
            name = row.get(side)
            if not isinstance(name, str) or name.strip() in packet["symbols"]:
                continue
            name = name.strip()
            if not M["IDENTIFIER"].fullmatch(name):
                continue
            matches = {tuple(key): code for code, key in packet["symbols"].items()
                       if key[1] == name or key[1].endswith("." + name)}
            if len(matches) != 1:
                continue
            identity, code = next(iter(matches.items()))
            row[side] = code
            changes.append({"check": n, "side": side, "name": name, "id": code, "identity": identity})
    result = STRICT(iid, event | {"text": R.encode_json(answer)}, packet)
    # A JSON round trip keeps results identical to their JSONL representation.
    result["normalized"] = json.loads(R.encode_json(changes))
    return result


def replay(source, out):
    manifest, rows = M["checked"](source)
    original = X.frozen_rows(source, "plan")
    events = R.read_jsonl(source / "requests.jsonl", "request_id")
    assert original.keys() == rows.keys() and len(events) == len(original)
    references = {name: source / name for name in ("manifest.json", "inputs.jsonl", "inputs-freeze.json", "requests.jsonl")}
    metadata = {"scope": "uniquely shown names only", "model": manifest["model"],
                "script_sha256": P.file_hash(HERE), "original_plan_sha256": P.file_hash(source / "plan.jsonl"),
                "sources": {name: P.file_hash(path) for name, path in references.items()}, "new_plan_requests": 0}
    R.freeze_json(out / "name-replay-freeze.json", metadata)
    for name, path in references.items():
        target = out / name
        if not target.exists():
            shutil.copyfile(path, target)
        assert P.file_hash(target) == metadata["sources"][name]
    (out / "packets").mkdir(exist_ok=True)
    for iid, row in rows.items():
        name = f"{iid}.json.gz"
        target = out / "packets" / name
        if not target.exists():
            shutil.copyfile(source / "packets" / name, target)
        assert P.file_hash(target) == row["packet_sha256"]
    done = R.read_jsonl(out / "plan.jsonl")
    for iid, row in original.items():
        packet = F.read_case(source, iid, rows)
        event = events[row["request_id"]]
        assert event["prompt_sha256"] == rows[iid]["prompt_sha256"] and STRICT(iid, event, packet) == row
        result = decode(iid, event, packet)
        assert result["checks"] == row["checks"] and result["tokens"] == row["tokens"]
        if iid in done:
            assert done[iid] == result
        else:
            S.append(out / "plan.jsonl", result)
    R.freeze_json(out / "plan-freeze.json", {"rows_sha256": P.file_hash(out / "plan.jsonl"), "tasks": len(rows)})
    decoded = X.frozen_rows(out, "plan")
    counts = {"tasks": len(decoded), "proposed": sum(row["requested_boundaries"] for row in decoded.values()),
              "strict_valid": sum(len(row["boundaries"]) for row in original.values()),
              "replay_valid": sum(len(row["boundaries"]) for row in decoded.values()),
              "name_mappings": sum(len(row.get("normalized", ())) for row in decoded.values()),
              "new_plan_requests": 0}
    R.freeze_json(out / "name-replay-summary.json", counts)
    print(json.dumps(counts, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("replay", "compile", "terminal", "score"))
    parser.add_argument("--source", required=True, type=Path)
    args = parser.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    out = args.source / "name-replay"
    if args.stage == "replay":
        replay(args.source, out)
        return
    frozen = P.read_json(out / "name-replay-freeze.json")
    assert frozen["script_sha256"] == P.file_hash(HERE)
    assert frozen["original_plan_sha256"] == P.file_hash(args.source / "plan.jsonl")
    M["compile"].__globals__["decode_plan"] = decode
    M[args.stage](out)


if __name__ == "__main__":
    main()
