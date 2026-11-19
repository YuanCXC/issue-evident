"""054 independent efficiency/decomposition tables from saved artifacts, no API calls."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("search054analysis", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def main():
    m.coverage.memguard.watch(2400)
    originals, _, _, _ = m.corpus()
    offline_dir = m.BASE / "20261119-clean-offline299"
    model_dir = m.BASE / "20261119-clean-qwen-pilot"
    offline = m.rows(offline_dir / "rows.jsonl")
    model = m.rows(model_dir / "rows.jsonl")
    result = {"offline_tasks": len(offline), "model_tasks": len(model), "offline": {}, "model": {}}
    for arm in ("s1_tail", "content", "graph_content", "function_first", "fusion"):
        result["offline"][arm] = {str(k): {
            "files": sum(r["metrics"][arm][str(k)]["files"] for r in offline),
            "functions": sum(r["metrics"][arm][str(k)]["functions"] for r in offline),
            "added": sum(r["metrics"][arm][str(k)]["added"] for r in offline)} for k in m.KS}
    ablations = {name: {str(k): {"files": 0, "functions": 0, "added": 0} for k in m.KS}
                 for name in ("tail", "content", "graph", "functions")}
    for row in offline:
        iid = row["iid"]
        online = json.loads((offline_dir / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
        routes = online["retrieval_routes"]
        order = ("tail", "content", "graph", "functions")
        assert m.fuse([routes[name] for name in order]) == row["rankings"]["fusion"]
        for omitted in order:
            ranking = m.fuse([routes[name] for name in order if name != omitted])
            metrics = m.score(ranking, originals[iid])
            for k in m.KS:
                for key in ("files", "functions", "added"):
                    ablations[omitted][str(k)][key] += metrics[str(k)][key]
    result["route_ablations"] = {"status": "Exploratory single-route deletions; model arms retain the frozen full fusion",
                                  "without": ablations}
    if model:
        manifest = json.loads((model_dir / "manifest.json").read_text(encoding="utf-8"))
        events = m.rows(model_dir / "requests.jsonl")
        result["request_accounting"] = {
            "attempts": len(events),
            "known_prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in events),
            "known_completion_tokens": sum(e.get("completion_tokens") or 0 for e in events),
            "unknown_usage_requests": sum(e["status"] == "outcome_unknown" for e in events),
            "request_span_s": round((datetime.fromisoformat(events[-1]["finished_at"]) -
                                     datetime.fromisoformat(events[0]["sent_at"])).total_seconds(), 3) if events else 0}
        reserve_spec_path = model_dir / "reserve2-spec.json"
        reserve_spec = json.loads(reserve_spec_path.read_text(encoding="utf-8")) if reserve_spec_path.exists() else None
        if reserve_spec:
            result["reserve2_exploratory"] = {"spec": reserve_spec, "groups": {}}
            for group_name, group_iids in {**manifest["groups"], "holdout6": reserve_spec["holdout_iids"]}.items():
                selected_rows = [r for r in model if r["iid"] in group_iids]
                metrics = [m.score(m.unique(r["rankings"]["fusion"][:2] + r["rankings"]["select"] +
                                           r["rankings"]["fusion"][2:])[:64], originals[r["iid"]]) for r in selected_rows]
                result["reserve2_exploratory"]["groups"][group_name] = {
                    "tasks": len(selected_rows), "at": {str(k): {
                        key: sum(values[str(k)][key] for values in metrics)
                        for key in ("files", "functions", "added")} for k in m.KS},
                    "select_files_at5": sum(r["metrics"]["select"]["5"]["files"] for r in selected_rows),
                    "fusion_files_at5": sum(r["metrics"]["fusion"]["5"]["files"] for r in selected_rows),
                    "per_task_at5": [{"iid": r["iid"], "select": r["metrics"]["select"]["5"]["files"],
                                      "reserve2": metric["5"]["files"]} for r, metric in zip(selected_rows, metrics)]}
        analysis_groups = {**manifest["groups"],
                           "common_success": [r["iid"] for r in model if not r.get("errors")]}
        for group_name, iids in analysis_groups.items():
            records = [r for r in model if r["iid"] in iids]
            group = {"tasks": len(records), "pairs": {}, "failures": [], "model_arms": {}}
            group["query_activity"] = {
                "requests_generated": sum(len(r.get("queries", [])) for r in records),
                "empty_query_tasks": sum(not r.get("queries") for r in records),
                "errors": [{"iid": r["iid"], "errors": r["errors"]} for r in records if r.get("errors")]}
            group["function_first_at5"] = {
                key: sum(r["metrics"]["function_first"]["5"][key] for r in records)
                for key in ("files", "functions", "added")}
            raw_metrics = [m.score(r.get("query_only", []), originals[r["iid"]]) for r in records]
            group["query_raw_diagnostic"] = {str(k): {
                key: sum(values[str(k)][key] for values in raw_metrics)
                for key in ("files", "functions", "added")} for k in m.KS}
            group["pairs_vs_function_first"] = {}
            for arm, baseline in (("select", "fusion"), ("query", "fusion"), ("query_select", "query")):
                comparisons = []
                for r in records:
                    before = r["metrics"][baseline]["5"]["files"]
                    after = r["metrics"][arm]["5"]["files"]
                    comparisons.append({"iid": r["iid"], "before": before, "after": after,
                                        "delta": after - before})
                group["pairs"][arm] = {"baseline": baseline,
                    "wins": sum(x["delta"] > 0 for x in comparisons),
                    "losses": sum(x["delta"] < 0 for x in comparisons),
                    "ties": sum(x["delta"] == 0 for x in comparisons),
                    "differences": [x for x in comparisons if x["delta"]]}
                deltas = [r["metrics"][arm]["5"]["files"] - r["metrics"]["function_first"]["5"]["files"]
                          for r in records]
                group["pairs_vs_function_first"][arm] = {
                    "wins": sum(d > 0 for d in deltas), "losses": sum(d < 0 for d in deltas),
                    "ties": sum(d == 0 for d in deltas)}
            for r in records:
                original = originals[r["iid"]]
                remaining = set(original["gold_files"]) - set(original["files"][:10])
                for path in sorted(remaining):
                    fusion = r["rankings"]["fusion"]
                    query = r["rankings"]["query"]
                    group["failures"].append({"iid": r["iid"], "target": path,
                        "fusion_rank": fusion.index(path) + 1 if path in fusion else None,
                        "select_rank": r["rankings"]["select"].index(path) + 1 if path in r["rankings"]["select"] else None,
                        "query_rank": query.index(path) + 1 if path in query else None,
                        "query_only_rank": r.get("query_only", []).index(path) + 1 if path in r.get("query_only", []) else None,
                        "query_select_rank": r["rankings"]["query_select"].index(path) + 1 if path in r["rankings"]["query_select"] else None,
                        "newly_discovered_by_query": path not in fusion and path in query})
            for arm, stages in (("select", ["select"]), ("query", ["query"]),
                                ("query_select", ["query", "query_select"])):
                used = [e for e in events if e["iid"] in iids and e["stage"] in stages]
                recovered = sum(r["metrics"][arm]["5"]["files"] for r in records)
                tokens = sum((e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0) for e in used)
                wall = sum(sum(r["decision_s"].get(s, 0) for s in stages) for r in records)
                baseline_arm = "query" if arm == "query_select" else "fusion"
                baseline_recovered = sum(r["metrics"][baseline_arm]["5"]["files"] for r in records)
                net = recovered - baseline_recovered
                marginal_events = [e for e in used if e["stage"] == arm]
                marginal_tokens = sum((e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0)
                                      for e in marginal_events)
                group["model_arms"][arm] = {"recovered_at5": recovered, "usage_tokens": tokens,
                    "requests": len(used), "decision_wall_s": round(wall, 3),
                    "tokens_per_recovered_file": round(tokens / recovered, 1) if recovered else None,
                    "baseline": baseline_arm, "baseline_recovered_at5": baseline_recovered,
                    "net_recovered_at5": net, "marginal_tokens": marginal_tokens,
                    "marginal_tokens_per_net_file": round(marginal_tokens / net, 1) if net > 0 else None,
                    "mean_tokens_per_task": round(tokens / len(records), 1),
                    "mean_decision_s_per_task": round(wall / len(records), 3),
                    "unknown_usage_requests": sum(e["status"] == "outcome_unknown" for e in used),
                    "failed_tasks": sum(any(stage in r.get("errors", {}) for stage in stages) for r in records),
                    "early_stop_at5": sum(len(r["rankings"][arm]) < 5 and not any(
                        stage in r.get("errors", {}) for stage in stages) for r in records),
                    "mean_added_at5": round(sum(r["metrics"][arm]["5"]["added"] for r in records) / len(records), 3),
                    "initial_hit_tasks": sum(r["missed_files"] == 0 for r in records),
                    "added_on_initial_hit_tasks_at5": sum(r["metrics"][arm]["5"]["added"]
                                                         for r in records if r["missed_files"] == 0)}
            result["model"][group_name] = group
    target = model_dir if model else offline_dir
    m.save(target / "comparison.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
