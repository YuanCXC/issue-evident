"""Zero-call independent audit of 059: recompute arm readings from raw artifacts.

Does not call the model, does not rebuild the source index. Reuses only the
frozen 058 candidate inputs and the frozen S1 gold rows, both read-only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_audit", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m
SOURCE = a.SOURCE
BASE = a.BASE


def expenses(events):
    return {"calls": len(events),
            "known_tokens": sum((e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0) for e in events),
            "unknown_usage": sum(e.get("prompt_tokens") is None or e.get("completion_tokens") is None for e in events),
            "api_latency_s": round(sum(e.get("latency_s", 0) for e in events), 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    out = BASE / args.run_id
    manifest = d.load(out / "manifest.json")
    actual = m.rows(out / "requests.jsonl")
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    plan_events = m.rows(SOURCE / "requests.jsonl")
    result, failures = {}, []

    def check(name, got, expected):
        if got != expected:
            failures.append({"check": name, "got": got, "expected": expected})

    # 1. Request budget and identity, independent of the runner's own assertions.
    check("actual_unique_ids", len({e["request_id"] for e in actual}), len(actual))
    check("within_non429_cap", sum(e["status"] != "rate_limited" for e in actual) <= a.CAP, True)
    stages = Counter(e["stage"] for e in actual)
    check("no_unexpected_stage", set(stages) - {"score", "score__http_retry1", "independent_select",
                                                "merged_select", "mechanical_select"}, set())
    result["actual_stages"] = dict(stages)
    result["actual"] = expenses(actual)
    check("actual_expenses_match_completion", result["actual"], d.load(out / "completion.json")["actual"])

    # 2. Exactly one retry, and it links the preserved 058 HTTP 500.
    authorized = [e for e in plan_events if a.authorized({"run": manifest["source_run"], "event": e})]
    check("preserved_failure_count", len(authorized), 1)
    retries = [d.load(p) for p in sorted((out / "transport-retries").glob("*.json"))]
    check("retry_links", [x["previous"]["event"]["iid"] for x in retries], [a.AUTHORIZED_IID])
    check("retry_previous_authorized", [a.authorized(x["previous"]) for x in retries], [True])
    check("retry_stages", sorted(e["stage"] for e in actual if e["stage"].endswith("__http_retry1")), ["score__http_retry1"])
    # The preserved 058 failure must stay failure: not rewritten inside the old run.
    old_status = [e["status"] for e in plan_events if e["iid"] == a.AUTHORIZED_IID]
    check("source_failure_preserved", old_status, ["service_failure"])
    check("source_completion", d.load(SOURCE / "completion.json")["status"], "gate_failed")
    # Every reused plan must point at a 058 success, never at the recovered request.
    reused = [r for r in rows if r["plan_reply"]["kind"] == "reused"]
    check("reused_plan_runs", sorted({r["plan_reply"]["run"] for r in reused}), [manifest["source_run"]])
    check("reused_plan_iids_exclude_recovered", sorted(r["iid"] for r in reused), sorted(set(manifest["gate_iids"]) - {a.AUTHORIZED_IID}))
    check("recovered_plan_is_new", next(r for r in rows if r["iid"] == a.AUTHORIZED_IID)["plan_reply"]["kind"], "new")
    check("reused_plans_are_058_ok", all(
        next(e for e in plan_events if e["iid"] == r["iid"])["status"] == "ok" for r in reused), True)

    # 3. Recompute score parsing and every arm reading from the raw replies.
    no_score = []
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        plan = d.load(out / "plans" / (iid + ".json"))
        event = plan["reply"]["event"]
        parsed = m.json_object(event["text"]) if event["status"] == "ok" else {}
        scores, audit = b.parse_scores(parsed, p["candidates"])
        check(iid + "/scores", plan["scores"], {str(k): v for k, v in scores.items()})
        check(iid + "/audit", plan["audit"], audit)
        if not scores:
            no_score.append(iid)
        seed_paths = set(p["online"]["seeds"])
        for arm in b.ARMS:
            final = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
            check(iid + "/" + arm + "/allocate", row["arms"][arm]["reads"], b.allocate(p["candidates"], scores, arm))
            check(iid + "/" + arm + "/reads_le_3", len(row["arms"][arm]["reads"]) <= 3, True)
            check(iid + "/" + arm + "/no_seed_read", not set(row["arms"][arm]["reads"]) & seed_paths, True)
            check(iid + "/" + arm + "/lines_le_42", row["arms"][arm]["read_source_lines"] <= 42, True)
            check(iid + "/" + arm + "/line_sum",
                  sum(len(x["source"].splitlines()) for x in final["inspected"]), row["arms"][arm]["read_source_lines"])
            # Card pool: original 64 preserved, at most 32 appended, no duplicate ids.
            base_cards = p["online"]["cards"]
            check(iid + "/" + arm + "/cards_prefix", final["cards"][:len(base_cards)], base_cards)
            check(iid + "/" + arm + "/cards_cap", len(final["cards"]) <= len(base_cards) + 32, True)
            paths = [c["path"] for c in final["cards"]]
            check(iid + "/" + arm + "/cards_distinct", len(paths), len(set(paths)))
            check(iid + "/" + arm + "/cards_exclude_seeds", not set(paths) & seed_paths, True)
            # Recompute final ranking and gold metrics from the raw reply.
            reply = row["arms"][arm]["reply"]["event"]
            fparsed = m.json_object(reply["text"]) if reply["status"] == "ok" else {}
            try:
                ranking, invalid = m.selection(fparsed, final["cards"])
            except ValueError:
                ranking, invalid = [], 0
            check(iid + "/" + arm + "/ranking", row["arms"][arm]["ranking"], ranking)
            check(iid + "/" + arm + "/invalid", row["arms"][arm]["invalid_final_ids"], invalid)
            check(iid + "/" + arm + "/metrics", row["arms"][arm]["metrics"], m.score(ranking, originals[iid]))
            check(iid + "/" + arm + "/sets", row["arms"][arm]["sets"],
                  a.r.outcome_sets(originals[iid], p["online"], row["arms"][arm]["reads"],
                                   set(final["reachable"]), final["cards"], ranking))
            # Ranking must be drawn from shown cards only.
            check(iid + "/" + arm + "/ranking_subset", set(ranking) <= {c["path"] for c in final["cards"]}, True)
    result["tasks"] = len(rows)
    result["tasks_without_valid_scores"] = no_score

    # 4. Read-budget mechanism: what actually differs from the mechanical baseline.
    summary = {"read_sets_equal_mech": Counter(), "mechanism": {}}
    for arm in ("independent", "merged"):
        diff_mech = sum(set(r["arms"][arm]["reads"]) != set(r["arms"]["mechanical"]["reads"]) for r in rows)
        summary["read_sets_equal_mech"][arm] = len(rows) - diff_mech
    result.update(summary)

    # 5. Gold-based summary recomputed independently (no runner summary trusted).
    groups = {}
    for name, iids in manifest["groups"].items():
        subset = [r for r in rows if r["iid"] in iids]
        g = {"tasks": len(subset), "missed_files": sum(r["missed_files"] for r in subset),
             "missed_functions": sum(r["missed_functions"] for r in subset), "arms": {}}
        for arm in b.ARMS:
            entries = [r["arms"][arm] for r in subset]
            g["arms"][arm] = {
                "at": {str(k): {key: sum(x["metrics"][str(k)][key] for x in entries)
                                for key in ("files", "functions", "added")} for k in (1, 3, 5, 10)},
                "read_files": sum(len(x["reads"]) for x in entries),
                "read_source_lines": sum(x["read_source_lines"] for x in entries),
                "origin_coverage": sum(x["origin_coverage"] for x in entries),
                "sets": {key: sum(len(x["sets"][key]) for x in entries)
                         for key in ("read_hits", "shown_hits", "selected_hits_at5", "outside_base_selected_at5")},
                "discovery_loss": sum(len(x["discovery_loss"]) for x in entries),
                "selection_loss": sum(len(x["selection_loss"]) for x in entries)}
            # Logical cost: score call + arm select call (mechanical has no score call).
            # Reused replies may originate in other runs, so cost follows the recorded reply chain.
            def replies(row):
                return [row["arms"][arm]["reply"]] if arm == "mechanical" else [row["plan_reply"], row["arms"][arm]["reply"]]
            g["arms"][arm]["logical"] = expenses([x["event"] for r in subset for x in replies(r)])
            g["arms"][arm]["already_hit_task_cost"] = expenses(
                [x["event"] for r in subset if r["missed_files"] == 0 for x in replies(r)])
            g["arms"][arm]["logical_with_failed_transmissions"] = expenses(
                [e["event"] for r in subset for x in replies(r) for e in x.get("transport_attempts", [x])])
            g["arms"][arm]["already_hit_with_failed_transmissions"] = expenses(
                [e["event"] for r in subset if r["missed_files"] == 0 for x in replies(r)
                 for e in x.get("transport_attempts", [x])])
        g["changed_read_sets"] = sum(set(r["arms"]["independent"]["reads"]) != set(r["arms"]["merged"]["reads"]) for r in subset)
        g["fewer_merged_reads"] = sum(len(r["arms"]["merged"]["reads"]) < len(r["arms"]["independent"]["reads"]) for r in subset)
        g["paired_at5"] = {
            "wins": sorted(r["iid"] for r in subset
                           if r["arms"]["merged"]["metrics"]["5"]["files"] > r["arms"]["independent"]["metrics"]["5"]["files"]),
            "losses": sorted(r["iid"] for r in subset
                             if r["arms"]["merged"]["metrics"]["5"]["files"] < r["arms"]["independent"]["metrics"]["5"]["files"])}
        groups[name] = g
    result["groups"] = groups

    # 6. Cross-check the recomputed numbers against the runner summary.
    recorded = d.load(out / "summary.json")
    for name, g in groups.items():
        rg = recorded["groups"][name]
        check(name + "/tasks", g["tasks"], rg["tasks"])
        check(name + "/missed", [g["missed_files"], g["missed_functions"]], [rg["missed_files"], rg["missed_functions"]])
        for arm in b.ARMS:
            for key in ("at", "read_files", "read_source_lines", "origin_coverage", "sets", "discovery_loss", "selection_loss"):
                check(name + "/" + arm + "/" + key, g["arms"][arm][key], rg["arms"][arm][key])
            check(name + "/" + arm + "/logical", g["arms"][arm]["logical"], rg["arms"][arm]["logical"])
            check(name + "/" + arm + "/already_hit_task_cost",
                  g["arms"][arm]["already_hit_task_cost"], rg["arms"][arm]["already_hit_task_cost"])
        check(name + "/changed_read_sets", g["changed_read_sets"], rg["changed_read_sets"])
        check(name + "/fewer_merged_reads", g["fewer_merged_reads"], rg["fewer_merged_reads"])
        check(name + "/paired_at5", g["paired_at5"], rg["paired_at5"])

    result["audit_status"] = "PASS" if not failures else "FAIL"
    result["failures"] = failures[:40]
    result["failure_count"] = len(failures)
    result["api_calls_added_by_audit"] = 0
    result["audit_script_sha256"] = d.digest(Path(__file__))
    result["runner_sha256"] = d.digest(ROOT / "scripts/2026-11-19-directed-budget-resume.py")
    m.save(out / "independent-audit.json", result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("groups", "failures")}, ensure_ascii=False, indent=2))
    if failures:
        print(json.dumps(failures[:10], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()