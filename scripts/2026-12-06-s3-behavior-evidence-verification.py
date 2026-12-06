"""Verify 194 candidate definitions against 190 and recompile affected cases."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import shutil
import sqlite3
import time
import warnings
from hashlib import sha256
from itertools import chain
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "behavior_evidence", ROOT / "scripts/2026-12-06-s3-behavior-evidence-planning.py"
)
J = importlib.util.module_from_spec(spec)
spec.loader.exec_module(J)
R189, S190, S125, S163 = J.R189, J.S190, J.S125, J.S163
RAM_MIB = 650


def packet_path(run, iid):
    return run / "packets" / f"{iid}.json.gz"


def read_tail(path):
    # The prepared run may still be appending its next row.
    data = path.read_bytes().rsplit(b"\n", 1)[0]
    return [json.loads(line) for line in data.splitlines()]


def starts(packet):
    count = len(packet["bound"])
    result = {tuple(card["key"]): card["ranges"][0][0] for card in packet["library"][:count]}
    assert len(result) == count and result.keys() == set(map(tuple, packet["bound"]))
    return result


def corrected_spans(db, local, changes):
    fixes = {}
    sources = S163.sources_for(db, local["snapshot_id"], sorted({key[0] for key in changes}))
    nodes = {path: list(chain.from_iterable(R189.definitions(text).values())) for path, text in sources.items()}
    for key, lo in changes.items():
        path, name = key
        leaf = name.rsplit(".", 1)[-1]
        matches = [fn for fn in nodes[path] if fn.name == leaf and fn.lineno == lo]
        assert len(matches) == 1, key
        fixes[key] = lo, matches[0].end_lineno
    return fixes


def verify(raw, out):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    originals = R189.read_jsonl(R189.SOURCES["base"])
    ranks = R189.read_jsonl(R189.SOURCES["rank"])
    routes = R189.read_jsonl(R189.SOURCES["routes"])
    with S190.HISTORY.open(encoding="utf-8") as stream:
        history = {r["iid"]: r for line in stream if (r := json.loads(line))["stage"] == "B" and r["status"] == "ok"}
    first = json.loads((raw / "reuse-audit.json").read_text(encoding="utf-8"))
    repair = json.loads((raw / "binding-repair.json").read_text(encoding="utf-8"))
    with (raw / "rows.jsonl").open("rb") as stream:
        prefix = stream.read(repair["prefix_bytes"])
    assert sha256(prefix).hexdigest() == first["prefix_sha256"] == repair["prefix_sha256"]
    audited = {json.loads(line)["iid"] for line in prefix.splitlines()}
    assert len(audited) == first["tasks"] == repair["reused_rows"]
    amendments = {iid: {} for iid in audited}
    for diff in first["discrepancies"]:
        amendments[diff["iid"]][tuple(diff["key"])] = diff["frozen_start"]
    R189.freeze_json(out / "manifest.json", {
        "experiment": J.EXPERIMENT, "raw_run": raw.name, "tasks": len(originals),
        "raw_manifest_sha256": sha256((raw / "manifest.json").read_bytes()).hexdigest(),
        "binding_repair_sha256": sha256((raw / "binding-repair.json").read_bytes()).hexdigest(),
        "earlier_audit_sha256": sha256((raw / "reuse-audit.json").read_bytes()).hexdigest(),
        "verifier_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "compiler_sha256": sha256(Path(J.__file__).read_bytes()).hexdigest(),
        "model_requests": 0, "issue_executions": 0,
    })
    destination = out / "rows.jsonl"
    done = R189.read_jsonl(destination)
    assert done.keys() <= originals.keys()
    for iid, row in done.items():
        assert sha256(packet_path(out, iid).read_bytes()).hexdigest() == row["packet_sha256"]
    pending = [row for row in read_tail(raw / "rows.jsonl") if row["iid"] not in done]
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    began = time.monotonic()
    peak = J.memguard.rss_mb()
    with J.closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, row in enumerate(pending, len(done) + 1):
            iid = row["iid"]
            old_packet = packet_path(raw, iid)
            assert sha256(old_packet.read_bytes()).hexdigest() == row["packet_sha256"]
            packet = J.read_packet(old_packet)
            retained = starts(packet)
            expected = retained | amendments.get(iid, {})
            local = None
            if iid not in audited:
                local = R189.read_packet("local", iid)
                raw_keys, _, hints = R189.catalogue(iid, originals[iid], ranks[iid], routes[iid], local)
                reference, _, _ = S190.read_cards(
                    db, local["snapshot_id"], raw_keys, hints, originals[iid]["cand"]["B"], "indexed"
                )
                assert reference.keys() == retained.keys(), iid
                expected = {key: value[0] for key, value in reference.items()}
                del reference
            changes = {key: lo for key, lo in expected.items() if lo != retained[key]}
            target = packet_path(out, iid)
            if changes:
                local = local or R189.read_packet("local", iid)
                overrides = corrected_spans(db, local, changes)
                replacement = J.compile_case(db, iid, local, originals[iid]["cand"]["B"], history[iid],
                                             {"bound": packet["bound"]}, ranks[iid], meter, overrides)
                assert starts(replacement) == expected, (iid, changes)
                R189.write_packet(target, replacement)
                row = row | {"options": len(replacement["options"]), "plans": len(replacement["plans"]),
                             "plan_input": replacement["plan_input"], "unknown": replacement["unknown"],
                             "terminal_cap": replacement["terminal_cap"]}
                del replacement
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old_packet, target)
                assert sha256(target.read_bytes()).hexdigest() == row["packet_sha256"]
            S125.append(destination, row | {
                "raw_packet_sha256": row["packet_sha256"],
                "packet_sha256": sha256(target.read_bytes()).hexdigest(),
                "rebound": [[*key, retained[key], value] for key, value in changes.items()],
            })
            if changes:
                print(f"recompiled {iid} corrected_bindings={len(changes)}", flush=True)
            del packet, local
            gc.collect()
            rss = J.memguard.check(RAM_MIB, iid)
            peak = max(rss, peak)
            if n % 20 == 0 or n == len(done) + len(pending):
                print(f"verified {n}/299 rss={rss:.0f} MiB peak={peak:.0f} MiB "
                      f"cache={len(S125.P0.Pool._cache)} elapsed={time.monotonic()-began:.1f}s", flush=True)
    rows = R189.read_jsonl(destination)
    if rows.keys() == originals.keys():
        original_freeze = json.loads((raw / "freeze.json").read_text(encoding="utf-8"))
        assert sha256((raw / "rows.jsonl").read_bytes()).hexdigest() == original_freeze["rows_sha256"]
        R189.freeze_json(out / "freeze.json", {
            "tasks": len(rows), "rows_sha256": sha256(destination.read_bytes()).hexdigest(),
            "raw_rows_sha256": original_freeze["rows_sha256"],
            "recompiled": sorted(iid for iid, row in rows.items() if row["rebound"]),
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    J.memguard.watch(RAM_MIB)
    verify(args.raw, args.out)


if __name__ == "__main__":
    main()
