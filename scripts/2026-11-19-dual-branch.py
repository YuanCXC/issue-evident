"""056: global retrieval and directed imports share a three-file read budget.

prepare freezes inputs and verifies source witnesses without API requests.
run performs only the frozen comparison and writes a terminal completion marker.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import closing
from datetime import datetime, timezone
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import time
import traceback
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("relation055_for056", ROOT / "scripts/2026-11-19-relation-jump.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
m = r.m
BASE = ROOT / "runs/s2-recovery/056-dual-branch"
PROTOCOL = ROOT / "experiments/056-dual-branch/README.md"
OLD_PRIMARY = r.BASE / "20261119-qwen36"
OLD_MECHANICAL = r.BASE / "20261119-mechanical36"
OLD_INPUTS = r.BASE / "20261119-offline299/inputs"
ARMS = ("global", "dual")
SETTINGS = {"model": m.MODEL, "system": m.SYSTEM, "temperature": 0.3,
            "enable_thinking": False, "max_tokens": 1536, "input_estimate_cap": 22000,
            "timeout_s": 240, "response_format": {"type": "json_object"}}
DEPENDENCIES = [Path(__file__), ROOT / "scripts/2026-11-19-relation-jump.py",
                ROOT / "scripts/2026-11-19-cross-file-search.py",
                ROOT / "scripts/2026-11-19-s1-file-window-coverage.py"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def groups_for(originals):
    old54 = load(r.PREVIOUS / "manifest.json")
    old55 = load(OLD_PRIMARY / "manifest.json")
    excluded = set(old54["iids"]) | set(old55["iids"])
    fresh = sorted(set(originals) - excluded,
                   key=lambda iid: sha256(("056-fresh-v1:" + iid).encode()).hexdigest())[:24]
    diagnosis = old54["groups"]["miss12"]
    assert len(fresh) == 24 and len(diagnosis) == 12 and not set(fresh) & set(diagnosis)
    return {"fresh24": fresh, "miss12": diagnosis, "union": fresh + diagnosis}


def plan_prompt(online, actions):
    instruction = (
        "Investigate edit locations missing from the initial files using TWO complementary search branches. "
        "GLOBAL: propose up to THREE targeted repository searches. Each must test a specific behavior or "
        "source clue; identifiers must be grounded in the issue or code. Terms may describe an inferred "
        "implementation; avoid repeating broad issue wording. "
        "DIRECTED: rank up to THREE distinct paths from directed_options worth reading along a real import "
        "edge. Copy the exact target path, never an ID or the from path. imports means from imports path; "
        "imported_by means path imports from. A relation alone is not proof of fault. "
        "Both branches share a total budget of THREE additional source reads. Initial files are excluded. "
        "Either list may be empty if no useful search is justified. Keep reasons at most twelve words. "
        'Return {"queries":[{"terms":"up to twelve words","identifiers":["symbol"],"reason":"..."}],'
        '"directed":[{"path":"exact offered target path","reason":"..."}]}.\n')
    compact = [{key: a[key] for key in ("from", "path", "direction", "name", "line", "source", "symbols")}
               for a in actions]
    prompt = instruction + json.dumps({"issue": online["issue"], "initial_code": online["seed_evidence"],
                                      "directed_options": compact}, ensure_ascii=False)
    assert m.estimate(prompt) <= 22000, "Preflight must resolve oversized input before any call"
    return prompt


def directed_paths(parsed, actions):
    values = parsed.get("directed", [])
    if not isinstance(values, list):
        raise ValueError("directed must be a list")
    allowed = {a["path"] for a in actions}
    paths, invalid = [], 0
    for item in values[:3]:
        path = item.get("path") if isinstance(item, dict) else None
        if isinstance(path, str) and path in allowed:
            paths.append(path)
        else:
            invalid += 1
    return m.unique(paths), invalid


def allocate(global_rank, directed, seeds):
    excluded = set(seeds)
    global_rank = m.unique(p for p in global_rank if p not in excluded)
    directed = m.unique(p for p in directed if p not in excluded)
    global_reads = global_rank[:3]
    dual = global_rank[:2]
    next_directed = next((p for p in directed if p not in dual), None)
    if next_directed is not None:
        dual.append(next_directed)
    dual = m.unique(dual + global_rank[2:] + directed)[:3]
    return {"global": global_reads, "dual": dual}


def fixture_tests():
    assert allocate(["a", "b", "c", "d"], ["x"], []) == {
        "global": ["a", "b", "c"], "dual": ["a", "b", "x"]}
    assert allocate(["a", "b", "c"], ["a", "b"], ["seed"])["dual"] == ["a", "b", "c"]
    assert allocate(["a"], ["a", "x", "y"], [])["dual"] == ["a", "x", "y"]
    assert allocate([], ["x", "y", "z"], [])["dual"] == ["x", "y", "z"]
    assert allocate(["seed", "a", "a"], ["seed", "b"], ["seed"])["dual"] == ["a", "b"]
    paths, bad = directed_paths({"directed": [{"path": "ok"}, {"path": 1}, {"path": "wrong"}]},
                               [{"path": "ok"}])
    assert paths == ["ok"] and bad == 2
    for bad_value in (None, 1, "path"):
        try:
            directed_paths({"directed": bad_value}, [])
        except ValueError:
            pass
        else:
            raise AssertionError("Non-list directed response accepted")
    class NoRequests:
        events = []
        def request(self, *args):
            raise AssertionError("Exact previous outcomes must not be retransmitted")
    prompt = "fixture prompt"
    for status in ("ok", "outcome_unknown", "service_failure"):
        entry = {"run": "runs/fixture", "event": {"iid": "fixture", "request_id": "fixture:1",
                 "prompt_sha256": sha256(prompt.encode()).hexdigest(), "status": status, "text": "{}"}}
        _, reply, error = resolve(NoRequests(), BASE / "fixture", "fixture", "plan", prompt, [entry])
        assert reply["kind"] == "reused" and bool(error) == (status != "ok")


def verify_witnesses(db, snapshot, actions):
    sources, refs = {}, {}
    def source(path):
        if path not in sources:
            row = db.execute("SELECT f.payload_json FROM snapshot_file_memberships m JOIN file_versions f "
                             "USING(file_version_id) WHERE m.snapshot_id=? AND m.path=?", (snapshot, path)).fetchone()
            assert row is not None
            sources[path] = json.loads(row[0])["content"]
        return sources[path]
    for a in actions:
        path = a["importer"]
        code = source(path)
        if path not in refs:
            package = m.Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
            if path.endswith("/__init__.py"):
                package = m.Repository.module(path)
            refs[path] = {(node.lineno, name) for node in ast.walk(ast.parse(code))
                          for name in m.Repository.import_names(node, package)}
        assert code.splitlines()[a["line"] - 1][:180] == a["source"]
        assert (a["line"], a["name"]) in refs[path]
        assert {a["from"], a["path"]} == {a["importer"], a["imported"]}
        assert (a["from"] == a["importer"]) == (a["direction"] == "imports")
        source(a["path"])
    return len(actions)


def prior_events():
    # Both registered sources use the same unchanged 054 Qwen transport.
    assert load(OLD_PRIMARY / "manifest.json")["transport_sha256"] == digest(DEPENDENCIES[2])
    assert digest(OLD_MECHANICAL / "run-source.py") == digest(ROOT / "scripts/2026-11-19-relation-jump-mechanical.py")
    result = []
    for folder in (OLD_PRIMARY, OLD_MECHANICAL):
        for event in m.rows(folder / "requests.jsonl"):
            result.append({"run": str(folder.relative_to(ROOT)).replace("\\", "/"), "event": event})
    return result


def prepare(out):
    fixture_tests()
    originals, issues, snapshots, _ = m.corpus()
    groups = groups_for(originals)
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    (out / "decisions").mkdir(exist_ok=True)
    manifest = {"experiment": "056-dual-branch", "groups": groups, "iids": groups["union"],
                "settings": SETTINGS, "read_cap": 3, "extra_cap": 32, "action_cap": 64,
                "dependencies": {str(p.relative_to(ROOT)).replace("\\", "/"): digest(p) for p in DEPENDENCIES},
                "protocol_sha256": digest(PROTOCOL), "frozen_s1_sha256": digest(m.FROZEN),
                "frozen_054_manifest_sha256": digest(r.FROZEN / "manifest.json"),
                "prior_sources": [str(p.relative_to(ROOT)).replace("\\", "/") for p in (OLD_PRIMARY, OLD_MECHANICAL)],
                "allocation": "first two global, first distinct directed, then global and directed backfill",
                "actual_request_cap_without_retries": 108}
    r.persist(out / "manifest.json", manifest)
    for p in DEPENDENCIES:
        target = out / p.name
        if target.exists():
            assert target.read_bytes() == p.read_bytes()
        else:
            target.write_bytes(p.read_bytes())
    r.persist(out / "protocol-snapshot.json", {"text": PROTOCOL.read_text(encoding="utf-8"),
                                             "sha256": digest(PROTOCOL)})
    registered = prior_events()
    r.persist(out / "reuse-registry.json", {"settings": SETTINGS,
              "sources": [{"run": str(p.relative_to(ROOT)).replace("\\", "/"),
                           "requests_sha256": digest(p / "requests.jsonl")} for p in (OLD_PRIMARY, OLD_MECHANICAL)],
              "requests": len(registered)})
    begin, witnesses, peak, final_estimate = time.monotonic(), 0, m.coverage.memguard.rss_mb(), 0
    cache_path = out / "derived-cache.sqlite3"
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(cache_path)) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for number, iid in enumerate(groups["union"], 1):
            old_path = OLD_INPUTS / (iid + ".json")
            old = load(old_path)
            online = old["online"]
            assert set(online) == {"issue", "seeds", "seed_evidence", "cards"}
            assert online["issue"] == issues[iid]["problem_statement"]
            assert online["seeds"] == originals[iid]["files"][:10]
            frozen54 = load(r.FROZEN / "inputs" / (iid + ".json"))
            assert online == {k: frozen54[k] for k in online}
            assert not set(online["seeds"]) & {a["path"] for a in old["actions"]}
            assert len(old["actions"]) <= 64
            prompt = plan_prompt(online, old["actions"])
            prepared = {"online": online, "actions": old["actions"], "prompt": prompt,
                        "estimate": m.estimate(prompt), "snapshot_id": snapshots[iid],
                        "source_055_input_sha256": digest(old_path), "prompt_sha256": sha256(prompt.encode()).hexdigest()}
            r.persist(out / "inputs" / (iid + ".json"), prepared)
            witnesses += verify_witnesses(db, snapshots[iid], old["actions"])
            index = r.RelationIndex(db, cache, snapshots[iid])
            try:
                assert index.actions(online)[0] == old["actions"]
                assert index.distances(online["seeds"])[0] == frozen54["distances"]
                cards, inspected, _ = index.expansion(online, [a["path"] for a in old["actions"][:3]])
                final_estimate = max(final_estimate, m.estimate(r.final_prompt(online, inspected, cards)[0]))
                peak = max(peak, m.coverage.memguard.rss_mb())
            finally:
                index.close()
                del index
                gc.collect()
            del old, frozen54, online, prepared
            gc.collect()
            m.coverage.memguard.check(2400, iid)
            if number == 1 or number % 6 == 0:
                print(f"prepare {number}/36 rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)}", flush=True)
    result = {"status": "PASS", "tasks": len(groups["union"]), "source_witnesses": witnesses,
              "api_requests": 0, "fixtures": "PASS", "elapsed_s": round(time.monotonic() - begin, 3),
              "sampled_peak_rss_mb": round(peak, 1), "max_mechanical_final_estimate": final_estimate,
              "max_plan_estimate": max(load(out / "inputs" / (iid + ".json"))["estimate"] for iid in groups["union"])}
    m.save(out / "preflight.json", result)
    print(json.dumps(result), flush=True)


def resolve(client, out, iid, stage, prompt, registry):
    """Reuse exact input realizations, including terminal failures; never select by score."""
    prompt_sha = sha256(prompt.encode()).hexdigest()
    # Fixed historical source order, then current ledger order. 429 is retryable.
    candidates = registry + [{"run": str(out.relative_to(ROOT)).replace("\\", "/"), "event": e}
                             for e in client.events]
    matches = [entry for entry in candidates if entry["event"]["iid"] == iid
               and entry["event"]["prompt_sha256"] == prompt_sha
               and entry["event"]["status"] != "rate_limited"]
    if matches:
        chosen = matches[0]
        event = chosen["event"]
        if event["status"] == "ok":
            try:
                parsed, error = m.json_object(event["text"]), None
            except ValueError as exc:
                parsed, error = {}, str(exc)
        else:
            parsed, error = {}, "Reused terminal outcome: " + event["status"]
        return parsed, {"kind": "reused", "run": chosen["run"], "event": event}, error
    try:
        parsed = client.request(iid, stage, prompt)
        error = None
    except (RuntimeError, ValueError) as exc:
        parsed, error = {}, str(exc)
    events = [e for e in client.events if e["iid"] == iid and e["stage"] == stage]
    if not events:
        raise RuntimeError("No request event: refusing an unaudited fallback")
    event = events[-1]
    if event.get("http") in (401, 402, 403, 404):
        raise RuntimeError("Terminal API configuration/account failure; no more requests")
    return parsed, {"kind": "new", "run": str(out.relative_to(ROOT)).replace("\\", "/"), "event": event}, error


def summarize(out, records, groups):
    actual = m.rows(out / "requests.jsonl")
    result = {"complete": len(records) == len(groups["union"]), "tasks": len(records),
              "actual_requests": len(actual), "actual_known_tokens": sum(
                  (e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0) for e in actual),
              "actual_api_latency_s": round(sum(e["latency_s"] for e in actual), 3),
              "actual_unknown_usage": sum(e.get("prompt_tokens") is None for e in actual),
              "actual_statuses": dict(m.Counter(e["status"] for e in actual)), "groups": {}}
    for group, iids in groups.items():
        subset = [row for row in records if row["iid"] in iids]
        g = {"tasks": len(subset), "missed_files": sum(row["missed_files"] for row in subset),
             "missed_functions": sum(row["missed_functions"] for row in subset), "arms": {}}
        for arm in ARMS:
            entries = [row["arms"][arm] for row in subset]
            logical = [reply["event"] for row in subset
                       for reply in (row["plan_reply"], row["arms"][arm]["reply"])]
            g["arms"][arm] = {
                "at": {str(k): {key: sum(a["metrics"][str(k)][key] for a in entries)
                                for key in ("files", "functions", "added")} for k in (1, 3, 5, 10)},
                "logical_calls": len(logical), "logical_known_tokens": sum(
                    (e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0) for e in logical),
                "logical_unknown_usage": sum(e.get("prompt_tokens") is None for e in logical),
                "logical_api_latency_s": round(sum(e["latency_s"] for e in logical), 3),
                "reused_final_replies": sum(row["arms"][arm]["reply"]["kind"] == "reused" for row in subset),
                "read_files": sum(len(a["reads"]) for a in entries),
                "read_source_lines": sum(a["read_source_lines"] for a in entries),
                "errors": sum(bool(a["errors"]) for a in entries),
                "sets": {key: sum(len(a["sets"][key]) for a in entries) for key in (
                    "base_hits", "read_hits", "reachable_hits", "shown_hits", "selected_hits_at5",
                    "outside_base_shown", "outside_base_selected_at5")},
                "already_hit_task_tokens": sum((reply["event"].get("prompt_tokens") or 0)
                    + (reply["event"].get("completion_tokens") or 0) for row in subset if row["missed_files"] == 0
                    for reply in (row["plan_reply"], row["arms"][arm]["reply"]))}
        wins = [row["iid"] for row in subset if row["arms"]["dual"]["metrics"]["5"]["files"]
                > row["arms"]["global"]["metrics"]["5"]["files"]]
        losses = [row["iid"] for row in subset if row["arms"]["dual"]["metrics"]["5"]["files"]
                  < row["arms"]["global"]["metrics"]["5"]["files"]]
        g["paired_at5"] = {"dual_wins": wins, "dual_losses": losses, "ties": len(subset)-len(wins)-len(losses)}
        g["changed_read_sets"] = sum(set(row["arms"]["dual"]["reads"]) != set(row["arms"]["global"]["reads"])
                                     for row in subset)
        result["groups"][group] = g
    m.save(out / "summary.json", result)
    return result


def verify(out):
    manifest = load(out / "manifest.json")
    records = m.rows(out / "rows.jsonl")
    assert {row["iid"] for row in records} == set(manifest["iids"])
    events, starts = m.rows(out / "requests.jsonl"), m.rows(out / "started.jsonl")
    assert len({e["request_id"] for e in events}) == len(events)
    assert {e["request_id"] for e in events} == {e["request_id"] for e in starts}
    assert len(events) <= 3 * len(records) + sum(e["status"] == "rate_limited" for e in events)
    originals, _, _, _ = m.corpus()
    assert digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    registry = {(entry["run"], entry["event"]["request_id"]): entry["event"] for entry in prior_events()}
    current_run = str(out.relative_to(ROOT)).replace("\\", "/")
    registry.update({(current_run, e["request_id"]): e for e in events})
    replies = 0
    for row in records:
        iid = row["iid"]
        prepared = load(out / "inputs" / (iid + ".json"))
        assert prepared["source_055_input_sha256"] == digest(OLD_INPUTS / (iid + ".json"))
        assert set(prepared["online"]) == {"issue", "seeds", "seed_evidence", "cards"}
        assert prepared["prompt"] == plan_prompt(prepared["online"], prepared["actions"])
        execution = load(out / "inputs" / (iid + "-execution.json"))
        plan_event = row["plan_reply"]["event"]
        if plan_event["status"] == "ok":
            parsed = m.json_object(plan_event["text"])
            try:
                expected_queries = m.queries(parsed)
            except ValueError:
                expected_queries = []
            try:
                expected_directed, bad_paths = directed_paths(parsed, prepared["actions"])
            except ValueError:
                expected_directed, bad_paths = [], 0
            assert execution["queries"] == expected_queries and execution["directed"] == expected_directed
            assert execution["invalid_directed_paths"] == bad_paths
        else:
            assert execution["queries"] == execution["directed"] == []
        expected_reads = allocate(execution["global_rank"], execution["directed"], prepared["online"]["seeds"])
        for reply, prompt in [(row["plan_reply"], prepared["prompt"])] + [
                (row["arms"][arm]["reply"], load(out / "inputs" / (iid + "-" + arm + ".json"))["prompt"])
                for arm in ARMS]:
            event = reply["event"]
            assert registry[reply["run"], event["request_id"]] == event
            assert event["iid"] == iid and event["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
            replies += 1
        for arm in ARMS:
            a = row["arms"][arm]
            final_input = load(out / "inputs" / (iid + "-" + arm + ".json"))
            assert a["reads"] == expected_reads[arm] == final_input["reads"]
            assert len(a["reads"]) <= 3 and len(set(a["reads"])) == len(a["reads"])
            assert not set(a["reads"]) & set(prepared["online"]["seeds"])
            assert final_input["cards"][:len(prepared["online"]["cards"])] == prepared["online"]["cards"]
            assert len(final_input["cards"]) <= 96
            assert all(len(x["source"].splitlines()) <= 14 for x in final_input["inspected"])
            assert r.final_prompt(prepared["online"], final_input["inspected"], final_input["cards"])[0] == final_input["prompt"]
            expected = []
            event = a["reply"]["event"]
            if event["status"] == "ok":
                parsed = m.json_object(event["text"])
                items = parsed.get("files", [])
                if isinstance(items, list):
                    for item in items[:10]:
                        cid = item.get("id") if isinstance(item, dict) else item
                        if type(cid) is int and 1 <= cid <= len(final_input["cards"]):
                            path = final_input["cards"][cid-1]["path"]
                            if path not in expected:
                                expected.append(path)
            assert a["ranking"] == expected
            gold = set(originals[iid]["gold_files"]) - set(originals[iid]["files"][:10])
            for k in (1, 3, 5, 10):
                selected = set(a["ranking"][:k])
                assert a["metrics"][str(k)]["files"] == len(selected & gold)
                assert a["metrics"][str(k)]["functions"] == sum(key[0] in selected for key in originals[iid]["gold_keys"]
                    if key[0] not in originals[iid]["files"][:10])
    result = {"status": "PASS", "tasks": len(records), "logical_replies_checked": replies,
              "actual_requests": len(events), "frozen_s1_unchanged": True, "finished_at": stamp()}
    m.save(out / "verification.json", result)
    return result


def run(out):
    assert load(out / "preflight.json")["status"] == "PASS"
    manifest = load(out / "manifest.json")
    assert manifest["settings"] == SETTINGS
    assert all(digest(ROOT / path) == value for path, value in manifest["dependencies"].items())
    assert digest(PROTOCOL) == manifest["protocol_sha256"]
    assert digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    for entry in load(out / "reuse-registry.json")["sources"]:
        assert digest(ROOT / entry["run"] / "requests.jsonl") == entry["requests_sha256"]
    if (out / "completion.json").exists() and load(out / "completion.json")["status"] == "complete":
        verify(out)
        return
    originals, issues, snapshots, _ = m.corpus()
    groups = manifest["groups"]
    registry = prior_events()
    done = {row["iid"]: row for row in m.rows(out / "rows.jsonl")}
    client = m.Client(out)
    cache_path = out / "derived-cache.sqlite3"
    started, peak = time.monotonic(), m.coverage.memguard.rss_mb()
    try:
        cache_uri = cache_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(cache_uri, uri=True)) as cache:
            for number, iid in enumerate(groups["union"], 1):
                if iid in done:
                    continue
                prepared = load(out / "inputs" / (iid + ".json"))
                online = prepared["online"]
                assert prepared["snapshot_id"] == snapshots[iid]
                assert online["issue"] == issues[iid]["problem_statement"]
                assert online["seeds"] == originals[iid]["files"][:10]
                parsed, plan_reply, plan_error = resolve(client, out, iid, "plan", prepared["prompt"], registry)
                errors, queries, directed, bad_paths = {}, [], [], 0
                if plan_error:
                    errors["plan"] = plan_error
                else:
                    try:
                        queries = m.queries(parsed)
                    except ValueError as exc:
                        errors["queries"] = str(exc)
                    try:
                        directed, bad_paths = directed_paths(parsed, prepared["actions"])
                    except ValueError as exc:
                        errors["directed"] = str(exc)
                identity = db.execute("SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?", (snapshots[iid],)).fetchone()
                assert identity == (issues[iid]["repo"], issues[iid]["base_commit"])
                index = r.RelationIndex(db, cache, snapshots[iid], readonly_cache=True)
                try:
                    assert index.actions(online)[0] == prepared["actions"]
                    global_rank = index.execute_queries(queries, online["seeds"])
                    allocations = allocate(global_rank, directed, online["seeds"])
                    execution = {"queries": queries, "directed": directed, "invalid_directed_paths": bad_paths,
                                 "global_rank": global_rank, "allocations": allocations, "plan_errors": errors}
                    r.persist(out / "inputs" / (iid + "-execution.json"), execution)
                    for arm in ARMS:
                        cards, inspected, reachable = index.expansion(online, allocations[arm])
                        prompt, stripped = r.final_prompt(online, inspected, cards)
                        r.persist(out / "inputs" / (iid + "-" + arm + ".json"), {
                            "prompt": prompt, "cards": cards, "inspected": inspected,
                            "reachable": sorted(reachable), "reads": allocations[arm], "stripped_lines": stripped})
                    peak = max(peak, m.coverage.memguard.rss_mb())
                finally:
                    index.close()
                    del index
                    gc.collect()
                arms = {}
                order = ARMS if int(sha256(iid.encode()).hexdigest(), 16) % 2 == 0 else ARMS[::-1]
                for arm in order:
                    final_input = load(out / "inputs" / (iid + "-" + arm + ".json"))
                    parsed, reply, choice_error = resolve(client, out, iid, arm + "_select", final_input["prompt"], registry)
                    arm_errors = dict(errors)
                    ranking, invalid = [], 0
                    if choice_error:
                        arm_errors["select"] = choice_error
                    else:
                        try:
                            ranking, invalid = m.selection(parsed, final_input["cards"])
                        except ValueError as exc:
                            arm_errors["select"] = str(exc)
                    # Labels first enter here, after all prompts/execution have been frozen.
                    a = {"reads": final_input["reads"], "ranking": ranking, "reply": reply,
                         "metrics": m.score(ranking, originals[iid]), "invalid_final_ids": invalid,
                         "errors": arm_errors, "read_source_lines": sum(len(x["source"].splitlines()) for x in final_input["inspected"]),
                         "sets": r.outcome_sets(originals[iid], online, final_input["reads"],
                                                set(final_input["reachable"]), final_input["cards"], ranking)}
                    m.save(out / "decisions" / (iid + "-" + arm + ".json"), a)
                    arms[arm] = a
                seeds = set(online["seeds"])
                row = {"iid": iid, "missed_files": len(set(originals[iid]["gold_files"]) - seeds),
                       "missed_functions": sum(key[0] not in seeds for key in originals[iid]["gold_keys"]),
                       "plan_reply": plan_reply, "invalid_directed_paths": bad_paths, "arms": arms}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
                gc.collect()
                m.coverage.memguard.check(2400, iid)
                m.append(out / "resources.jsonl", {"iid": iid, "rss_mb": m.coverage.memguard.rss_mb(),
                         "sampled_peak_rss_mb": peak, "pool_cache": len(m.coverage.Pool._cache)})
                summarize(out, list(done.values()), groups)
                print(f"{number}/36 {iid} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    finally:
        client.close()
    result = summarize(out, [done[iid] for iid in groups["union"]], groups)
    result.update(wall_s_this_invocation=round(time.monotonic()-started, 3), sampled_peak_rss_mb=round(peak, 1))
    m.save(out / "summary.json", result)
    verification = verify(out)
    assert cache_path.resolve().parent == out.resolve() and out.resolve().is_relative_to(BASE.resolve())
    cache_path.unlink(missing_ok=True)
    m.save(out / "completion.json", {"status": "complete", "finished_at": stamp(),
           "tasks": len(done), "verification": verification["status"], "actual_requests": result["actual_requests"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "verify"))
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    out = BASE / args.run_id
    if args.mode == "prepare":
        prepare(out)
    elif args.mode == "verify":
        print(json.dumps(verify(out)), flush=True)
    else:
        try:
            run(out)
        except BaseException as exc:
            m.save(out / "completion.json", {"status": "failed", "finished_at": stamp(),
                   "error_type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc()})
            raise


if __name__ == "__main__":
    main()
