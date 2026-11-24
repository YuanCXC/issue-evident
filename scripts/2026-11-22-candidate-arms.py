"""098: three-arm candidate-table comparison. A reuses 074, B and C are new.

Protocol: experiments/098-candidate-arms/README.md, design section 4.34 / 4.34.1.

The stage definition under test: ten already-read files plus their directed import
relations propose a fixed 50-file candidate table, and the model picks five. Imports find,
S1 orders, the model selects.

  A  074's frozen candidate list, S1 ranks 11-60, order untouched. Replies reused from
     074's paths arm - same iid, same system prompt, same user prompt, same model.
  B  directed import replacement: up to 10 files from the 096 forward-import pool that are
     not among the ten seeds and not already in A, ordered by the frozen S1 rank, replacing
     the last N entries of A.
  C  equal-count continuation: the same N replaced, filled from S1 rank 61 onward.

B and C always share A's first 40 entries, so the arms differ only in the tail. The 074-A
paths prompt is reused verbatim, including "position is a weak prior, not evidence",
because all three arms present candidates in the frozen S1 order.

Modes:
  estimate  build the frozen prompts, report exact token cost, call nothing
  gate      6 tasks, both new arms must return legal five-picks
  run       all 42 tasks, B and C interleaved per task
  verify    recompute the scoreboard from stored replies
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import statistics
import sys
import time
import warnings
from pathlib import Path

import openai

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

d_spec = importlib.util.spec_from_file_location("dual098", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m

coverage_spec = importlib.util.spec_from_file_location(
    "cov098", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(coverage_spec)
coverage_spec.loader.exec_module(coverage)
memguard = coverage.memguard

RUN074 = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
PRECHECK = ROOT / "runs/s2-recovery/097-candidate-replacement/20261122-precheck42/rows.jsonl"
EXPERIMENT = "098-candidate-arms"
BASE = ROOT / "runs" / EXPERIMENT
PROTOCOL = ROOT / "experiments" / EXPERIMENT / "README.md"

ARMS = ("B", "C")
PICKS = 5
GATE_TASKS = 6
GATE_MIN_VALID = 4
INPUT_CAP = 22000
PROTOCOL_KEYS = ("pick",)
PROBE_WAIT_S = 60
MAX_WAIT_S = 3600
SLOTS = 50

HEADER = (
    "You are looking at a fixed list of 50 candidate files from a Python repository. "
    "These candidates are what a retrieval stage proposed next; the issue is unresolved.\n"
    "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
    "Use the exact path strings from the candidate list.\n"
    "Candidates are given in ranking order; position is a weak prior, not evidence.\n"
    "Reply with one JSON object only: {\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def persist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prompt_for(issue, paths):
    """Byte-identical to 074's paths prompt construction."""
    payload = json.dumps({"issue": issue, "candidates": paths},
                         ensure_ascii=False, separators=(", ", ": "))
    return HEADER + payload


def validate_pick(parsed, allowed):
    picks, audit = [], {"structure_error": False, "invalid": [], "missing_key": False}
    if not isinstance(parsed, dict):
        audit["structure_error"] = True
        return picks, audit
    raw = None
    for key in PROTOCOL_KEYS:
        if key in parsed:
            raw = parsed[key]
            break
    if raw is None:
        audit["structure_error"] = True
        audit["missing_key"] = True
        return picks, audit
    if not isinstance(raw, list):
        audit["structure_error"] = True
        return picks, audit
    seen = set()
    for item in raw[:PICKS]:
        path = item.get("path") if isinstance(item, dict) else item
        if not isinstance(path, str) or not path.strip():
            audit["invalid"].append(str(item)[:80])
            continue
        path = path.strip()
        if path not in allowed:
            audit["invalid"].append(path)
            continue
        if path in seen:
            continue
        seen.add(path)
        picks.append(path)
    return picks, audit


def endpoint_ready():
    """Probe readiness before spending a slot.

    The transport is single-shot per (iid, stage): a 429 is terminal and the slot is gone
    for good, so sending into a throttled account destroys real budget. A 2-token request
    is refused exactly like a full one, which makes it a free readiness probe.
    """
    env = base.load_env()
    probe = openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"],
                          max_retries=0, timeout=60)
    try:
        probe.chat.completions.create(model=env.get("LLM_MODEL", "Qwen/Qwen3-8B"),
                                      messages=[{"role": "user", "content": "ok"}],
                                      max_tokens=2, temperature=0.1)
        return True
    except Exception:
        return False
    finally:
        probe.close()


def prepare(out):
    """Build A / B / C candidate lists and the frozen prompts, plus the reuse map for A."""
    pre = {r["iid"]: r for r in coverage.read_rows(PRECHECK)}
    rows = []
    hashes = {}
    reuse = {}
    events074 = [e for e in coverage.read_rows(RUN074 / "requests.jsonl")
                 if e["stage"] == "paths" and e["status"] == "ok"]
    by_iid = {e["iid"]: e for e in events074}
    for iid in sorted(pre):
        record = json.loads((RUN074 / "inputs" / f"{iid}.json").read_text(encoding="utf-8"))
        a_paths = [c["path"] for c in record["candidates"]]
        row = pre[iid]
        b_paths = a_paths[:SLOTS - row["replace_count"]] + row["b_new"][:row["replace_count"]]
        c_paths = a_paths[:SLOTS - row["replace_count"]] + row["c_new"][:row["replace_count"]]
        assert len(b_paths) == SLOTS and len(c_paths) == SLOTS
        assert len(set(b_paths)) == SLOTS and len(set(c_paths)) == SLOTS
        assert b_paths[:40] == a_paths[:40] == c_paths[:40]

        prompts = {"A": record["prompts"]["paths"],
                   "B": prompt_for(record["issue"], b_paths),
                   "C": prompt_for(record["issue"], c_paths)}
        # A must reproduce 074 byte for byte, otherwise the reuse claim is false
        assert prompts["A"] == HEADER + json.dumps(
            {"issue": record["issue"], "candidates": a_paths},
            ensure_ascii=False, separators=(", ", ": "))
        event = by_iid.get(iid)
        if event is None:
            raise RuntimeError(f"no reusable 074 paths reply for {iid}")
        if event["prompt_sha256"] != hashlib.sha256(prompts["A"].encode()).hexdigest():
            raise RuntimeError(f"074 prompt hash mismatch for {iid}")
        reuse[iid] = {"request_id": event["request_id"],
                      "prompt_sha256": event["prompt_sha256"],
                      "prompt_tokens": event.get("prompt_tokens"),
                      "completion_tokens": event.get("completion_tokens")}

        entry = {"iid": iid, "issue": record["issue"],
                 "candidates": {"A": a_paths, "B": b_paths, "C": c_paths},
                 "prompts": prompts, "replace_count": row["replace_count"],
                 "b_new": row["b_new"], "c_new": row["c_new"],
                 "displaced": row["displaced"],
                 "gold_targets": record["gold_targets"]}
        persist(out / "inputs" / f"{iid}.json", entry)
        hashes[iid] = digest(out / "inputs" / f"{iid}.json")
        rows.append(entry)

    manifest = {"experiment": EXPERIMENT, "protocol_sha256": digest(PROTOCOL),
                "tasks": len(rows), "input_hashes": hashes, "arms": list(ARMS),
                "reuse_074_paths": reuse,
                "gate_iids": [r["iid"] for r in rows[:GATE_TASKS]]}
    persist(out / "manifest.json", manifest)
    costs = {}
    for arm in ("B", "C"):
        vals = [base.estimate(r["prompts"][arm]) for r in rows]
        costs[arm] = {"estimate_median": statistics.median(vals),
                      "estimate_max": max(vals), "estimate_total": sum(vals),
                      "over_cap": sum(1 for v in vals if v > INPUT_CAP)}
    summary = {"tasks": len(rows), "cost": costs,
               "reuse_a": {"tasks": len(reuse),
                           "prompt_tokens_total": sum(v["prompt_tokens"] or 0
                                                      for v in reuse.values()),
                           "completion_tokens_total": sum(v["completion_tokens"] or 0
                                                          for v in reuse.values())},
               "new_requests": len(rows) * len(ARMS)}
    persist(out / "prepare.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def run_prompt(client, out, iid, arm, prompt, allowed):
    """Send one prompt, persist the validated picks. Reuse a stored ok reply if present."""
    checkpoint = out / "replies" / f"{iid}.{arm}.json"
    if checkpoint.exists():
        return json.loads(checkpoint.read_text(encoding="utf-8"))
    ready_at = None
    waited = 0
    while not endpoint_ready():
        if waited >= MAX_WAIT_S:
            raise RuntimeError(f"endpoint still throttled after {waited}s")
        time.sleep(PROBE_WAIT_S)
        waited += PROBE_WAIT_S
        print(f"  throttled, waited {waited}s", flush=True)
    ready_at = waited
    try:
        parsed = client.request(iid, arm, prompt)
        error = None
    except Exception as exc:
        return {"picks": [], "audit": {"structure_error": True, "invalid": [],
                                       "missing_key": False},
                "error": str(exc), "probe_wait_s": ready_at}
    picks, audit = validate_pick(parsed, allowed)
    value = {"picks": picks, "audit": audit, "error": error, "probe_wait_s": ready_at}
    persist(checkpoint, value)
    return value


def scoreboard(rows_inputs, replies):
    out = {"tasks": len(rows_inputs), "arms": {}, "paired": {}}
    hits = {arm: {} for arm in ("A", "B", "C")}
    for entry in rows_inputs:
        iid = entry["iid"]
        target = set(entry["gold_targets"])
        for arm in hits:
            if arm == "A":
                cands = set(entry["candidates"]["A"])
                value = replies["A"].get(iid) or {}
                picks = value.get("picks") or []
            else:
                cands = set(entry["candidates"][arm])
                value = replies[arm].get(iid) or {}
                picks = value.get("picks") or []
            hit = [p for p in picks if p in target]
            hits[arm][iid] = bool(hit)
            out.setdefault("detail", []).append({
                "iid": iid, "arm": arm, "hit": bool(hit), "picks": picks,
                "target_in_candidates": bool(target & cands),
                "error": value.get("error"),
                "structure_error": (value.get("audit") or {}).get("structure_error"),
                "invalid": (value.get("audit") or {}).get("invalid"),
            })
    for arm in ("A", "B", "C"):
        out["arms"][arm] = {"hit": sum(1 for v in hits[arm].values() if v)}
    for x, y in (("B", "A"), ("B", "C"), ("C", "A")):
        w = sum(1 for iid in hits[x] if hits[x][iid] and not hits[y][iid])
        l = sum(1 for iid in hits[x] if not hits[x][iid] and hits[y][iid])
        t = sum(1 for iid in hits[x] if hits[x][iid] == hits[y][iid])
        out["paired"][f"{x}_vs_{y}"] = {"wins": w, "losses": l, "ties": t,
                                        "net": w - l}
    return out


def binom_two_sided(wins, losses):
    """Exact two-sided sign test on discordant pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    from math import comb
    k = min(wins, losses)
    tail = sum(comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("estimate", "prepare", "gate", "run", "verify"))
    ap.add_argument("--run-id", default="20261122-arms42")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    memguard.watch(2400)
    out = BASE / args.run_id
    if args.mode in ("estimate", "prepare"):
        prepare(out)
        if args.mode == "estimate":
            print("\n=== estimate only, no API call made ===")
        return

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert digest(PROTOCOL) == manifest["protocol_sha256"], "protocol changed after freeze"
    for iid, h in manifest["input_hashes"].items():
        assert digest(out / "inputs" / f"{iid}.json") == h, f"input changed: {iid}"

    inputs = [json.loads((out / "inputs" / p.name).read_text(encoding="utf-8"))
              for p in sorted((out / "inputs").iterdir())]
    if args.limit:
        inputs = inputs[:args.limit]

    if args.mode == "verify":
        replies = {"A": {}, "B": {}, "C": {}}
        rows074 = {r["iid"]: r for r in coverage.read_rows(RUN074 / "rows.jsonl")}
        for iid, r in rows074.items():
            arm = r["arms"]["paths"]
            replies["A"][iid] = {"picks": arm["picks"], "audit": arm["audit"],
                                 "error": arm.get("error")}
        for p in (out / "replies").iterdir():
            iid, arm, _ = p.name.split(".")
            replies[arm][iid] = json.loads(p.read_text(encoding="utf-8"))
        board = scoreboard(inputs, replies)
        summary = {"board": {k: v for k, v in board.items() if k != "detail"},
                   "p_values": {k: binom_two_sided(v["wins"], v["losses"])
                                for k, v in board["paired"].items()},
                   "events": sum(1 for _ in coverage.read_rows(out / "requests.jsonl"))
                   if (out / "requests.jsonl").exists() else 0}
        tokens = [e for e in coverage.read_rows(out / "requests.jsonl")] \
            if (out / "requests.jsonl").exists() else []
        summary["actual"] = {
            "requests": len(tokens),
            "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in tokens),
            "completion_tokens": sum(e.get("completion_tokens") or 0 for e in tokens),
            "ok": sum(1 for e in tokens if e["status"] == "ok"),
            "statuses": {},
        }
        for e in tokens:
            summary["actual"]["statuses"][e["status"]] = \
                summary["actual"]["statuses"].get(e["status"], 0) + 1
        persist(out / "summary.json", summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return

    targets = manifest["gate_iids"] if args.mode == "gate" else [r["iid"] for r in inputs]
    client = base.Client(out)
    try:
        results = {arm: [] for arm in ARMS}
        for n, iid in enumerate(targets, 1):
            entry = json.loads((out / "inputs" / f"{iid}.json").read_text(encoding="utf-8"))
            for arm in ARMS:
                allowed = set(entry["candidates"][arm])
                value = run_prompt(client, out, iid, arm, entry["prompts"][arm], allowed)
                results[arm].append(value)
                print(f"  {n}/{len(targets)} {iid} {arm} picks={len(value['picks'])} "
                      f"error={bool(value.get('error'))}", flush=True)
        if args.mode == "gate":
            gate = {"status": "PASS", "tasks": len(targets), "arms": {}}
            for arm in ARMS:
                rows_ = results[arm]
                valid = sum(1 for r in rows_ if len(r["picks"]) >= 1)
                throttled = sum(1 for r in rows_ if "rate_limited" in (r.get("error") or ""))
                defects = sum(1 for r in rows_
                              if r.get("error") and "rate_limited" not in r["error"])
                structures = sum(1 for r in rows_
                                 if (r.get("audit") or {}).get("structure_error")
                                 and "rate_limited" not in (r.get("error") or ""))
                gate["arms"][arm] = {"valid": valid, "throttled": throttled,
                                     "defects": defects, "structure_errors": structures}
                if valid < GATE_MIN_VALID or structures > 0:
                    gate["status"] = "FAIL"
            persist(out / "gate.json", gate)
            print(json.dumps(gate, ensure_ascii=False, indent=2))
            return 0 if gate["status"] == "PASS" else 1
        persist(out / "completion.json", {"tasks": len(targets), "arms": list(ARMS)})
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main() or 0)
