"""Compare two Qwen output interfaces on the same frozen lookup-key prompts."""
from __future__ import annotations

import argparse
import importlib.util
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S163 = load("s163", "2026-12-02-s3-source-lookup-keys.py")
S125 = load("s125", "2026-11-26-s3-multiquery-rerank.py")
S140, S146, S153, S155, S162 = S163.S140, S163.S146, S163.S153, S163.S155, S163.S162
ARMS = ("name", "constraint")
MAX_TOKENS = 1536


def decode(text, packet, bindings, arm):
    try:
        decoded = json.loads(text)
    except (ValueError, TypeError):
        return [], {"invalid_json": 1}
    entries = decoded.get("locations") if isinstance(decoded, dict) else None
    if not isinstance(entries, list):
        return [], {"invalid_list": 1}
    names = {(scope, name): (mid, [line, line]) for scope, name, mid, line in bindings["names"]}
    relations = {(scope, key, op): (mid, [lo, hi]) for scope, key, op, mid, lo, hi in bindings["relations"]}
    rejected = Counter()
    rejected["above_limit"] = max(0, len(entries) - S162.MAX_OUT)
    selected = {}
    for entry in entries[:S162.MAX_OUT]:
        if not isinstance(entry, dict) or type(entry.get("scope")) is not int:
            rejected["invalid_entry"] += 1
            continue
        scope = entry["scope"]
        if set(entry) == {"scope", "name"} and isinstance(entry["name"], str):
            hit = names.get((scope, entry["name"]))
        elif (arm == "constraint" and set(entry) == {"scope", "key", "op"}
              and isinstance(entry["key"], str) and entry["op"] in S163.OPS):
            hit = relations.get((scope, entry["key"], entry["op"]))
        else:
            rejected["invalid_entry"] += 1
            continue
        if hit is None:
            rejected["no_unique_visible_binding"] += 1
            continue
        mid, lines = hit
        key = tuple(packet["members"][mid]["key"])
        if key in selected:
            rejected["duplicate_function"] += 1
            continue
        selected[key] = {"key": list(key), "entry": entry, "lines": lines}
    return list(selected.values()), dict(rejected)


class SingleCallClient(S125.Client):
    def __init__(self, out):
        super().__init__(out)
        self.by_stage = {(e["iid"], e["stage"]): e for e in self.events}
        assert len(self.by_stage) == len(self.events)

    def once(self, iid, arm, prompt):
        digest = S146.sha(prompt)
        if previous := self.by_stage.get((iid, arm)):
            assert digest == previous["prompt_sha256"]
            return previous
        event = {"iid": iid, "stage": arm, "request_id": f"{iid}:{arm}:1",
                 "prompt_sha256": digest, "estimate": S140.m.estimate(prompt),
                 "sent_at": datetime.now(timezone.utc).isoformat()}
        S140.append(self.out / "started.jsonl", event)
        begin = time.monotonic()
        try:
            response = self.client.chat.completions.create(
                model=S125.MODEL, messages=[{"role": "system", "content": S125.SYSTEM},
                                           {"role": "user", "content": prompt}],
                temperature=0.3, max_tokens=MAX_TOKENS, response_format={"type": "json_object"},
                extra_body={"enable_thinking": False})
            choice = response.choices[0]
            event.update(status="ok", text=choice.message.content or "", finish_reason=choice.finish_reason,
                         prompt_tokens=getattr(response.usage, "prompt_tokens", None),
                         completion_tokens=getattr(response.usage, "completion_tokens", None))
        except S125.openai.APIStatusError as exc:
            event.update(status="http_error", http=exc.status_code)
        except S125.openai.APIError:
            event.update(status="outcome_unknown")
        event["latency_s"] = round(time.monotonic() - begin, 3)
        event["finished_at"] = datetime.now(timezone.utc).isoformat()
        S140.append(self.out / "requests.jsonl", event)
        self.by_stage[iid, arm] = event
        if event.get("http") in (400, 401, 402, 403, 404):
            raise RuntimeError(f"Configured model rejected the request with HTTP {event['http']}")
        if event.get("http") == 429:
            print("HTTP 429, waiting 60 s before the next scheduled call", flush=True)
            time.sleep(60)
        return event


def run(preflight, out):
    ids = S162.jload(preflight / "sample.json")["ids"]
    inputs, inp = S162.frozen_stage(preflight, "inputs", ids)
    bindings, bound = S162.frozen_stage(preflight, "bindings", ids)
    _, score = S162.frozen_stage(preflight, "score", ids)
    assert score["passed"] and score["views"]["name_or_lookup"]["top10_ceiling"] > S162.PASS_HITS
    assert all(r["estimate"] and max(r["estimate"].values()) <= r["cap"] for r in inputs.values())
    out.mkdir(parents=True, exist_ok=True)
    S153.freeze_file(out / "sample.json", {
        "ids": ids, "model": S125.MODEL, "max_tokens": MAX_TOKENS, "temperature": 0.3,
        "calls": 2 * len(ids), "input_rows_sha256": inp["rows_sha256"],
        "binding_rows_sha256": bound["rows_sha256"], "gate_rows_sha256": score["rows_sha256"],
        "runner_sha256": S153.text_hash(Path(__file__)),
    })
    path = out / "responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    client = SingleCallClient(out)
    started = time.monotonic()
    try:
        for n, iid in enumerate(ids, 1):
            if iid in done:
                continue
            ip, bp = (S163.artifact(preflight, stage, iid) for stage in ("inputs", "bindings"))
            assert S155.digest(ip) == inputs[iid]["packet_sha256"]
            assert S155.digest(bp) == bindings[iid]["packet_sha256"]
            packet, routes = S163.load_packet(ip), S163.load_packet(bp)
            assert S146.sha(packet["body"]) == inputs[iid]["body_sha256"]
            assert routes["input_sha256"] == inputs[iid]["packet_sha256"]
            order = ARMS if n % 2 else ARMS[::-1]
            row = {"iid": iid, "order": order, "arms": {}}
            for arm in order:
                prompt = packet["prefix"][arm] + packet["body"]
                assert S140.m.estimate(prompt) == inputs[iid]["estimate"][arm]
                event = client.once(iid, arm, prompt)
                picked, rejected = decode(event.get("text", ""), packet, routes, arm)
                row["arms"][arm] = {"picked": picked, "rejected": rejected, "status": event["status"],
                                    "request_id": event["request_id"], "prompt_tokens": event.get("prompt_tokens"),
                                    "completion_tokens": event.get("completion_tokens"),
                                    "finish_reason": event.get("finish_reason")}
            S140.append(path, row)
            S153.progress("requests", n, len(ids), iid, started)
    finally:
        client.close()
    assert set(S153.indexed(path)) == set(ids)
    assert set(client.by_stage) == {(iid, arm) for iid in ids for arm in ARMS}
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path),
                     "requests": len(client.by_stage), "requests_sha256": S153.text_hash(out / "requests.jsonl")})


def score(preflight, out):
    sample = S162.jload(out / "sample.json")
    ids = sample["ids"]
    responses, response_freeze = S162.frozen_stage(out, "responses", ids)
    ceilings, gate = S162.frozen_stage(preflight, "score", ids)
    assert sample["gate_rows_sha256"] == gate["rows_sha256"]
    assert S153.text_hash(out / "requests.jsonl") == response_freeze["requests_sha256"]
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    for iid in ids:
        if iid in done:
            continue
        ref = ceilings[iid]
        available = {tuple(v) for v in ref["target_window"]}
        historical = {tuple(v) for v in ref["125_hits"]}
        hits = {}
        row = {"iid": iid, "window_targets": len(available), "arms": {}}
        for arm in ARMS:
            raw = responses[iid]["arms"][arm]
            picks = [tuple(r["key"]) for r in raw["picked"]]
            hits[arm] = set(picks) & available
            view = "name" if arm == "name" else "name_or_lookup"
            assert hits[arm] <= {tuple(v) for v in ref["views"][view]["reachable_targets"]}
            row["arms"][arm] = {**raw, "hits": sorted(hits[arm]),
                                "gained_vs_125": sorted(hits[arm] - historical),
                                "lost_vs_125": sorted(historical - hits[arm]),
                                "hits_outside_125_table": sorted(hits[arm] & set(map(tuple, ref["outside_125"])))}
        row["gained_by_constraint"] = sorted(hits["constraint"] - hits["name"])
        row["lost_by_constraint"] = sorted(hits["name"] - hits["constraint"])
        S140.append(path, row)

    rows = S153.indexed(path)
    summary = {"tasks": len(rows), "model": S125.MODEL, "requests": response_freeze["requests"],
               "issue_executions": 0, "window_targets": gate["window_targets"], "125_hits": gate["125_hits"],
               "gains": sum(len(r["gained_by_constraint"]) for r in rows.values()),
               "losses": sum(len(r["lost_by_constraint"]) for r in rows.values()),
               "arms": {}, "rows_sha256": S153.text_hash(path)}
    paired = Counter(
        "improved" if len(r["gained_by_constraint"]) > len(r["lost_by_constraint"])
        else "declined" if len(r["gained_by_constraint"]) < len(r["lost_by_constraint"]) else "tied"
        for r in rows.values())
    summary["paired_cases"] = dict(paired)
    for arm in ARMS:
        rr = [r["arms"][arm] for r in rows.values()]
        result = {k: sum(len(r[k]) for r in rr) for k in ("hits", "gained_vs_125", "lost_vs_125", "hits_outside_125_table")}
        result.update(status=dict(Counter(r["status"] for r in rr)), recall_at_10=result["hits"]/gate["window_targets"],
                      mean_picks=sum(len(r["picked"]) for r in rr)/len(rr),
                      rejected=dict(sum((Counter(r["rejected"]) for r in rr), Counter())),
                      constraint_picks=sum("key" in b["entry"] for r in rr for b in r["picked"]),
                      constraint_hits=sum("key" in b["entry"] and b["key"] in r["hits"] for r in rr for b in r["picked"]),
                      finish_length=sum(r["finish_reason"] == "length" for r in rr),
                      prompt_tokens=sum(r["prompt_tokens"] or 0 for r in rr),
                      completion_tokens=sum(r["completion_tokens"] or 0 for r in rr))
        summary["arms"][arm] = result
    S153.freeze_file(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "score", "all"))
    parser.add_argument("--preflight", required=True, type=Path)
    parser.add_argument("--outdir", required=True, type=Path)
    args = parser.parse_args()
    S162.memguard.watch()
    if args.stage in {"run", "all"}:
        run(args.preflight, args.outdir)
    if args.stage in {"score", "all"}:
        score(args.preflight, args.outdir)


if __name__ == "__main__":
    main()
