"""059: continue frozen 058; reuse success and explicitly retry confirmed 5xx once."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget058_for059", ROOT/"scripts/2026-11-19-directed-budget.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
m, r, d = b.m, b.r, b.d
SOURCE = ROOT/"runs/s2-recovery/058-directed-budget/20261119-budget36"
BASE = ROOT/"runs/s2-recovery/059-directed-budget-resume"
PROTOCOL = ROOT/"experiments/059-directed-budget-resume/README.md"
OLD_REGISTRY, OLD_SUMMARIZE = b.registry, b.summarize
TRANSIENT = {500, 502, 503, 504}
CAP = 278
AUTHORIZED_IID = "django__django-14580"


def is_transient(event):
    return event.get("status") == "service_failure" and event.get("http") in TRANSIENT


def registry():
    manifest = d.load(SOURCE/"manifest.json")
    assert manifest["settings"] == d.SETTINGS
    assert manifest["dependencies"]["scripts/2026-11-19-cross-file-search.py"] == d.digest(d.DEPENDENCIES[2])
    return OLD_REGISTRY()+[{"run": str(SOURCE.relative_to(ROOT)).replace("\\", "/"), "event": e}
                           for e in m.rows(SOURCE/"requests.jsonl")]


def authorized(entry):
    return (entry["run"] == str(SOURCE.relative_to(ROOT)).replace("\\", "/")
            and entry["event"]["iid"] == AUTHORIZED_IID and entry["event"]["stage"] == "score"
            and entry["event"].get("http") == 500 and is_transient(entry["event"]))


def reply_value(entry, kind, attempts):
    event = entry["event"]
    if event["status"] == "ok":
        try:
            parsed, error = m.json_object(event["text"]), None
        except ValueError as exc:
            parsed, error = {}, str(exc)
    else:
        parsed, error = {}, f"Terminal request: {event['status']} HTTP {event.get('http')}"
    if event.get("http") in (401, 402, 403, 404):
        raise RuntimeError("Terminal API configuration/account failure")
    return parsed, {"kind": kind, **entry, "transport_attempts": attempts}, error


def resolve(client, out, iid, stage, prompt, history):
    digest = sha256(prompt.encode()).hexdigest()
    run_name = str(out.relative_to(ROOT)).replace("\\", "/")
    historical = [x for x in history if x["event"]["iid"] == iid
                  and x["event"]["prompt_sha256"] == digest and x["event"]["status"] != "rate_limited"]
    prior_failures = [x for x in historical if authorized(x)]
    fixed = [x for x in historical if not authorized(x)]
    if fixed:
        return reply_value(fixed[0], "reused", [fixed[0]])
    while True:
        current = [{"run": run_name, "event": e} for e in client.events
                   if e["iid"] == iid and e["prompt_sha256"] == digest]
        attempts = prior_failures+current
        if current:
            last = current[-1]
            # A known successful realization, malformed response, or unknown outcome is terminal.
            if not is_transient(last["event"]):
                return reply_value(last, "reused", attempts)
        non429 = [x for x in attempts if x["event"]["status"] != "rate_limited"]
        if len(non429) >= 2:
            return reply_value(non429[-1], "reused", attempts)
        if sum(e["status"] != "rate_limited" for e in client.events) >= CAP:
            raise RuntimeError("Non-429 physical request budget exhausted")
        physical = stage if not non429 else stage+"__http_retry1"
        if non429:
            assert is_transient(non429[-1]["event"])
            link = {"iid": iid, "prompt_sha256": digest, "previous": non429[-1],
                    "next_stage": physical, "backoff_s": 5,
                    "authorization": "059 protocol; one confirmed 5xx retry; 2026-11-19 user continuation"}
            key = iid+"-"+sha256(digest.encode()).hexdigest()[:16]+".json"
            r.persist(out/"transport-retries"/key, link)
            time.sleep(5)
        before = len(client.events)
        try:
            client.request(iid, physical, prompt)
        except (RuntimeError, ValueError):
            pass
        emitted = client.events[before:]
        if not emitted:
            raise RuntimeError("No audited request outcome; refusing fallback")
        latest = {"run": run_name, "event": emitted[-1]}
        chain = prior_failures+[{"run": run_name, "event": e} for e in client.events
                                if e["iid"] == iid and e["prompt_sha256"] == digest]
        if not is_transient(emitted[-1]) or len([x for x in chain if x["event"]["status"] != "rate_limited"]) >= 2:
            return reply_value(latest, "new", chain)


def fixtures(out):
    b.fixture_tests()
    class Fake:
        def __init__(self, statuses):
            self.statuses, self.events, self.calls = list(statuses), [], 0
        def request(self, iid, stage, prompt):
            self.calls += 1
            status, http = self.statuses.pop(0)
            event = {"iid": iid, "stage": stage, "request_id": iid+":"+stage+":1",
                     "prompt_sha256": sha256(prompt.encode()).hexdigest(), "status": status,
                     "http": http, "text": '{"scores":[]}' if status == "ok" else "",
                     "latency_s": 0, "prompt_tokens": None, "completion_tokens": None}
            self.events.append(event)
            if status != "ok":
                raise RuntimeError(status)
            return {"scores": []}
    # Tests do not actually wait; production retains the real bounded backoff.
    original_sleep = time.sleep
    try:
        time.sleep = lambda seconds: None
        client = Fake([("service_failure", 500), ("ok", None)])
        assert resolve(client, out/"offline-fixtures", "retry", "score", "p", [])[2] is None
        assert client.calls == 2 and client.events[-1]["stage"] == "score__http_retry1"
        client = Fake([("service_failure", 503), ("service_failure", 503)])
        assert resolve(client, out/"offline-fixtures", "limit", "score", "p", [])[2]
        assert client.calls == 2
        for status, http in (("outcome_unknown", None), ("invalid_json", None), ("service_failure", 400), ("rate_limited", 429)):
            client = Fake([(status, http)])
            assert resolve(client, out/"offline-fixtures", status, "score", "p", [])[2]
            assert client.calls == 1
        client = Fake([("ok", None)])
        _, reply, _ = resolve(client, out/"offline-fixtures", "success", "score", "p", [])
        assert resolve(client, out/"offline-fixtures", "success", "other", "p", [])[2] is None
        assert client.calls == 1
        history = [{"run": "runs/old-unapproved", "event": {**reply["event"], "status": "service_failure", "http": 500}}]
        client = Fake([])
        assert resolve(client, out/"offline-fixtures", "success", "score", "p", history)[2]
        assert client.calls == 0
        return {"status": "PASS", "actual_api_requests": 0,
                "checks": ["5xx one retry", "retry cap", "unknown no resend", "invalid response no retry",
                           "nontransient no retry", "success reused", "unapproved historical 5xx not retried"]}
    finally:
        time.sleep = original_sleep


def prepare(out):
    assert d.load(SOURCE/"completion.json")["status"] == "gate_failed"
    assert d.load(SOURCE/"verification.json")["status"] == "PASS"
    old = d.load(SOURCE/"manifest.json")
    assert all(d.digest(ROOT/path) == value for path, value in old["dependencies"].items())
    assert d.digest(ROOT/"experiments/058-directed-budget/README.md") == old["protocol_sha256"]
    assert d.digest(m.FROZEN) == old["frozen_s1_sha256"]
    out.mkdir(parents=True, exist_ok=True)
    for name in ("inputs", "plans", "decisions"):
        (out/name).mkdir(exist_ok=True)
    test_result = fixtures(out)
    reuse_hashes = dict(old["reuse_hashes"])
    for filename in ("manifest.json", "preflight.json", "verification.json", "requests.jsonl", "started.jsonl", "completion.json", "gate.json", "offline-checks.json"):
        path = SOURCE/filename
        reuse_hashes[str(path.relative_to(ROOT)).replace("\\", "/")] = d.digest(path)
    hashes = {}
    for iid, expected in old["input_hashes"].items():
        source = SOURCE/"inputs"/(iid+".json")
        assert d.digest(source) == expected
        p = d.load(source)
        assert p["prompt"] == b.plan_prompt(p["online"], p["candidates"])
        target = out/"inputs"/(iid+".json")
        if target.exists():
            assert target.read_bytes() == source.read_bytes()
        else:
            shutil.copyfile(source, target)
        hashes[iid] = d.digest(target)
        reuse_hashes[str(source.relative_to(ROOT)).replace("\\", "/")] = expected
    cache_source, cache_target = SOURCE/"derived-cache.sqlite3", out/"derived-cache.sqlite3"
    if not cache_target.exists():
        shutil.copyfile(cache_source, cache_target)
    assert d.digest(cache_source) == d.digest(cache_target)
    with closing(sqlite3.connect(cache_target)) as cache:
        assert cache.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    manifest = {"experiment": "059-directed-budget-resume", "groups": old["groups"], "iids": old["iids"],
                "gate_iids": old["gate_iids"], "gate": old["gate"], "settings": old["settings"],
                "dependencies": {str(p.relative_to(ROOT)).replace("\\", "/"): d.digest(p) for p in b.DEPENDENCIES},
                "protocol_sha256": d.digest(PROTOCOL), "frozen_s1_sha256": old["frozen_s1_sha256"],
                "reuse_hashes": reuse_hashes, "input_hashes": hashes, "non429_request_cap": CAP,
                "source_run": str(SOURCE.relative_to(ROOT)).replace("\\", "/"),
                "cache_source_sha256": d.digest(cache_source)}
    r.persist(out/"manifest.json", manifest)
    r.persist(out/"protocol-snapshot.json", {"text": PROTOCOL.read_text(encoding="utf-8"), "sha256": d.digest(PROTOCOL)})
    for path in dict.fromkeys(b.DEPENDENCIES):
        target = out/path.name
        if target.exists():
            assert target.read_bytes() == path.read_bytes()
        else:
            shutil.copyfile(path, target)
    history = registry()
    eligible = [x for x in history if authorized(x)]
    assert len(eligible) == 1
    r.persist(out/"retry-authorization.json", {"date": "2026-11-19", "prior_failure": eligible[0],
              "extra_transmissions_max": 1, "source_status_preserved": "gate_failed"})
    class NoRequests:
        events = []
        def request(self, *args):
            raise AssertionError("Successful prior score should be reused")
    reused = []
    for iid in old["gate_iids"]:
        if iid == AUTHORIZED_IID:
            continue
        plan = b.request_plan(NoRequests(), out, iid, history)
        assert plan["error"] is None and plan["audit"]["invalid"] == 0 and plan["scores"]
        assert plan["reply"]["kind"] == "reused" and plan["reply"]["run"] == manifest["source_run"]
        reused.append(iid)
    result = {"status": "PASS", "actual_api_requests": 0, "frozen_tasks": len(hashes),
              "reused_successful_gate_plans": reused, "gate_request_to_recover": AUTHORIZED_IID,
              "prior_source_witnesses": d.load(SOURCE/"preflight.json")["source_witnesses"],
              "cache_integrity": "PASS", "transport_fixtures": test_result}
    m.save(out/"preflight.json", result)
    b.validate_frozen(out)
    print(json.dumps(result), flush=True)


def summarize(out, records, manifest):
    result = OLD_SUMMARIZE(out, records, manifest)
    original = m.rows(SOURCE/"requests.jsonl")
    current = m.rows(out/"requests.jsonl")
    result["continuation"] = {"prior_actual": b.expenses(original), "prior_plus_current_actual": b.expenses(original+current),
                              "preserved_source_status": d.load(SOURCE/"completion.json")["status"]}
    for group, iids in manifest["groups"].items():
        subset = [row for row in records if row["iid"] in iids]
        for arm in b.ARMS:
            attempts, already = [], []
            for row in subset:
                replies = [row["arms"][arm]["reply"]]
                if arm != "mechanical":
                    replies = [row["plan_reply"]]+replies
                for reply in replies:
                    entries = reply.get("transport_attempts", [{"run": reply["run"], "event": reply["event"]}])
                    attempts += [x["event"] for x in entries]
                    if row["missed_files"] == 0:
                        already += [x["event"] for x in entries]
            entry = result["groups"][group]["arms"][arm]
            entry["logical_with_failed_transmissions"] = b.expenses(attempts)
            entry["already_hit_with_failed_transmissions"] = b.expenses(already)
    m.save(out/"summary.json", result)
    return result


def verify(out, full):
    manifest = b.validate_frozen(out)
    actual, starts = m.rows(out/"requests.jsonl"), m.rows(out/"started.jsonl")
    assert len(actual) == len({e["request_id"] for e in actual})
    assert {e["request_id"] for e in actual} == {e["request_id"] for e in starts}
    assert sum(e["status"] != "rate_limited" for e in actual) <= CAP
    ledger = {(x["run"], x["event"]["request_id"]): x["event"] for x in registry()}
    ledger.update({(str(out.relative_to(ROOT)).replace("\\", "/"), e["request_id"]): e for e in actual})
    def check_reply(reply, prompt):
        assert reply["event"] == ledger[reply["run"], reply["event"]["request_id"]]
        digest = sha256(prompt.encode()).hexdigest()
        assert reply["event"]["prompt_sha256"] == digest
        attempts = reply["transport_attempts"]
        for entry in attempts:
            assert entry["event"] == ledger[entry["run"], entry["event"]["request_id"]]
            assert entry["event"]["prompt_sha256"] == digest
        non429 = [x for x in attempts if x["event"]["status"] != "rate_limited"]
        assert attempts and len(non429) <= 2
        if non429:
            assert non429[-1]["event"] == reply["event"]
        else:
            assert all(x["event"]["status"] == "rate_limited" for x in attempts)
            assert attempts[-1]["event"] == reply["event"]
        if len(non429) == 2:
            assert is_transient(non429[0]["event"])
            if non429[0]["run"] != str(out.relative_to(ROOT)).replace("\\", "/"):
                assert authorized(non429[0])
    plans = {}
    for path in sorted((out/"plans").glob("*.json")):
        iid, plan = path.stem, d.load(path)
        p = d.load(out/"inputs"/(iid+".json"))
        assert p["prompt"] == b.plan_prompt(p["online"], p["candidates"])
        assert d.digest(b.PRIOR/"inputs"/(iid+".json")) == p["source_056_sha256"]
        check_reply(plan["reply"], p["prompt"])
        event = plan["reply"]["event"]
        parsed = m.json_object(event["text"]) if event["status"] == "ok" else {}
        scores, audit = b.parse_scores(parsed, p["candidates"])
        assert plan["scores"] == {str(k): v for k, v in scores.items()} and plan["audit"] == audit
        plans[iid] = plan
    gate = d.load(out/"gate.json")
    assert gate["invalid"] == sum(plans[i]["audit"]["invalid"] for i in manifest["gate_iids"])
    assert gate["nonempty"] == sum(bool(plans[i]["scores"]) for i in manifest["gate_iids"])
    assert gate["failures"] == sum(bool(plans[i]["error"]) for i in manifest["gate_iids"])
    passed = gate["invalid"] == 0 and gate["nonempty"] >= 5 and gate["failures"] == 0
    assert (gate["status"] == "PASS") == passed
    records = m.rows(out/"rows.jsonl")
    if not full:
        assert not passed and not records and not list((out/"decisions").glob("*.json"))
        assert len(plans) == 6 and all(e["stage"].startswith("score") for e in actual)
    else:
        assert passed and len(records) == len(manifest["iids"]) and {x["iid"] for x in records} == set(manifest["iids"])
        originals, _, _, _ = m.corpus()
        for row in records:
            iid = row["iid"]
            p, plan = d.load(out/"inputs"/(iid+".json")), plans[iid]
            scores = {int(k): v for k, v in plan["scores"].items()} if not plan["error"] else {}
            assert row["plan_reply"] == plan["reply"]
            for arm in b.ARMS:
                a = row["arms"][arm]
                final = d.load(out/"inputs"/(iid+"-"+arm+".json"))
                assert a["reads"] == final["reads"] == b.allocate(p["candidates"], scores, arm)
                assert len(a["reads"]) <= 3 and not set(a["reads"]) & set(p["online"]["seeds"])
                assert sum(len(x["source"].splitlines()) for x in final["inspected"]) == a["read_source_lines"] <= 42
                assert final["cards"][:len(p["online"]["cards"])] == p["online"]["cards"] and len(final["cards"]) <= 96
                assert final["prompt"] == r.final_prompt(p["online"], final["inspected"], final["cards"])[0]
                for x in final["inspected"]:
                    c = next(c for c in p["candidates"] if c["path"] == x["path"])
                    assert sha256(x["source"].encode()).hexdigest() == c["source_sha256"]
                    assert len(x["source"].splitlines()) <= c["cost"] <= 14
                check_reply(a["reply"], final["prompt"])
                event = a["reply"]["event"]
                parsed = m.json_object(event["text"]) if event["status"] == "ok" else {}
                try:
                    ranking, invalid = m.selection(parsed, final["cards"])
                except ValueError:
                    ranking, invalid = [], 0
                assert ranking == a["ranking"] and invalid == a["invalid_final_ids"]
                assert a["metrics"] == m.score(ranking, originals[iid])
                assert a["sets"] == r.outcome_sets(originals[iid], p["online"], a["reads"], set(final["reachable"]), final["cards"], ranking)
    # Every retry must link to a confirmed response, never an unknown outcome.
    own_run = str(out.relative_to(ROOT)).replace("\\", "/")
    for path in sorted((out/"transport-retries").glob("*.json")):
        link = d.load(path)
        previous = link["previous"]
        assert previous["event"] == ledger[previous["run"], previous["event"]["request_id"]]
        assert is_transient(previous["event"]) and link["backoff_s"] == 5
        if previous["run"] != own_run:
            assert authorized(previous)
        next_events = [e for e in actual if e["iid"] == link["iid"] and e["stage"] == link["next_stage"]]
        assert next_events and all(e["prompt_sha256"] == link["prompt_sha256"] for e in next_events)
    result = {"status": "PASS", "experiment_gate": gate["status"], "main_tasks": len(records),
              "plans": len(plans), "api_calls_added_by_audit": 0, "actual": b.expenses(actual),
              "prior_plus_current_actual": b.expenses(m.rows(SOURCE/"requests.jsonl")+actual)}
    m.save(out/"verification.json", result)
    return result


# Reuse frozen 058 algorithms; override only batch provenance, transport recovery and its auditing.
b.BASE, b.PROTOCOL = BASE, PROTOCOL
b.DEPENDENCIES = [Path(__file__).resolve()]+b.DEPENDENCIES
b.registry, b.summarize, b.verify = registry, summarize, verify
d.resolve = resolve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "verify"))
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    out = BASE/args.run_id
    if args.mode == "prepare":
        prepare(out)
    elif args.mode == "verify":
        verify(out, d.load(out/"gate.json")["status"] == "PASS")
    else:
        try:
            b.run(out)
        except BaseException as exc:
            m.save(out/"completion.json", {"status": "failed", "finished_at": d.stamp(),
                   "error_type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc()})
            raise


if __name__ == "__main__":
    main()
