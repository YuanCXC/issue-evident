"""Compare uniform and nomination-scope source budgets with the same 137 rendering."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import math
import statistics
import time
import warnings
from datetime import datetime
from functools import cache
from pathlib import Path
from types import FunctionType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s150", ROOT / "scripts/2026-12-01-s3-matched-excerpt-control.py")
S150 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S150)
S146, S148, S149 = S150.S146, S150.S148, S150.S149
S140, S142, S143, S144 = S150.S140, S150.S142, S150.S143, S150.S144
S137 = S140.S137
memguard = S150.memguard

EXPERIMENT = "151-s3-scope-reading-allocation"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
PREVIOUS = S142.RUNS / "150-s3-matched-excerpt-control/20261201T001000-arms"
N = 54
BATCH = 27
ARMS = ("A", "B")


def sample_for(out):
    _, originals, hashes = S146.cohort()
    previous = json.loads((PREVIOUS / "sample.json").read_text(encoding="utf-8"))
    population = set(previous["population"])
    excluded = set(previous["sample"])
    assert len(population) == 150 and len(excluded) == 96 and excluded <= population == set(originals)
    ids = sorted(population - excluded)
    assert len(ids) == N
    first = {e["iid"]: {k: e[k] for k in ("prompt_sha256", "prompt_tokens", "completion_tokens", "request_id")}
             for e in S142.rows(S150.HISTORICAL_127 / "requests.jsonl")
             if e["iid"] in ids and e["stage"] == "A" and e["status"] == "ok"}
    assert {iid: e["prompt_sha256"] for iid, e in first.items()} == {iid: hashes[iid] for iid in ids}
    sample = {"experiment": EXPERIMENT, "ids": ids, "excluded_150": sorted(excluded), "model": S140.MODEL,
              "first": {iid: {**first[iid], "kept": originals[iid]["kept"]} for iid in ids},
              "source_sample_sha256": S148.text_hash(PREVIOUS / "sample.json")}
    path = out / "sample.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == sample
    else:
        S143.write_json(path, sample)
    return sample, originals


def render_with_cached_files():
    """Use the original 137 function with per-task cached lookups and source-only line costs."""
    indexes = {}

    @cache
    def parse(text):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return None
        functions = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.setdefault((node.lineno, node.end_lineno), node)
        indexes[tree] = functions
        return tree

    def parse_for_render(text):
        tree = parse(text)
        if tree is None:
            raise SyntaxError("Unsupported source")
        return tree

    @cache
    def line_cost(line):
        return len(S140.m.ENCODING.encode_ordinary(line.rstrip() + "\n"))

    context = {**S137.render_exec.__globals__, "ast": SimpleNamespace(parse=parse_for_render),
               "func_node": lambda tree, start, end: indexes[tree].get((start, end)),
               "file_lines": cache(S137.file_lines), "comment_only_lines": cache(S137.comment_only_lines),
               "line_tok": line_cost}
    return FunctionType(S137.render_exec.__code__, context, name="render_exec_cached")


def directory(task, kept):
    members, scopes = {}, {}
    for block in task["blocks"]:
        path = block["path"]
        for m in block["members"]:
            vid, name = m["id"], m["qname"]
            scope = S140.S135.scope_key(path, name)
            scopes.setdefault(scope, []).append(m)
            members[vid] = {"path": path, **m, "scope": scope}
    assert len(members) >= len(kept) and all(vid in members for vid in kept)
    seeds = {members[vid]["scope"] for vid in kept}
    remaining, headers, focus = [], {}, set()
    for scope, grouped in scopes.items():
        for m in sorted(grouped, key=lambda x: (x["start"], x["id"])):
            vid = m["id"]
            if vid in kept:
                continue
            remaining.append(vid)
            headers[vid] = (*scope, m["qname"].rsplit(".", 1)[-1])
            if scope in seeds:
                focus.add(vid)
    assert len(remaining) == len(headers) == len(members) - len(kept)
    return remaining, headers, focus, members


def build_inputs(task, source, issue, kept, nav):
    ordered, headers, focus, members = directory(task, set(kept))
    render = render_with_cached_files()

    @cache
    def body(vid, cap):
        m = members[vid]
        lines, info = render(source[m["path"]], m["start"], m["end"], cap)
        assert info["tok"] <= cap
        return lines, info

    def prompt(base_cap, focus_bonus):
        excerpts, data = {}, []
        for vid in ordered:
            allowance = base_cap + (focus_bonus if vid in focus else 0)
            lines, meta = body(vid, allowance)
            if lines:
                excerpts[vid] = {"text": "\n".join(lines)}
                data.append([vid, meta["tok"], meta["n_shown"], meta["code_lines"], meta["mode"], meta["omitted"]])
        text = S149.prompt_for(issue, ordered, headers, excerpts)
        return text, data, S140.m.estimate(text)

    common = S140.m.estimate(S149.prompt_for(issue, ordered, headers, {}))
    limit = nav + S150.EXTRA
    if not common <= limit <= S140.S.INPUT_CAP:
        raise RuntimeError(f"{task['iid']}: directory={common}, cap={limit}")
    a_cap = (limit - common) // len(ordered)
    while True:
        a_prompt, a_show, a_est = prompt(a_cap, 0)
        if a_est <= limit:
            break
        a_cap = max(0, a_cap - max(1, math.ceil((a_est - limit) / len(ordered))))

    actual_a = a_est - common
    available = actual_a
    if not focus:
        b_base, b_bonus = a_cap, 0
        b_prompt, b_show, b_est = a_prompt, a_show, a_est
    else:
        while True:
            half = available // 2
            b_base, b_bonus = half // len(ordered), (available - half) // len(focus)
            b_prompt, b_show, b_est = prompt(b_base, b_bonus)
            if b_est <= a_est:
                break
            available = max(0, available - max(1, b_est - a_est))
    assert b_est <= a_est <= limit and available <= actual_a

    def counts(data):
        return {group: {"complete_statements": sum(c[2] for c in selected),
                        "functions_with_complete_statement": sum(c[2] > 0 for c in selected),
                        "readable_functions": sum(c[3] > 0 for c in selected),
                        "code_lines": sum(c[3] for c in selected)}
                for group, selected in (("focus", [c for c in data if c[0] in focus]),
                                        ("other", [c for c in data if c[0] not in focus]))}

    row = {"iid": task["iid"], "kept": kept, "source_prompt_sha256": task["source_prompt_hash"],
           "nav_estimate": nav, "input_cap": limit, "directory_estimate": common,
           "a_body_estimate": actual_a, "b_body_estimate": b_est - common, "b_budget": available,
           "a_per_function": a_cap, "b_base": b_base, "b_focus_bonus": b_bonus,
           "candidate_ids": ordered, "focus_ids": sorted(focus),
           "arms": {arm: {"estimate": est, "prompt_sha256": S144.digest(text), "groups": counts(data), "shown": data}
                    for arm, text, data, est in (("A", a_prompt, a_show, a_est), ("B", b_prompt, b_show, b_est))}}
    return {"A": a_prompt, "B": b_prompt}, row


def progress(stage, n, iid, started):
    rss = memguard.check(S140.S.RSS_LIMIT, iid)
    if n == 1 or n % 6 == 0 or n == N:
        print(f"{stage} {n}/{N} {iid} rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
              f"elapsed={time.monotonic() - started:.0f}s", flush=True)
    return rss


def prepare(sample, originals, keys, out):
    log = out / "preflight" / "rows.jsonl"
    previous, prepared = S148.indexed_rows(log), {}
    prior = {r["iid"]: {k: r[k] for k in ("s1_10", "extra")}
             for r in S142.rows(S146.S127.SOURCE) if r["iid"] in sample["first"]}
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, iid in enumerate(sample["ids"], 1):
        terms, issue = S140.P0.issue_terms(iid)
        world = None
        try:
            first = sample["first"][iid]
            world = S140.P1.P1World(iid, query_mode="single")
            task = S146.task_for_holdout(iid, world, originals[iid], first["prompt_sha256"], prior[iid], terms, issue)
            window = {str(m["id"]): [b["path"], m["qname"]] for b in task["blocks"] for m in b["members"]}
            assert window == keys[iid] and first["kept"] == originals[iid]["kept"]
            nav = S140.m.estimate(S140.S135.build_nav_prompt(issue, task["blocks"]))
            text, row = build_inputs(task, world.content, issue, first["kept"], nav)
            if iid in previous:
                assert row == previous[iid], f"Frozen row changed: {iid}"
            else:
                S140.append(log, row)
            prepared[iid] = text, row
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        peak = max(peak, progress("preflight", n, iid, started))
    assert set(prepared) == set(sample["ids"]) and set(previous) <= set(prepared)
    values = [r for _, r in prepared.values()]
    tracked = (Path(__file__).resolve(), DEFINITION,
               *(ROOT / "scripts" / script for script in ("2026-12-01-s3-matched-excerpt-control.py",
                    "2026-11-30-s3-scope-behavior-excerpts.py", "2026-11-30-s3-edit-obstruction.py",
                    "2026-11-29-s3-executable-source.py", "2026-11-28-s3-scope-nav.py")))
    arms = {arm: {"input_estimate_total": sum(r["arms"][arm]["estimate"] for r in values),
                  "body_estimate_total": sum(r["arms"][arm]["estimate"] - r["directory_estimate"] for r in values),
                  "groups": {group: {metric: sum(r["arms"][arm]["groups"][group][metric] for r in values)
                                    for metric in values[0]["arms"][arm]["groups"][group]}
                             for group in ("focus", "other")}} for arm in ARMS}
    summary = {"rows_sha256": S148.text_hash(log), "sample_sha256": S148.text_hash(out / "sample.json"),
               "rules_sha256": {p.relative_to(ROOT).as_posix(): S148.text_hash(p) for p in tracked},
               "tasks": len(values), "candidates": sum(len(r["candidate_ids"]) for r in values),
               "focus_functions": sum(len(r["focus_ids"]) for r in values),
               "prompts_differ": sum(r["arms"]["A"]["prompt_sha256"] != r["arms"]["B"]["prompt_sha256"] for r in values),
               "budget_reductions": sum(r["b_budget"] < r["a_body_estimate"] for r in values),
               "allowance_median": {"A": statistics.median(r["a_per_function"] for r in values),
                    "B_outside": statistics.median(r["b_base"] for r in values),
                    "B_focus": statistics.median(r["b_base"] + r["b_focus_bonus"] for r in values)},
               "B_complete_statement_delta": {group: arms["B"]["groups"][group]["complete_statements"] -
                                                      arms["A"]["groups"][group]["complete_statements"]
                                              for group in ("focus", "other")}, "arms": arms}
    path = out / "preflight" / "freeze.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == summary
    else:
        S143.write_json(path, summary)
    print(S142.dump(summary), flush=True)
    print(f"preflight elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)
    if not summary["prompts_differ"]:
        raise RuntimeError("Identical rendering under both allocations")
    return prepared, summary


def run_arms(sample, prepared, keys, out):
    ids = sample["ids"]
    labels = S140.S.E.load_gold(set(ids))
    assert set(labels) == set(ids)
    reference = {r["iid"]: r["arms"]["A"]["picks"][:10] for r in S142.rows(S150.HISTORICAL_127 / "rows.jsonl")
                 if r["iid"] in labels}
    dest = out / "rows.jsonl"
    done = S148.indexed_rows(dest)
    assert set(done) <= set(ids)
    requests = []
    gate = None
    started = time.monotonic()
    peak = memguard.rss_mb()
    for start in range(0, N, BATCH):
        folder = out / f"batch-{start // BATCH + 1}"
        folder.mkdir(exist_ok=True)
        client = S148.SingleAttemptClient(folder)
        if gate is not None:
            client.gate = gate
        gate = client.gate
        try:
            for n, iid in enumerate(ids[start:start + BATCH], start + 1):
                if iid in done:
                    continue
                prompts, meta = prepared[iid]
                names = keys[iid]
                gold = set(labels[iid]["targets"])
                targets = gold & {tuple(t) for t in names.values()}
                direct = S150.score_keys(meta["kept"], names, targets)
                missed = targets - direct
                call_order = ARMS if n % 2 else ARMS[::-1]
                assert meta["kept"] == reference[iid][:7]
                row = {"iid": iid, "kept": meta["kept"], "direct_hits": sorted(direct), "targets_window": sorted(targets),
                       "targets_full": len(gold), "baseline_127": sorted(S150.score_keys(reference[iid], names, targets)),
                       "arm_order": call_order, "arms": {}}
                print(f"{n}/{N} {iid} order={','.join(call_order)}", flush=True)
                for arm in call_order:
                    event = client.once(iid, arm, prompts[arm])
                    assert event["prompt_sha256"] == meta["arms"][arm]["prompt_sha256"]
                    parsed = S149.decode(event.get("text", ""), meta["candidate_ids"])
                    recovered = S150.score_keys(parsed["picked"], names, missed)
                    row["arms"][arm] = {**parsed, "final": meta["kept"] + parsed["picked"],
                         "recovered": sorted(recovered), "hits": sorted(direct | recovered),
                         "missed_with_full_statement": sorted(S150.score_keys(
                             [p[0] for p in meta["arms"][arm]["shown"] if p[2]], names, missed)),
                         "request_id": event["request_id"], "status": event["status"],
                         "finish_reason": event.get("finish_reason")}
                a, b = (set(row["arms"][arm]["hits"]) for arm in ARMS)
                row.update(B_gained=sorted(b - a), B_lost=sorted(a - b))
                S140.append(dest, row)
                done[iid] = row
                peak = max(peak, progress("arms", n, iid, started))
            requests.extend(client.events)
        finally:
            client.close()
    assert set(done) == set(ids) and len(requests) == N * 2
    assert len({(e["iid"], e["stage"]) for e in requests}) == N * 2
    return [done[iid] for iid in ids], requests, peak


def summarize(sample, rows, events, preflight, peak, out):
    def token_total(records):
        return sum((r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0) for r in records)

    def keys_for(values):
        return list(map(tuple, values))

    shared = token_total(sample["first"].values())
    direct = sum(len(r["direct_hits"]) for r in rows)
    window = sum(len(r["targets_window"]) for r in rows)
    total = sum(r["targets_full"] for r in rows)
    arms = {}
    for arm in ARMS:
        group = [e for e in events if e["stage"] == arm]
        observed = [r["arms"][arm] for r in rows]
        hits = sum(len(r["hits"]) for r in observed)
        arms[arm] = {"hits": hits, "recovered": hits - direct, "recall10_window": hits / window,
                     "recall10_all_targets": hits / total, "requests": len(group),
                     "ok": sum(e["status"] == "ok" for e in group), "full_3": sum(len(r["picked"]) == 3 for r in observed),
                     "invalid": sum(r["invalid"] for r in observed),
                     "finish_length": sum(r["finish_reason"] == "length" for r in observed),
                     "second_input_tokens": sum(e.get("prompt_tokens") or 0 for e in group),
                     "second_total_tokens": token_total(group), "two_call_total_tokens": shared + token_total(group),
                     "missed_targets_with_full_statement": sum(len(r["missed_with_full_statement"]) for r in observed),
                     "vs_127": S144.compare((keys_for(r["baseline_127"]), keys_for(r["arms"][arm]["hits"])) for r in rows)}
    paired = S144.compare((keys_for(r["arms"]["A"]["hits"]), keys_for(r["arms"]["B"]["hits"])) for r in rows)
    elapsed = (datetime.fromisoformat(events[-1]["finished_at"]) -
               datetime.fromisoformat(events[0]["sent_at"])).total_seconds()
    result = {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(rows), "new_requests": len(events),
              "gold_window": window, "gold_full": total, "first_hits": direct, "arms": arms, "B_vs_A": paired,
              "baseline_127": {"hits": sum(len(r["baseline_127"]) for r in rows), "one_call_total_tokens": shared},
              "preflight": preflight, "request_span_s": round(elapsed, 1), "sampled_peak_rss_mib": round(peak, 1)}
    S143.write_json(out / "summary.json", result)
    print(S142.dump(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    sample, originals = sample_for(out)
    with (S150.HOLDOUT / "blind" / "rows.jsonl").open(encoding="utf-8") as stream:
        keys = {r["iid"]: r["keys"] for r in map(json.loads, stream) if r["iid"] in sample["first"]}
    assert set(keys) == set(sample["ids"])
    prepared, preflight = prepare(sample, originals, keys, out)
    if not args.preflight:
        rows, events, peak = run_arms(sample, prepared, keys, out)
        summarize(sample, rows, events, preflight, peak, out)


if __name__ == "__main__":
    main()
