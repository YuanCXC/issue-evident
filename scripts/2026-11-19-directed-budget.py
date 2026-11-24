"""058: one Qwen scoring call; isolate independent versus merged read budgets."""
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
spec = importlib.util.spec_from_file_location("dual056_for058", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
r, m = d.r, d.m
BASE = ROOT / "runs/s2-recovery/058-directed-budget"
PRIOR = d.BASE / "20261119-dual36"
KEY_PRIOR = ROOT / "runs/s2-recovery/057-action-interface/20261119-key36"
PROTOCOL = ROOT / "experiments/058-directed-budget/README.md"
DEPENDENCIES = [Path(__file__).resolve()] + d.DEPENDENCIES
ARMS = ("independent", "merged", "mechanical")
READ_CAP, LINE_CAP = 3, 42


def fixture_tests():
    candidates = [
        {"id": 1, "path": "a", "origins": [1], "cost": 14},
        {"id": 2, "path": "b", "origins": [1], "cost": 14},
        {"id": 3, "path": "c", "origins": [2], "cost": 14},
        {"id": 4, "path": "d", "origins": [3], "cost": 14}]
    scores = {1: 4, 2: 3, 3: 2, 4: 1}
    assert allocate(candidates, scores, "independent") == ["a", "b", "c"]
    assert allocate(candidates, scores, "merged") == ["a", "c", "d"]
    assert allocate(candidates[:2], scores, "merged") == ["a"]
    assert objective([{"id": 1, "origins": [1, 2]}], {1: 4}) == 4
    assert objective([{"id": 1, "origins": [1, 2]}]*2, {1: 4}) == 4
    assert allocate(candidates, {}, "merged") == []
    assert allocate(candidates, {}, "independent") == []
    assert allocate(candidates, {}, "mechanical") == ["a", "b", "c"]
    cheaper = [dict(candidates[0], cost=14), dict(candidates[1], cost=7)]
    assert allocate(cheaper, {1: 4, 2: 3}, "independent") == ["b", "a"]
    large = [dict(candidates[0], cost=43)] + candidates[1:]
    assert "a" not in allocate(large, scores, "independent")
    assert "a" not in allocate(large, scores, "merged")
    assert parse_scores({"scores": [{"id": 1, "score": 4}]}, candidates)[0] == {1: 4}
    for value in ({"id": True, "score": 4}, {"id": 1, "score": True},
                  {"id": 1, "score": 4.0}, {"id": 0, "score": 3},
                  {"id": 99, "score": 3}, {"id": 1, "score": 0}, "a"):
        assert parse_scores({"scores": [value]}, candidates)[1]["invalid"] == 1
    assert parse_scores({}, candidates)[1]["structure_error"]
    assert parse_scores({"scores": []}, candidates)[1]["invalid"] == 0
    assert parse_scores({"scores": [{"id": 1, "score": 3}]*2}, candidates)[1]["invalid"] == 1
    assert parse_scores({"scores": [{"id": 1, "score": 3}]*13}, candidates)[1]["over_limit"] == 1


def objective(chosen, scores):
    coverage = {}
    for c in chosen:
        weight = scores.get(c["id"], 0) / len(c["origins"])
        for seed in c["origins"]:
            coverage[seed] = max(coverage.get(seed, 0), weight)
    return sum(coverage.values())


def allocate(candidates, scores, arm):
    assert arm in ARMS
    chosen, spent = [], 0
    available = list(candidates)
    if arm == "mechanical":
        for c in available:
            if len(chosen) < READ_CAP and spent+c["cost"] <= LINE_CAP:
                chosen.append(c)
                spent += c["cost"]
    elif arm == "independent":
        available.sort(key=lambda c: (-scores.get(c["id"], 0)/c["cost"], c["id"]))
        for c in available:
            if scores.get(c["id"], 0) > 0 and len(chosen) < READ_CAP and spent+c["cost"] <= LINE_CAP:
                chosen.append(c)
                spent += c["cost"]
    else:
        while available and len(chosen) < READ_CAP:
            before = objective(chosen, scores)
            feasible = [(objective(chosen+[c], scores)-before, c) for c in available
                        if spent+c["cost"] <= LINE_CAP and scores.get(c["id"], 0) > 0]
            if not feasible:
                break
            gain, candidate = min(feasible, key=lambda pair: (-pair[0]/pair[1]["cost"], pair[1]["id"]))
            if gain <= 1e-12:
                break
            chosen.append(candidate)
            spent += candidate["cost"]
            available = [c for c in available if c["id"] != candidate["id"]]
    paths = [c["path"] for c in chosen]
    assert len(paths) == len(set(paths)) <= READ_CAP and spent <= LINE_CAP
    return paths


def parse_scores(parsed, candidates):
    values = parsed.get("scores")
    if not isinstance(values, list):
        return {}, {"structure_error": True, "proposals": 0, "invalid": 1, "over_limit": 0, "valid": 0}
    allowed = {c["id"] for c in candidates}
    result, invalid = {}, 0
    for value in values[:12]:
        cid = value.get("id") if isinstance(value, dict) else None
        score = value.get("score") if isinstance(value, dict) else None
        if type(cid) is not int or cid not in allowed or cid in result or type(score) is not int or not 1 <= score <= 4:
            invalid += 1
        else:
            result[cid] = score
    over = max(0, len(values)-12)
    return result, {"structure_error": False, "proposals": len(values), "invalid": invalid+over,
                    "over_limit": over, "valid": len(result)}


def plan_prompt(online, candidates):
    instruction = (
        "Score NEW neighboring target files worth reading to investigate this issue. This task ONLY scores "
        "the supplied targets; do not generate search queries, file paths, or navigation plans. "
        "Already-read files provide context and are not selectable. Each target has a numeric id and real "
        "import evidence from one or more already-read files. imports means seed imports target; imported_by "
        "means target imports seed. Relation count alone is not evidence of fault or usefulness. "
        "Use the issue and source clues to return at most TWELVE DISTINCT listed target ids, with integer "
        "score 1 (weak) through 4 (strong), for their value as next source reads. Missing targets score zero. "
        "Return an empty list if no listed read is useful. Read priority is not a final edit prediction. "
        'Return only {"scores":[{"id":1,"score":4}]}.\n')
    compact = [{"id": c["id"], "target": c["path"], "symbols": c["symbols"],
                "source_line_cost": c["cost"], "relations": c["relations"]} for c in candidates]
    context = [{"seed": i, "path": p, "source": next(x["source"] for x in online["seed_evidence"] if x["path"] == p)}
               for i, p in enumerate(online["seeds"], 1)]
    prompt = instruction + json.dumps({"issue": online["issue"], "already_read": context,
                                      "new_targets": compact}, ensure_ascii=False)
    assert m.estimate(prompt) <= 22000
    return prompt


def build_candidates(index, online, actions):
    terms = m.coverage.tokenize_text(online["issue"])
    candidates, witnesses = [], []
    for cid, old in enumerate(actions, 1):
        target = old["path"]
        relations, origins = [], []
        for sid, start in enumerate(online["seeds"], 1):
            if target in index.links[start]:
                witness = {"from": start, "path": target, **index.witness(start, target)}
                witnesses.append(witness)
                origins.append(sid)
                relations.append({"seed": sid, "direction": witness["direction"], "line": witness["line"],
                                  "statement": witness["source"], "name": witness["name"]})
        assert origins and target not in online["seeds"]
        source = index.evidence(target, terms, 2)
        candidates.append({"id": cid, "path": target, "origins": origins, "relations": relations,
                           "symbols": old["symbols"], "source_sha256": sha256(source.encode()).hexdigest(),
                           "cost": max(1, len(source.splitlines()))})
        assert candidates[-1]["cost"] <= 14
    return candidates, witnesses


def registry():
    result = d.prior_events()
    for folder in (PRIOR, KEY_PRIOR):
        manifest = d.load(folder / "manifest.json")
        assert manifest["settings"] == d.SETTINGS
        assert manifest["dependencies"]["scripts/2026-11-19-cross-file-search.py"] == d.digest(d.DEPENDENCIES[2])
        result += [{"run": str(folder.relative_to(ROOT)).replace("\\", "/"), "event": e}
                   for e in m.rows(folder / "requests.jsonl")]
    return result


def validate_frozen(out):
    manifest = d.load(out / "manifest.json")
    assert manifest["settings"] == d.SETTINGS
    assert all(d.digest(ROOT / path) == value for path, value in manifest["dependencies"].items())
    assert d.digest(PROTOCOL) == manifest["protocol_sha256"]
    assert d.digest(m.FROZEN) == manifest["frozen_s1_sha256"]
    assert all(d.digest(ROOT / path) == value for path, value in manifest["reuse_hashes"].items())
    for iid, value in manifest["input_hashes"].items():
        assert d.digest(out / "inputs" / (iid+".json")) == value
    return manifest


def prepare(out):
    fixture_tests()
    assert d.load(PRIOR / "completion.json")["status"] == "complete"
    assert d.load(PRIOR / "preflight.json")["status"] == "PASS"
    assert d.load(PRIOR / "verification.json")["status"] == "PASS"
    prior = d.load(PRIOR / "manifest.json")
    assert all(d.digest(ROOT/path) == value for path, value in prior["dependencies"].items())
    assert prior["frozen_s1_sha256"] == d.digest(m.FROZEN)
    registry()
    out.mkdir(parents=True, exist_ok=True)
    for name in ("inputs", "plans", "decisions"):
        (out/name).mkdir(exist_ok=True)
    originals, issues, snapshots, _ = m.corpus()
    groups = {"development24": prior["groups"]["fresh24"], "miss12": prior["groups"]["miss12"],
              "union": prior["iids"]}
    gates = sorted(groups["union"], key=lambda iid: sha256(("058-directed-gate-v1:"+iid).encode()).hexdigest())[:6]
    sources = [d.OLD_PRIMARY, d.OLD_MECHANICAL, PRIOR, KEY_PRIOR]
    reused = {str((p/"requests.jsonl").relative_to(ROOT)).replace("\\", "/"): d.digest(p/"requests.jsonl") for p in sources}
    for name in ("manifest.json", "preflight.json", "verification.json"):
        reused[str((PRIOR/name).relative_to(ROOT)).replace("\\", "/")] = d.digest(PRIOR/name)
    begin, max_plan, max_final, witnesses_count, multi, total, peak = time.monotonic(), 0, 0, 0, 0, 0, 0
    input_hashes, details = {}, []
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(out/"derived-cache.sqlite3")) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for number, iid in enumerate(groups["union"], 1):
            old_path = PRIOR/"inputs"/(iid+".json")
            old = d.load(old_path)
            online, actions = old["online"], old["actions"]
            assert set(online) == {"issue", "seeds", "seed_evidence", "cards"}
            assert online["seeds"] == originals[iid]["files"][:10] and online["issue"] == issues[iid]["problem_statement"]
            assert snapshots[iid] == old["snapshot_id"]
            assert db.execute("SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?", (snapshots[iid],)).fetchone() == (issues[iid]["repo"], issues[iid]["base_commit"])
            index = r.RelationIndex(db, cache, snapshots[iid])
            try:
                assert index.actions(online)[0] == actions
                candidates, witnesses = build_candidates(index, online, actions)
                witnesses_count += d.verify_witnesses(db, snapshots[iid], witnesses)
                prompt = plan_prompt(online, candidates)
                p = {"online": online, "candidates": candidates, "witnesses": witnesses,
                     "snapshot_id": snapshots[iid], "source_056_sha256": d.digest(old_path),
                     "prompt": prompt, "prompt_sha256": sha256(prompt.encode()).hexdigest(), "estimate": m.estimate(prompt)}
                path = out/"inputs"/(iid+".json")
                r.persist(path, p)
                input_hashes[iid] = d.digest(path)
                max_plan = max(max_plan, p["estimate"])
                # Stress source size and alternative frontier/card unions without any labels.
                pools = [candidates[:3], candidates[-3:], sorted(candidates, key=lambda c: -c["cost"])[:3]]
                for chosen in pools:
                    cards, inspected, _ = index.expansion(online, [c["path"] for c in chosen])
                    final, _ = r.final_prompt(online, inspected, cards)
                    max_final = max(max_final, m.estimate(final))
                multi_i = sum(len(c["origins"]) > 1 for c in candidates)
                multi += multi_i
                total += len(candidates)
                details.append({"iid": iid, "targets": len(candidates), "multi_origin_targets": multi_i,
                                "witnesses": len(witnesses), "estimate": p["estimate"]})
                peak = max(peak, m.coverage.memguard.rss_mb())
            finally:
                index.close()
                del index
                gc.collect()
            m.coverage.memguard.check(2400, iid)
            print(f"prepare {number}/36 {iid} rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)}", flush=True)
    manifest = {"experiment": "058-directed-budget", "groups": groups, "iids": groups["union"], "gate_iids": gates,
                "gate": {"tasks": 6, "invalid_max": 0, "nonempty_min": 5}, "settings": d.SETTINGS,
                "dependencies": {str(p.relative_to(ROOT)).replace("\\", "/"): d.digest(p) for p in DEPENDENCIES},
                "protocol_sha256": d.digest(PROTOCOL), "frozen_s1_sha256": d.digest(m.FROZEN),
                "reuse_hashes": reused, "input_hashes": input_hashes, "actual_request_cap_without_retries": 144}
    r.persist(out/"manifest.json", manifest)
    r.persist(out/"protocol-snapshot.json", {"text": PROTOCOL.read_text(encoding="utf-8"), "sha256": d.digest(PROTOCOL)})
    for path in dict.fromkeys(DEPENDENCIES):
        target = out/path.name
        if target.exists():
            assert target.read_bytes() == path.read_bytes()
        else:
            target.write_bytes(path.read_bytes())
    m.save(out/"preflight.json", {"status": "PASS", "api_requests": 0, "tasks": len(groups["union"]),
           "fixtures": "PASS", "source_witnesses": witnesses_count, "targets": total, "multi_origin_targets": multi,
           "max_plan_estimate": max_plan, "max_stress_final_estimate": max_final,
           "wall_s": round(time.monotonic()-begin, 3), "sampled_peak_rss_mb": round(peak, 1), "details": details})
    validate_frozen(out)
    print(json.dumps({k: v for k, v in d.load(out/"preflight.json").items() if k != "details"}), flush=True)


def request_plan(client, out, iid, history):
    prepared = d.load(out/"inputs"/(iid+".json"))
    checkpoint = out/"plans"/(iid+".json")
    if checkpoint.exists():
        existing = d.load(checkpoint)
        assert existing["reply"]["event"]["prompt_sha256"] == prepared["prompt_sha256"]
        return existing
    parsed, reply, error = d.resolve(client, out, iid, "score", prepared["prompt"], history)
    scores, audit = parse_scores(parsed, prepared["candidates"])
    value = {"scores": {str(k): v for k, v in scores.items()}, "audit": audit, "reply": reply, "error": error}
    r.persist(out/"plans"/(iid+".json"), value)
    return value


def expenses(events):
    return {"calls": len(events), "known_tokens": sum((e.get("prompt_tokens") or 0)+(e.get("completion_tokens") or 0) for e in events),
            "unknown_usage": sum(e.get("prompt_tokens") is None or e.get("completion_tokens") is None for e in events),
            "api_latency_s": round(sum(e.get("latency_s", 0) for e in events), 3)}


def summarize(out, records, manifest):
    actual = m.rows(out/"requests.jsonl")
    result = {"tasks": len(records), "actual": expenses(actual), "actual_statuses": dict(Counter(e["status"] for e in actual)),
              "groups": {}}
    for name, iids in manifest["groups"].items():
        subset = [row for row in records if row["iid"] in iids]
        g = {"tasks": len(subset), "missed_files": sum(x["missed_files"] for x in subset),
             "missed_functions": sum(x["missed_functions"] for x in subset), "arms": {}}
        for arm in ARMS:
            entries = [row["arms"][arm] for row in subset]
            events = [reply["event"] for row in subset for reply in
                      ([row["arms"][arm]["reply"]] if arm == "mechanical" else [row["plan_reply"], row["arms"][arm]["reply"]])]
            already = [reply["event"] for row in subset if row["missed_files"] == 0 for reply in
                       ([row["arms"][arm]["reply"]] if arm == "mechanical" else [row["plan_reply"], row["arms"][arm]["reply"]])]
            g["arms"][arm] = {"logical": expenses(events), "already_hit_task_cost": expenses(already),
                "at": {str(k): {key: sum(x["metrics"][str(k)][key] for x in entries) for key in ("files", "functions", "added")} for k in (1, 3, 5, 10)},
                "read_files": sum(len(x["reads"]) for x in entries), "read_source_lines": sum(x["read_source_lines"] for x in entries),
                "origin_coverage": sum(x["origin_coverage"] for x in entries), "errors": sum(bool(x["errors"]) for x in entries),
                "sets": {key: sum(len(x["sets"][key]) for x in entries) for key in ("read_hits", "shown_hits", "selected_hits_at5", "outside_base_selected_at5")},
                "discovery_loss": sum(len(x["discovery_loss"]) for x in entries), "selection_loss": sum(len(x["selection_loss"]) for x in entries)}
        g["changed_read_sets"] = sum(set(x["arms"]["independent"]["reads"]) != set(x["arms"]["merged"]["reads"]) for x in subset)
        g["fewer_merged_reads"] = sum(len(x["arms"]["merged"]["reads"]) < len(x["arms"]["independent"]["reads"]) for x in subset)
        g["paired_at5"] = {"wins": [x["iid"] for x in subset if x["arms"]["merged"]["metrics"]["5"]["files"] > x["arms"]["independent"]["metrics"]["5"]["files"]],
                           "losses": [x["iid"] for x in subset if x["arms"]["merged"]["metrics"]["5"]["files"] < x["arms"]["independent"]["metrics"]["5"]["files"]]}
        result["groups"][name] = g
    m.save(out/"summary.json", result)
    return result


def verify(out, full):
    manifest = validate_frozen(out)
    actual, starts = m.rows(out/"requests.jsonl"), m.rows(out/"started.jsonl")
    assert len(actual) == len({e["request_id"] for e in actual})
    assert {e["request_id"] for e in actual} == {e["request_id"] for e in starts}
    assert len(actual) <= 144+sum(e["status"] == "rate_limited" for e in actual)
    ledger = {(x["run"], x["event"]["request_id"]): x["event"] for x in registry()}
    ledger.update({(str(out.relative_to(ROOT)).replace("\\", "/"), e["request_id"]): e for e in actual})
    plans = {}
    for path in sorted((out/"plans").glob("*.json")):
        iid = path.stem
        p, plan = d.load(out/"inputs"/(iid+".json")), d.load(path)
        assert p["prompt"] == plan_prompt(p["online"], p["candidates"])
        assert d.digest(PRIOR/"inputs"/(iid+".json")) == p["source_056_sha256"]
        reply = plan["reply"]
        assert reply["event"] == ledger[reply["run"], reply["event"]["request_id"]]
        assert reply["event"]["prompt_sha256"] == sha256(p["prompt"].encode()).hexdigest()
        parsed = m.json_object(reply["event"]["text"]) if reply["event"]["status"] == "ok" else {}
        scores, audit = parse_scores(parsed, p["candidates"])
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
        assert len(plans) == 6 and all(e["stage"] == "score" for e in actual)
    else:
        assert passed and {x["iid"] for x in records} == set(manifest["iids"])
        originals, _, _, _ = m.corpus()
        for row in records:
            iid = row["iid"]
            p, plan = d.load(out/"inputs"/(iid+".json")), plans[iid]
            scores = {int(k): v for k, v in plan["scores"].items()} if not plan["error"] else {}
            for arm in ARMS:
                a = row["arms"][arm]
                final = d.load(out/"inputs"/(iid+"-"+arm+".json"))
                assert a["reads"] == final["reads"] == allocate(p["candidates"], scores, arm)
                assert not set(a["reads"]) & set(p["online"]["seeds"])
                assert len(a["reads"]) <= 3 and a["read_source_lines"] <= 42
                assert final["cards"][:len(p["online"]["cards"])] == p["online"]["cards"] and len(final["cards"]) <= 96
                assert final["prompt"] == r.final_prompt(p["online"], final["inspected"], final["cards"])[0]
                for x in final["inspected"]:
                    c = next(c for c in p["candidates"] if c["path"] == x["path"])
                    assert sha256(x["source"].encode()).hexdigest() == c["source_sha256"]
                    assert len(x["source"].splitlines()) <= c["cost"] <= 14
                reply = a["reply"]
                assert reply["event"] == ledger[reply["run"], reply["event"]["request_id"]]
                assert reply["event"]["prompt_sha256"] == sha256(final["prompt"].encode()).hexdigest()
                parsed = m.json_object(reply["event"]["text"]) if reply["event"]["status"] == "ok" else {}
                try:
                    ranking, invalid = m.selection(parsed, final["cards"])
                except ValueError:
                    ranking, invalid = [], 0
                assert ranking == a["ranking"] and invalid == a["invalid_final_ids"]
                assert a["metrics"] == m.score(ranking, originals[iid])
                assert a["sets"] == r.outcome_sets(originals[iid], p["online"], a["reads"], set(final["reachable"]), final["cards"], ranking)
    result = {"status": "PASS", "experiment_gate": gate["status"], "main_tasks": len(records),
              "plans": len(plans), "api_calls_added_by_audit": 0, "actual": expenses(actual)}
    m.save(out/"verification.json", result)
    return result


def run(out):
    assert d.load(out/"preflight.json")["status"] == "PASS"
    manifest = validate_frozen(out)
    if (out/"completion.json").exists() and d.load(out/"completion.json")["status"] in ("complete", "gate_failed"):
        return
    history, client = registry(), m.Client(out)
    begin, peak = time.monotonic(), m.coverage.memguard.rss_mb()
    try:
        gate_plans = [request_plan(client, out, iid, history) for iid in manifest["gate_iids"]]
        gate = {"status": "PASS", "iids": manifest["gate_iids"], "invalid": sum(x["audit"]["invalid"] for x in gate_plans),
                "nonempty": sum(bool(x["scores"]) for x in gate_plans), "failures": sum(bool(x["error"]) for x in gate_plans), "finished_at": d.stamp()}
        if gate["invalid"] or gate["nonempty"] < 5 or gate["failures"]:
            gate["status"] = "FAIL"
        if (out/"gate.json").exists():
            old_gate = d.load(out/"gate.json")
            assert {k: v for k, v in old_gate.items() if k != "finished_at"} == {k: v for k, v in gate.items() if k != "finished_at"}
            gate = old_gate
        else:
            r.persist(out/"gate.json", gate)
        if gate["status"] == "FAIL":
            verify(out, False)
            m.save(out/"completion.json", {"status": "gate_failed", "finished_at": d.stamp(), "gate": gate, "actual": expenses(client.events)})
            return
        originals, _, snapshots, _ = m.corpus()
        done = {x["iid"]: x for x in m.rows(out/"rows.jsonl")}
        cache_path = out/"derived-cache.sqlite3"
        with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(cache_path)) as cache:
            for number, iid in enumerate(manifest["iids"], 1):
                if iid in done:
                    continue
                p = d.load(out/"inputs"/(iid+".json"))
                online = p["online"]
                plan = request_plan(client, out, iid, history)
                scores = {int(k): v for k, v in plan["scores"].items()} if not plan["error"] else {}
                allocations = {arm: allocate(p["candidates"], scores, arm) for arm in ARMS}
                index = r.RelationIndex(db, cache, snapshots[iid], readonly_cache=True)
                try:
                    assert build_candidates(index, online, d.load(PRIOR/"inputs"/(iid+".json"))["actions"])[0] == p["candidates"]
                    for arm in ARMS:
                        cards, inspected, reachable = index.expansion(online, allocations[arm])
                        prompt, stripped = r.final_prompt(online, inspected, cards)
                        r.persist(out/"inputs"/(iid+"-"+arm+".json"), {"reads": allocations[arm], "cards": cards,
                                  "inspected": inspected, "reachable": sorted(reachable), "prompt": prompt, "stripped_lines": stripped})
                    peak = max(peak, m.coverage.memguard.rss_mb())
                finally:
                    index.close()
                    del index
                    gc.collect()
                arms = {}
                offset = int(sha256(iid.encode()).hexdigest(), 16) % len(ARMS)
                order = ARMS[offset:]+ARMS[:offset]
                for arm in order:
                    final = d.load(out/"inputs"/(iid+"-"+arm+".json"))
                    checkpoint = out/"decisions"/(iid+"-"+arm+".json")
                    if checkpoint.exists():
                        arms[arm] = d.load(checkpoint)
                        assert arms[arm]["reply"]["event"]["prompt_sha256"] == sha256(final["prompt"].encode()).hexdigest()
                        continue
                    parsed, reply, error = d.resolve(client, out, iid, arm+"_select", final["prompt"], history)
                    errors = {}
                    if arm != "mechanical" and (plan["error"] or plan["audit"]["invalid"]):
                        errors["plan"] = plan["error"] or "Rejected score entries: "+str(plan["audit"]["invalid"])
                    ranking, invalid = [], 0
                    if error:
                        errors["select"] = error
                    else:
                        try:
                            ranking, invalid = m.selection(parsed, final["cards"])
                        except ValueError as exc:
                            errors["select"] = str(exc)
                    remaining = set(originals[iid]["gold_files"])-set(online["seeds"])
                    shown = {c["path"] for c in final["cards"]}
                    origins = set(s for c in p["candidates"] if c["path"] in final["reads"] for s in c["origins"])
                    a = {"reads": final["reads"], "ranking": ranking, "reply": reply, "errors": errors,
                         "invalid_final_ids": invalid, "metrics": m.score(ranking, originals[iid]),
                         "read_source_lines": sum(len(x["source"].splitlines()) for x in final["inspected"]),
                         "origin_coverage": len(origins), "objective": objective([c for c in p["candidates"] if c["path"] in final["reads"]], scores),
                         "sets": r.outcome_sets(originals[iid], online, final["reads"], set(final["reachable"]), final["cards"], ranking),
                         "discovery_loss": sorted(remaining-shown), "selection_loss": sorted((remaining & shown)-set(ranking[:5]))}
                    r.persist(out/"decisions"/(iid+"-"+arm+".json"), a)
                    arms[arm] = a
                row = {"iid": iid, "plan_reply": plan["reply"], "score_audit": plan["audit"], "arms": arms,
                       "missed_files": len(remaining), "missed_functions": sum(k[0] not in online["seeds"] for k in originals[iid]["gold_keys"])}
                m.append(out/"rows.jsonl", row)
                done[iid] = row
                summarize(out, list(done.values()), manifest)
                gc.collect()
                m.coverage.memguard.check(2400, iid)
                m.append(out/"resources.jsonl", {"iid": iid, "rss_mb": m.coverage.memguard.rss_mb(), "pool_cache": len(m.coverage.Pool._cache)})
                print(f"{number}/36 {iid} rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-begin:.1f}s", flush=True)
        records = [done[iid] for iid in manifest["iids"]]
        summary = summarize(out, records, manifest)
        summary.update(wall_s_this_invocation=round(time.monotonic()-begin, 3), sampled_peak_rss_mb=round(peak, 1))
        m.save(out/"summary.json", summary)
        verify(out, True)
        assert cache_path.resolve().parent == out.resolve() and out.resolve().is_relative_to(BASE.resolve())
        cache_path.unlink(missing_ok=True)
        m.save(out/"completion.json", {"status": "complete", "finished_at": d.stamp(), "tasks": len(records), "actual": summary["actual"], "verification": "PASS"})
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixtures", "prepare", "run", "verify"))
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    out = BASE/args.run_id
    if args.mode == "fixtures":
        fixture_tests()
        print("PASS: budget, coverage, strict score parsing; API requests=0")
    elif args.mode == "prepare":
        prepare(out)
    elif args.mode == "verify":
        verify(out, d.load(out/"gate.json")["status"] == "PASS")
    else:
        try:
            run(out)
        except BaseException as exc:
            m.save(out/"completion.json", {"status": "failed", "finished_at": d.stamp(), "error_type": type(exc).__name__,
                   "error": str(exc), "traceback": traceback.format_exc()})
            raise


if __name__ == "__main__":
    main()
