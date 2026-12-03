"""Try strict candidate-ID schema on the two frozen 166 error cases first."""
from __future__ import annotations

import argparse
import importlib.util
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s166", ROOT / "scripts/2026-12-03-s3-exact-ten.py")
S166 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S166)
S162, S125, S140, S153 = S166.S162, S166.S125, S166.S140, S166.S153
REFERENCE = S162.RUNS / "166-s3-exact-ten/20261203T121748-pilot"
EXPERIMENT = "167-s3-candidate-id-schema"
STAGE = "candidate_id_schema"


def response_format(ids):
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "candidate_locations",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "locations": {
                        "type": "array",
                        "items": {"type": "integer", "enum": list(ids)},
                        "minItems": S166.SLOTS,
                        "maxItems": S166.SLOTS,
                        "uniqueItems": True,
                    },
                },
                "required": ["locations"],
                "additionalProperties": False,
            },
        },
    }


def frozen_reference(out):
    prior = S162.jload(REFERENCE / "sample.json")
    inputs, index = S162.frozen_stage(REFERENCE, "inputs", prior["ids"])
    delivery, result = S162.frozen_stage(REFERENCE, "delivery", prior["ids"])
    assert index["sample_sha256"] == S153.text_hash(REFERENCE / "sample.json")
    assert result["requests_sha256"] == S153.text_hash(REFERENCE / "requests.jsonl")
    assert prior["model"] == S125.MODEL and prior["response_format"] == "json_object"
    probes = [iid for iid in prior["ids"] if "outside_candidates" in delivery[iid]["failures"]]
    assert len(probes) == 2 and len(inputs) == S166.N
    order = probes + [iid for iid in prior["ids"] if iid not in probes]
    plan = {
        "experiment": EXPERIMENT, "ids": order, "probes": probes, "planned_requests_at_most": len(order),
        "166_input_rows_sha256": index["rows_sha256"], "166_delivery_rows_sha256": result["rows_sha256"],
        "runner_sha256": S153.text_hash(Path(__file__)), "response_format": "json_schema",
        "request_config": {k: prior[k] for k in ("model", "system", "temperature", "max_tokens", "enable_thinking")},
    }
    S153.freeze_file(out / "sample.json", plan)
    return inputs, plan


class Client(S125.Client):
    def __init__(self, out):
        super().__init__(out)
        self.by_id = {e["iid"]: e for e in self.events}
        assert len(self.by_id) == len(self.events) and all(e["stage"] == STAGE for e in self.events)

    def once(self, iid, source, config):
        prompt = source["prompt"]
        sha = S162.S146.sha(prompt)
        assert sha == source["prompt_sha256"]
        schema = response_format(source["candidate_order"])
        schema_hash = S162.S146.sha(json.dumps(schema, sort_keys=True))
        if iid in self.by_id:
            event = self.by_id[iid]
            assert event["prompt_sha256"] == sha and event["response_format_sha256"] == schema_hash
            return event
        event = {
            "iid": iid, "stage": STAGE, "request_id": f"{iid}:{STAGE}:1",
            "prompt_sha256": sha, "estimated_prompt_tokens": source["estimated_tokens"],
            "response_format": schema, "response_format_sha256": schema_hash,
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        S140.append(self.out / "started.jsonl", event)
        started = time.monotonic()
        try:
            response = self.client.chat.completions.create(
                model=config["model"],
                messages=[{"role": "system", "content": config["system"]}, {"role": "user", "content": prompt}],
                temperature=config["temperature"], max_tokens=config["max_tokens"], response_format=schema,
                extra_body={"enable_thinking": config["enable_thinking"]},
            )
            choice = response.choices[0]
            event.update(status="ok", text=choice.message.content or "", finish_reason=choice.finish_reason,
                         prompt_tokens=getattr(response.usage, "prompt_tokens", None),
                         completion_tokens=getattr(response.usage, "completion_tokens", None))
        except S125.openai.APIStatusError as exc:
            event.update(status="http_error", http=exc.status_code, error_body=exc.response.text)
        except S125.openai.APIError as exc:
            event.update(status="outcome_unknown", error_type=type(exc).__name__)
        event["latency_s"] = round(time.monotonic() - started, 3)
        event["finished_at"] = datetime.now(timezone.utc).isoformat()
        S140.append(self.out / "requests.jsonl", event)
        self.by_id[iid] = event
        return event


def run(out, inputs, plan):
    path = out / "delivery/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, plan["ids"])
    client = Client(out)
    started = time.monotonic()

    def check(iid):
        e = client.once(iid, inputs[iid], plan["request_config"])
        initial = inputs[iid]["candidate_order"]
        slots, count, failures = S166.decode(e.get("text", ""), set(initial))
        if e["status"] != "ok":
            failures = ["request_error"]
        complete = not failures
        row = {"iid": iid, "request_id": e["request_id"], "status": e["status"], "http": e.get("http"),
               "prompt_tokens": e.get("prompt_tokens"), "completion_tokens": e.get("completion_tokens"),
               "finish_reason": e.get("finish_reason"), "submitted": count, "slots": slots,
               "complete": complete, "failures": failures,
               "copied_first_ten": complete and slots == initial[:S166.SLOTS]}
        if iid in done:
            assert row == done[iid], iid
        else:
            S140.append(path, row)
        return row

    try:
        probes = [check(iid) for iid in plan["probes"]]
        passed = all(r["complete"] for r in probes)
        S153.freeze_file(out / "gate.json", {"probes": plan["probes"], "passed": passed,
                         "results": [{k: r[k] for k in ("iid", "status", "http", "submitted", "complete", "failures")}
                                     for r in probes]})
        expected = plan["ids"] if passed else plan["probes"]
        for iid in expected[len(probes):]:
            check(iid)
        assert set(client.by_id) == set(expected) and set(S153.indexed(path)) == set(expected)
        S153.progress("delivery", len(expected), len(expected), expected[-1], started)
        S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(expected), "ids": expected,
                         "rows_sha256": S153.text_hash(path), "requests_sha256": S153.text_hash(out / "requests.jsonl")})
    finally:
        client.close()


def score(out, inputs, plan):
    gate = S162.jload(out / "gate.json")
    freeze = S162.jload(out / "delivery/freeze.json")
    expected = plan["ids"] if gate["passed"] else plan["probes"]
    assert freeze["ids"] == expected and freeze["requests_sha256"] == S153.text_hash(out / "requests.jsonl")
    delivered, _ = S162.frozen_stage(out, "delivery", expected)
    previous = REFERENCE / "rows.jsonl"
    assert S153.text_hash(previous) == S162.jload(REFERENCE / "summary.json")["rows_sha256"]
    prior = S153.indexed(previous)
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, expected)
    for iid in expected:
        r, old = delivered[iid], prior[iid]
        keys = inputs[iid]["keys"]
        targets = set(map(tuple, old["window_targets"]))
        old_hits = set(map(tuple, old["hits"]))
        hits = targets & {tuple(keys[str(k)]) for k in r["slots"] if k is not None}
        item = {**r, "window_targets": sorted(targets), "hits": sorted(hits), "166_hits": sorted(old_hits),
                "166_hits_retained": sorted(hits & old_hits)}
        item = json.loads(json.dumps(item))
        if iid in done:
            assert item == done[iid], iid
        else:
            S140.append(path, item)
    rows = S153.indexed(path)
    complete = sum(r["complete"] for r in rows.values())
    totals = {k: sum(len(r[k]) for r in rows.values()) for k in
              ("window_targets", "hits", "166_hits", "166_hits_retained")}
    report = {**totals, "requests": len(rows), "complete": complete, "gate_passed": gate["passed"],
              "planned_requests_at_most": len(plan["ids"]), "issue_executions": 0,
              "copied_first_ten": sum(r["copied_first_ten"] for r in rows.values()),
              "failures": dict(Counter(k for r in rows.values() for k in r["failures"])),
              "status": dict(Counter(r["status"] for r in rows.values())),
              "reported_token_usage_requests": sum(r["prompt_tokens"] is not None and r["completion_tokens"] is not None
                                                   for r in rows.values()),
              "reported_prompt_tokens": sum(r["prompt_tokens"] or 0 for r in rows.values()),
              "reported_completion_tokens": sum(r["completion_tokens"] or 0 for r in rows.values()),
              "interface_frozen": complete == len(plan["ids"]), "rows_sha256": S153.text_hash(path)}
    S153.freeze_file(out / "summary.json", report)
    if report["interface_frozen"]:
        S153.freeze_file(out / "interface.json", {
            "request_config": plan["request_config"], "response_format_type": "json_schema",
            "schema_name": "candidate_locations", "strict": True, "output_field": "locations",
            "required_distinct_ids": S166.SLOTS, "enum_source": "candidate_order",
            "request_artifact": "requests.jsonl", "summary_sha256": S153.text_hash(out / "summary.json"),
        })
    print(json.dumps(report, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    S162.memguard.watch()
    args.outdir.mkdir(parents=True, exist_ok=True)
    inputs, plan = frozen_reference(args.outdir)
    run(args.outdir, inputs, plan)
    score(args.outdir, inputs, plan)


if __name__ == "__main__":
    main()
