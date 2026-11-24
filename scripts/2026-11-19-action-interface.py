"""057: executable read keys, an automatic Qwen gate, then matched branch reads."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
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
spec = importlib.util.spec_from_file_location("dual056_for057", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
m, r = d.m, d.r
BASE = ROOT / "runs/s2-recovery/057-action-interface"
PRIOR = d.BASE / "20261119-dual36"
PROTOCOL = ROOT / "experiments/057-action-interface/README.md"
DEPENDENCIES = [Path(__file__).resolve()] + d.DEPENDENCIES


def option_map(online, actions):
    seeds = set(online["seeds"])
    assert not seeds & {a["path"] for a in actions}
    result = {"READ::" + a["path"]: a for a in actions}
    assert len(result) == len(actions)
    return result


def plan_prompt(online, actions):
    options = {key: {"via_already_read": a["from"], "relationship": a["direction"],
                        "imported_name": a["name"], "evidence_line": a["line"],
                        "import_statement": a["source"], "symbols": a["symbols"]}
               for key, a in option_map(online, actions).items()}
    context = [{"already_read_file": x["path"], "symbols": x.get("symbols", []), "source": x["source"]}
               for x in online["seed_evidence"]]
    instruction = (
        "Choose executable NEXT SOURCE-READING ACTIONS to investigate this issue. "
        "ALREADY_READ contains evidence already obtained; those files cannot be read again in this step. "
        "Do not return files merely because they are relevant or likely to need edits. "
        "For the DIRECTED branch, copy up to THREE distinct complete READ:: keys from NEW_READ_OPTIONS "
        "into read_keys, in priority order. Every key names the NEW target file to read. "
        "via_already_read names the old context file and is never a selectable target. "
        "imports means the context file imports the target; imported_by means the target imports context. "
        "Use symbols and actual import statements to choose informative next reads. "
        "A relation alone does not prove fault. Return [] when no listed action is useful. "
        "For the GLOBAL branch, propose up to THREE targeted repository searches to check a specific behavior "
        "or code clue. Identifiers must be grounded in the issue or code; semantic terms may describe inferred "
        "implementation. Do not repeat broad issue wording. Both branches share THREE additional source reads. "
        "Return one JSON object with read_keys (a list of exact listed strings) and queries (a list of objects "
        "with terms of at most twelve words, identifiers as strings, and reason of at most twelve words). "
        "Do not output target paths without their READ:: prefix, numeric IDs, or additional edit-file lists.\n")
    prompt = instruction + json.dumps({"issue": online["issue"], "ALREADY_READ": context,
                                      "NEW_READ_OPTIONS": options}, ensure_ascii=False)
    assert m.estimate(prompt) <= 22000
    return prompt


def parse_actions(parsed, online, actions):
    values = parsed.get("read_keys")
    if not isinstance(values, list):
        return [], {"structure_error": True, "proposals": 0, "valid": 0, "invalid": 1,
                    "duplicate": 0, "over_limit": 0, "rejected": []}
    mapping = option_map(online, actions)
    paths, seen, rejected, duplicate = [], set(), [], 0
    for value in values[:3]:
        if not isinstance(value, str) or value not in mapping:
            rejected.append(value)
        elif value in seen:
            duplicate += 1
        else:
            seen.add(value)
            paths.append(mapping[value]["path"])
    over_limit = max(0, len(values)-3)
    return paths, {"structure_error": False, "proposals": len(values), "valid": len(paths),
                   "invalid": len(rejected)+duplicate+over_limit, "duplicate": duplicate,
                   "over_limit": over_limit, "rejected": rejected}


def fixtures():
    online = {"issue": "find validation", "seeds": ["pkg/initial.py"],
              "seed_evidence": [{"path": "pkg/initial.py", "source": "from pkg.target import validate"}]}
    action = {"path": "pkg/target.py", "from": "pkg/initial.py", "direction": "imports",
              "name": "pkg.target", "line": 1, "source": "from pkg.target import validate", "symbols": ["validate"]}
    prompt = plan_prompt(online, [action])
    shown = json.loads(prompt.split("\n", 1)[1])
    assert set(shown["NEW_READ_OPTIONS"]) == {"READ::pkg/target.py"}
    assert shown["ALREADY_READ"][0]["already_read_file"] == "pkg/initial.py"
    for invalid in ("READ::pkg/initial.py", "pkg/target.py", "READ::missing.py", 1, True, {"path": "pkg/target.py"}):
        paths, audit = parse_actions({"read_keys": [invalid]}, online, [action])
        assert paths == [] and audit["invalid"] == 1
    paths, audit = parse_actions({"read_keys": ["READ::pkg/target.py"]}, online, [action])
    assert paths == ["pkg/target.py"] and audit["invalid"] == 0
    paths, audit = parse_actions({"read_keys": ["READ::pkg/target.py"]*2}, online, [action])
    assert paths == ["pkg/target.py"] and audit["duplicate"] == 1
    assert parse_actions({"read_keys": ["READ::pkg/target.py"]*4}, online, [action])[1]["over_limit"] == 1
    assert parse_actions({"read_keys": []}, online, [action])[1]["invalid"] == 0
    assert parse_actions({}, online, [action])[1]["structure_error"]
    assert d.allocate(["a", "b", "c"], ["pkg/target.py"], online["seeds"])["dual"] == ["a", "b", "pkg/target.py"]


def registry():
    assert d.load(PRIOR / "completion.json")["status"] == "complete"
    old = d.load(PRIOR / "manifest.json")
    assert old["settings"] == d.SETTINGS
    assert old["dependencies"]["scripts/2026-11-19-cross-file-search.py"] == d.digest(d.DEPENDENCIES[2])
    return d.prior_events() + [{"run": str(PRIOR.relative_to(ROOT)).replace("\\", "/"), "event": e}
                              for e in m.rows(PRIOR / "requests.jsonl")]


def prepare(out):
    fixtures()
    old = d.load(PRIOR / "manifest.json")
    assert d.load(PRIOR / "preflight.json")["status"] == "PASS"
    assert d.load(PRIOR / "verification.json")["status"] == "PASS"
    assert old["frozen_s1_sha256"] == d.digest(m.FROZEN)
    assert all(d.digest(ROOT / path) == value for path, value in old["dependencies"].items())
    groups = old["groups"]
    gate_iids = sorted(groups["union"], key=lambda iid: sha256(("057-action-gate-v1:"+iid).encode()).hexdigest())[:6]
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    (out / "decisions").mkdir(exist_ok=True)
    (out / "planner-replies").mkdir(exist_ok=True)
    sources = [d.OLD_PRIMARY, d.OLD_MECHANICAL, PRIOR]
    manifest = {"experiment": "057-action-interface", "groups": groups, "iids": groups["union"],
                "gate_iids": gate_iids, "gate": {"invalid_max": 0, "nonempty_min": 5, "tasks": 6},
                "settings": d.SETTINGS, "dependencies": {str(p.relative_to(ROOT)).replace("\\", "/"): d.digest(p)
                                                         for p in DEPENDENCIES},
                "protocol_sha256": d.digest(PROTOCOL), "frozen_s1_sha256": old["frozen_s1_sha256"],
                "prior_manifest_sha256": d.digest(PRIOR / "manifest.json"),
                "prior_preflight_sha256": d.digest(PRIOR / "preflight.json"),
                "prior_verification_sha256": d.digest(PRIOR / "verification.json"),
                "registry_sources": {str(p.relative_to(ROOT)).replace("\\", "/"): d.digest(p / "requests.jsonl") for p in sources},
                "actual_request_cap_without_retries": 108}
    r.persist(out / "manifest.json", manifest)
    r.persist(out / "protocol-snapshot.json", {"text": PROTOCOL.read_text(encoding="utf-8"), "sha256": d.digest(PROTOCOL)})
    for path in dict.fromkeys(DEPENDENCIES):
        target = out / path.name
        if target.exists():
            assert target.read_bytes() == path.read_bytes()
        else:
            target.write_bytes(path.read_bytes())
    for iid in manifest["iids"]:
        prior = d.load(PRIOR / "inputs" / (iid+".json"))
        online, actions = prior["online"], prior["actions"]
        prompt = plan_prompt(online, actions)
        r.persist(out / "inputs" / (iid+".json"), {"online": online, "actions": actions,
                  "snapshot_id": prior["snapshot_id"], "prompt": prompt,
                  "source_056_input_sha256": d.digest(PRIOR / "inputs" / (iid+".json")),
                  "prompt_sha256": sha256(prompt.encode()).hexdigest(), "estimate": m.estimate(prompt)})
    registry()
    m.save(out / "preflight.json", {"status": "PASS", "tasks": 36, "fixtures": "PASS", "api_requests": 0,
           "reused_source_witnesses": d.load(PRIOR / "preflight.json")["source_witnesses"],
           "max_plan_estimate": max(d.load(out / "inputs" / (iid+".json"))["estimate"] for iid in manifest["iids"])})
    print(json.dumps(d.load(out / "preflight.json")), flush=True)


def request_plan(client, out, iid, history):
    prepared = d.load(out / "inputs" / (iid+".json"))
    assert prepared["prompt"] == plan_prompt(prepared["online"], prepared["actions"])
    assert prepared["prompt_sha256"] == sha256(prepared["prompt"].encode()).hexdigest()
    parsed, reply, error = d.resolve(client, out, iid, "plan", prepared["prompt"], history)
    paths, audit = parse_actions(parsed, prepared["online"], prepared["actions"])
    try:
        if not isinstance(parsed.get("queries"), list) or len(parsed["queries"]) > 3:
            raise ValueError("queries must be present as a list of at most three requests")
        queries, query_error = m.queries(parsed), None
    except ValueError as exc:
        queries, query_error = [], str(exc)
    value = {"reply": reply, "error": error, "queries": queries, "query_error": query_error,
             "directed": paths, "audit": audit}
    m.save(out / "planner-replies" / (iid+".json"), value)
    return value


def interface_summary(out, records):
    planned = [d.load(path) for path in sorted((out / "planner-replies").glob("*.json"))]
    result = {"planned_tasks": len(planned), "proposals": sum(x["audit"]["proposals"] for x in planned),
              "valid": sum(x["audit"]["valid"] for x in planned),
              "invalid": sum(x["audit"]["invalid"] for x in planned),
              "nonempty_tasks": sum(bool(x["directed"]) for x in planned),
              "plan_failures": sum(bool(x["error"] or x["query_error"]) for x in planned),
              "completed_tasks": len(records), "branch_statuses": dict(Counter(x["branch_status"] for x in records)),
              "changed_read_sets": sum(set(x["arms"]["global"]["reads"]) != set(x["arms"]["dual"]["reads"]) for x in records)}
    m.save(out / "interface-audit.json", result)
    return result


def verify(out, manifest, records):
    events, starts = m.rows(out / "requests.jsonl"), m.rows(out / "started.jsonl")
    assert {e["request_id"] for e in events} == {e["request_id"] for e in starts}
    assert len({e["request_id"] for e in events}) == len(events)
    assert len(events) <= 108 + sum(e["status"] == "rate_limited" for e in events)
    assert {row["iid"] for row in records} == set(manifest["iids"])
    assert d.digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    lookup = {(entry["run"], entry["event"]["request_id"]): entry["event"] for entry in registry()}
    lookup.update({(str(out.relative_to(ROOT)).replace("\\", "/"), e["request_id"]): e for e in events})
    originals, _, _, _ = m.corpus()
    for row in records:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid+".json"))
        assert d.digest(PRIOR / "inputs" / (iid+".json")) == p["source_056_input_sha256"]
        assert set(p["online"]) == {"issue", "seeds", "seed_evidence", "cards"}
        assert p["prompt"] == plan_prompt(p["online"], p["actions"])
        plan = d.load(out / "planner-replies" / (iid+".json"))
        pe = plan["reply"]["event"]
        if pe["status"] == "ok":
            parsed = m.json_object(pe["text"])
            paths, audit = parse_actions(parsed, p["online"], p["actions"])
            assert paths == plan["directed"] and audit == plan["audit"]
            if not plan["query_error"]:
                assert plan["queries"] == m.queries(parsed)
        execution = d.load(out / "inputs" / (iid+"-execution.json"))
        assert execution["directed"] == plan["directed"] and execution["queries"] == plan["queries"]
        assert execution["allocations"] == d.allocate(execution["global_rank"], plan["directed"], p["online"]["seeds"])
        checks = [(row["plan_reply"], p["prompt"])]
        for arm in d.ARMS:
            a = row["arms"][arm]
            final = d.load(out / "inputs" / (iid+"-"+arm+".json"))
            checks.append((a["reply"], final["prompt"]))
            assert a["reads"] == execution["allocations"][arm] == final["reads"]
            assert len(a["reads"]) <= 3 and not set(a["reads"]) & set(p["online"]["seeds"])
            assert final["cards"][:len(p["online"]["cards"])] == p["online"]["cards"]
            assert len(final["cards"]) <= 96 and all(len(x["source"].splitlines()) <= 14 for x in final["inspected"])
            assert final["prompt"] == r.final_prompt(p["online"], final["inspected"], final["cards"])[0]
            expected = []
            e = a["reply"]["event"]
            if e["status"] == "ok":
                values = m.json_object(e["text"]).get("files", [])
                if isinstance(values, list):
                    for item in values[:10]:
                        cid = item.get("id") if isinstance(item, dict) else item
                        if type(cid) is int and 1 <= cid <= len(final["cards"]):
                            target = final["cards"][cid-1]["path"]
                            if target not in expected:
                                expected.append(target)
            assert a["ranking"] == expected
            gold = set(originals[iid]["gold_files"]) - set(p["online"]["seeds"])
            for k in (1, 3, 5, 10):
                assert a["metrics"][str(k)]["files"] == len(gold & set(expected[:k]))
                assert a["metrics"][str(k)]["functions"] == sum(key[0] in expected[:k]
                    for key in originals[iid]["gold_keys"] if key[0] not in p["online"]["seeds"])
        for reply, prompt in checks:
            e = reply["event"]
            assert lookup[reply["run"], e["request_id"]] == e
            assert e["iid"] == iid and e["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
        gc.collect()
        m.coverage.memguard.check(2400, iid)
    result = {"status": "PASS", "tasks": len(records), "actual_requests": len(events),
              "gate": d.load(out / "gate.json")["status"], "frozen_s1_unchanged": True}
    assert result["gate"] == "PASS"
    gate_plans = [d.load(out / "planner-replies" / (iid+".json")) for iid in manifest["gate_iids"]]
    assert len(gate_plans) == 6 and all(not x["audit"]["invalid"] and not x["error"] and not x["query_error"] for x in gate_plans)
    assert sum(bool(x["directed"]) for x in gate_plans) >= 5
    m.save(out / "verification.json", result)


def run(out):
    assert d.load(out / "preflight.json")["status"] == "PASS"
    manifest = d.load(out / "manifest.json")
    assert manifest["settings"] == d.SETTINGS
    assert all(d.digest(ROOT / path) == value for path, value in manifest["dependencies"].items())
    assert d.digest(PROTOCOL) == manifest["protocol_sha256"]
    assert d.digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    assert d.digest(PRIOR / "manifest.json") == manifest["prior_manifest_sha256"]
    assert d.digest(PRIOR / "preflight.json") == manifest["prior_preflight_sha256"]
    assert d.digest(PRIOR / "verification.json") == manifest["prior_verification_sha256"]
    assert all(d.digest(ROOT / folder / "requests.jsonl") == value for folder, value in manifest["registry_sources"].items())
    if (out / "completion.json").exists():
        status = d.load(out / "completion.json")["status"]
        if status in ("complete", "gate_failed"):
            return
    history = registry()
    client = m.Client(out)
    begin, peak = time.monotonic(), m.coverage.memguard.rss_mb()
    try:
        gate_rows = [request_plan(client, out, iid, history) for iid in manifest["gate_iids"]]
        gate = {"status": "PASS", "tasks": len(gate_rows),
                "invalid": sum(x["audit"]["invalid"] for x in gate_rows),
                "nonempty": sum(bool(x["directed"]) for x in gate_rows),
                "failures": sum(bool(x["error"] or x["query_error"]) for x in gate_rows),
                "iids": manifest["gate_iids"], "finished_at": d.stamp()}
        if gate["invalid"] or gate["nonempty"] < 5 or gate["failures"]:
            gate["status"] = "FAIL"
        m.save(out / "gate.json", gate)
        interface_summary(out, [])
        if gate["status"] != "PASS":
            m.save(out / "completion.json", {"status": "gate_failed", "gate": gate, "finished_at": d.stamp(),
                   "actual_requests": len(client.events), "known_tokens": sum((e.get("prompt_tokens") or 0)
                       + (e.get("completion_tokens") or 0) for e in client.events)})
            return
        originals, issues, snapshots, _ = m.corpus()
        done = {x["iid"]: x for x in m.rows(out / "rows.jsonl")}
        cache_path = out / "derived-cache.sqlite3"
        with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(cache_path)) as cache:
            cache.execute("CREATE TABLE IF NOT EXISTS stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
            for number, iid in enumerate(manifest["iids"], 1):
                if iid in done:
                    continue
                p = d.load(out / "inputs" / (iid+".json"))
                online = p["online"]
                assert online["seeds"] == originals[iid]["files"][:10]
                assert online["issue"] == issues[iid]["problem_statement"]
                assert p["snapshot_id"] == snapshots[iid]
                plan = request_plan(client, out, iid, history)
                common_errors = {key: value for key, value in (("plan", plan["error"]), ("queries", plan["query_error"])) if value}
                identity = db.execute("SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?", (snapshots[iid],)).fetchone()
                assert identity == (issues[iid]["repo"], issues[iid]["base_commit"])
                index = r.RelationIndex(db, cache, snapshots[iid])
                try:
                    assert index.actions(online)[0] == p["actions"]
                    global_rank = index.execute_queries(plan["queries"], online["seeds"])
                    allocations = d.allocate(global_rank, plan["directed"], online["seeds"])
                    r.persist(out / "inputs" / (iid+"-execution.json"), {"global_rank": global_rank,
                              "queries": plan["queries"], "directed": plan["directed"], "allocations": allocations})
                    for arm in d.ARMS:
                        cards, inspected, reachable = index.expansion(online, allocations[arm])
                        prompt, stripped = r.final_prompt(online, inspected, cards)
                        r.persist(out / "inputs" / (iid+"-"+arm+".json"), {"prompt": prompt, "cards": cards,
                                  "inspected": inspected, "reads": allocations[arm], "reachable": sorted(reachable),
                                  "stripped_lines": stripped})
                    peak = max(peak, m.coverage.memguard.rss_mb())
                finally:
                    index.close()
                    del index
                    gc.collect()
                arms = {}
                order = d.ARMS if int(sha256(iid.encode()).hexdigest(), 16) % 2 == 0 else d.ARMS[::-1]
                for arm in order:
                    final = d.load(out / "inputs" / (iid+"-"+arm+".json"))
                    parsed, reply, error = d.resolve(client, out, iid, arm+"_select", final["prompt"], history)
                    errors = dict(common_errors)
                    if arm == "dual" and plan["audit"]["invalid"]:
                        errors["directed"] = "Rejected action keys: " + str(plan["audit"]["invalid"])
                    ranking, invalid = [], 0
                    if error:
                        errors["select"] = error
                    else:
                        try:
                            ranking, invalid = m.selection(parsed, final["cards"])
                        except ValueError as exc:
                            errors["select"] = str(exc)
                    # No labels enter planning, retrieval, action parsing, or prompt creation.
                    a = {"reads": final["reads"], "ranking": ranking, "reply": reply, "errors": errors,
                         "invalid_final_ids": invalid, "metrics": m.score(ranking, originals[iid]),
                         "read_source_lines": sum(len(x["source"].splitlines()) for x in final["inspected"]),
                         "sets": r.outcome_sets(originals[iid], online, final["reads"], set(final["reachable"]), final["cards"], ranking)}
                    m.save(out / "decisions" / (iid+"-"+arm+".json"), a)
                    arms[arm] = a
                state = ("invalid" if plan["audit"]["invalid"] or plan["error"] else "no_action" if not plan["directed"]
                         else "changed" if set(allocations["global"]) != set(allocations["dual"]) else "overlap")
                seeds = set(online["seeds"])
                row = {"iid": iid, "plan_reply": plan["reply"], "arms": arms, "branch_status": state,
                       "action_audit": plan["audit"], "invalid_directed_paths": plan["audit"]["invalid"],
                       "missed_files": len(set(originals[iid]["gold_files"])-seeds),
                       "missed_functions": sum(key[0] not in seeds for key in originals[iid]["gold_keys"])}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
                gc.collect()
                m.coverage.memguard.check(2400, iid)
                m.append(out / "resources.jsonl", {"iid": iid, "rss_mb": m.coverage.memguard.rss_mb(),
                         "sampled_peak_rss_mb": peak, "pool_cache": len(m.coverage.Pool._cache)})
                d.summarize(out, list(done.values()), manifest["groups"])
                interface_summary(out, list(done.values()))
                print(f"{number}/36 {iid} state={state} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-begin:.1f}s", flush=True)
        rows = [done[iid] for iid in manifest["iids"]]
        summary = d.summarize(out, rows, manifest["groups"])
        summary.update(wall_s_this_invocation=round(time.monotonic()-begin, 3), sampled_peak_rss_mb=round(peak, 1))
        m.save(out / "summary.json", summary)
        verify(out, manifest, rows)
        assert cache_path.resolve().parent == out.resolve() and out.resolve().is_relative_to(BASE.resolve())
        cache_path.unlink(missing_ok=True)
        m.save(out / "completion.json", {"status": "complete", "finished_at": d.stamp(),
               "actual_requests": summary["actual_requests"], "tasks": len(rows), "verification": "PASS"})
    finally:
        client.close()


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
        verify(out, d.load(out / "manifest.json"), m.rows(out / "rows.jsonl"))
    else:
        try:
            run(out)
        except BaseException as exc:
            m.save(out / "completion.json", {"status": "failed", "finished_at": d.stamp(),
                   "error_type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc()})
            raise


if __name__ == "__main__":
    main()
