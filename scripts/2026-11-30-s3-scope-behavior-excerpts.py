"""Compare source-order and scope-relative AST excerpts in the frozen 140 window."""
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
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s148", ROOT / "scripts/2026-11-30-s3-statement-navigation.py")
S148 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S148)
S140, S142, S143, S144 = S148.S140, S148.S142, S148.S143, S148.S144
memguard = S148.memguard

EXPERIMENT = "149-s3-scope-behavior-excerpts"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
ARMS = ("A", "B")
ADDITIONS = 3
CONDITIONS = (ast.If, ast.While)
ASSIGNMENTS = (ast.Assign, ast.AnnAssign, ast.AugAssign)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
TEXT = (
    "Find up to 3 additional Python functions that most likely require edits for the issue. "
    "Seven functions have already been selected and are excluded from the candidates. "
    "The remaining functions are grouped by repository path and enclosing scope. "
    "Each candidate has a window ID, a function name, and sometimes one source excerpt. "
    "An omitted excerpt does not exclude the function. Choose only IDs in the directory below. "
    "Return one JSON object, for example {\"functions\":[12,37,69]}.\n\n"
)


def own_syntax(nodes):
    for node in nodes:
        yield node
        if not isinstance(node, (*S148.NESTED, ast.Lambda, *COMPREHENSIONS)):
            yield from own_syntax(ast.iter_child_nodes(node))


def local_names(function):
    names = {n.arg for n in ast.iter_child_nodes(function.args) if isinstance(n, ast.arg)}
    outer = set()
    for node in own_syntax(function.body):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, S148.NESTED):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, COMPREHENSIONS):
            # The iteration variable is scoped to the comprehension. Walrus assignments escape it.
            names.update(n.target.id for n in ast.walk(node) if isinstance(n, ast.NamedExpr))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            outer.update(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)):
            name = node.rest if isinstance(node, ast.MatchMapping) else node.name
            if name:
                names.add(name)
    return names - outer


def fingerprint(node, locals_):
    renamed = {}

    def shape(value):
        if isinstance(value, ast.Name) and value.id in locals_:
            return "Local", renamed.setdefault(value.id, len(renamed)), type(value.ctx).__name__
        if isinstance(value, ast.AST):
            fields = ast.iter_fields(value)
            return type(value).__name__, tuple(
                (name, ("CallName", child.id) if isinstance(value, ast.Call) and name == "func"
                 and isinstance(child, ast.Name) else shape(child)) for name, child in fields)
        if isinstance(value, list):
            return tuple(map(shape, value))
        return type(value).__name__, repr(value)

    return shape(node)


def field_target(node):
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(map(field_target, node.elts))
    if isinstance(node, ast.Starred):
        return field_target(node.value)
    return False


class Excerpts(S148.SourceFile):
    def at(self, span):
        lo, col, hi, end_col = span
        if lo == hi:
            return self.lines[lo - 1][col:end_col]
        lines = [self.lines[lo - 1][col:], *self.lines[lo:hi - 1], self.lines[hi - 1][:end_col]]
        return "\n".join(lines)

    def spans(self, function):
        locals_ = local_names(function)
        clips = []
        for node in own_syntax(function.body):
            if isinstance(node, CONDITIONS):
                test_end = node.test.end_lineno
                after_test = (test_end, self.column(test_end, node.test.end_col_offset))
                index = bisect_left(self.colons, after_test)
                header = self.branch_header(node)
                if header is None:
                    continue
                end_line, end_col = self.colons[index]
                end_col += 1
                normalized = fingerprint(node.test, locals_)
            elif isinstance(node, (ast.Assert, ast.Return, ast.Raise, *ASSIGNMENTS)):
                if isinstance(node, ASSIGNMENTS):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    if node.value is None or not any(map(field_target, targets)):
                        continue
                end_line, end_col = node.end_lineno, self.column(node.end_lineno, node.end_col_offset)
                normalized = fingerprint(node, locals_)
            else:
                continue
            span = (node.lineno, self.column(node.lineno, node.col_offset), end_line, end_col)
            clip = self.at(span)
            assert clip
            kind = type(node).__name__
            cost = len(S140.m.ENCODING.encode_ordinary(" | " + clip))
            clips.append({"at": span, "text": clip, "cost": cost, "key": (kind, normalized), "kind": kind})
        return sorted(clips, key=lambda clip: clip["at"])


def history_for(tasks):
    full = {row["iid"]: {} for row in tasks}
    logs = S142.rows(S143.REFERENCE.with_name("requests.jsonl"))
    for event in logs:
        assert event["status"] == "ok" and event["stage"] not in full[event["iid"]]
        full[event["iid"]][event["stage"]] = event
    kept = {}
    for row in S142.rows(S143.REFERENCE):
        kept[row["iid"]] = row["kept"]
    assert len(kept) == len(full) == len(tasks) == 48
    for task in tasks:
        iid = task["iid"]
        assert len(kept[iid]) == len(set(kept[iid])) == 7
        assert set(full[iid]) == {"full", "nav", "fill"}
        assert full[iid]["full"]["prompt_sha256"] == S144.digest(task["prompts"]["A"])
    return full, kept


def catalog(task, source, selected):
    scopes = defaultdict(list)
    parsed = {}
    for block in task["blocks"]:
        path = block["path"]
        if path not in parsed:
            parsed[path] = Excerpts(source[path])
        sf = parsed[path]
        for member in block["members"]:
            vid = member["id"]
            assert task["keys"][vid - 1] == [path, member["qname"]]
            scope = S140.S135.scope_key(path, member["qname"])
            function = sf.nodes.get((member["start"], member["end"]))
            clips = sf.spans(function) if function is not None else []
            scopes[scope].append((member, clips))
    order, options, headers = [], {}, {}
    for (path, scope), members in scopes.items():
        frequencies = Counter(key for _, clips in members for key in {c["key"] for c in clips})
        for member, clips in sorted(members, key=lambda item: (item[0]["start"], item[0]["id"])):
            vid = member["id"]
            if vid in selected:
                continue
            order.append(vid)
            headers[vid] = (path, scope, member["qname"].rsplit(".", 1)[-1])
            options[vid] = [{**{k: v for k, v in c.items() if k != "key"},
                             "other_members": frequencies[c["key"]] - 1} for c in clips]
    assert len(order) == len(set(order)) == task["n_func"] - len(selected)
    assert set(order) == set(range(1, task["n_func"] + 1)) - set(selected)
    return order, headers, options


def prompt_for(issue, order, headers, excerpts):
    rows, prev_path, prev_scope = [], None, None
    for vid in order:
        path, scope, name = headers[vid]
        if path != prev_path:
            rows.append(f"File {path}")
            prev_path, prev_scope = path, None
        if scope != prev_scope:
            rows.append(f"  Scope {scope}")
            prev_scope = scope
        body = excerpts.get(vid)
        rows.append(f"    [{vid}] {name}" + (f" | {body['text']}" if body else ""))
    return TEXT + "Issue\n" + issue + "\n\nCandidates\n" + "\n".join(rows)


def build_inputs(task, world, selected, cap):
    assert cap <= S140.S.INPUT_CAP
    issue = json.loads(task["prompts"]["A"][len(S140.S.TEXT_A):])["issue"]
    order, headers, options = catalog(task, world.content, selected)
    base = S140.m.estimate(prompt_for(issue, order, headers, {}))
    if base > cap:
        raise ValueError(f"{task['iid']}: directory uses {base} tokens, cap={cap}")
    fair = (cap - base) // len(order)
    while True:
        chosen = {arm: {} for arm in ARMS}
        for vid, clips in options.items():
            eligible = [c for c in clips if c["cost"] <= fair]
            if not eligible:
                continue
            chosen["A"][vid] = eligible[0]
            chosen["B"][vid] = min(eligible, key=lambda c: c["other_members"])
        prompts = {arm: prompt_for(issue, order, headers, clips) for arm, clips in chosen.items()}
        estimates = {arm: S140.m.estimate(text) for arm, text in prompts.items()}
        over = max(estimates.values()) - cap
        if over <= 0:
            break
        fair = max(0, fair - max(1, math.ceil(over / len(order))))
    assert list(chosen["A"]) == list(chosen["B"])
    changed = [vid for vid in chosen["A"] if chosen["A"][vid]["text"] != chosen["B"][vid]["text"]]
    assert all(chosen["B"][vid]["other_members"] < chosen["A"][vid]["other_members"] for vid in changed)
    arms = {arm: {"estimate": estimates[arm], "prompt_sha256": S144.digest(prompts[arm]),
                  "excerpts": [[vid, clip["kind"], *clip["at"], clip["cost"], clip["other_members"]]
                               for vid, clip in chosen[arm].items()]}
            for arm in ARMS}
    row = {"iid": task["iid"], "snapshot_id": world.snapshot_id, "kept": selected, "input_cap": cap,
           "directory_estimate": base, "per_function_excerpt_cap": fair, "candidate_ids": order,
           "changed": changed, "arms": arms}
    return prompts, row


def prepare(tasks, kept, history, out):
    path = out / "preflight" / "rows.jsonl"
    previous, prepared = S148.indexed_rows(path), {}
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        cap = sum(history[iid][s]["estimate"] for s in ("nav", "fill"))
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            prompts, row = build_inputs(task, world, kept[iid], cap)
            if iid in previous:
                assert row == previous[iid], f"Prepared row changed: {iid}"
            else:
                S140.append(path, row)
            prepared[iid] = prompts, row
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        peak = max(peak, memguard.rss_mb())
        S148.progress("preflight", n, iid, started)
    assert len(prepared) == len(tasks) and set(previous) <= set(prepared)
    rows = [r for _, r in prepared.values()]
    tracked = (Path(__file__).resolve(), DEFINITION,
               ROOT / "scripts/2026-11-30-s3-statement-navigation.py")
    checks = {"tasks": len(rows), "frozen_rows_sha256": S148.text_hash(path),
              "rules_sha256": {p.relative_to(ROOT).as_posix(): S148.text_hash(p) for p in tracked},
              "candidates": sum(len(r["candidate_ids"]) for r in rows),
              "functions_with_excerpt_per_arm": sum(len(r["arms"]["A"]["excerpts"]) for r in rows),
              "tasks_with_excerpt": sum(bool(r["arms"]["A"]["excerpts"]) for r in rows),
              "changed_excerpts": sum(len(r["changed"]) for r in rows),
              "tasks_with_changed_excerpt": sum(bool(r["changed"]) for r in rows),
              "median_function_cap": statistics.median(r["per_function_excerpt_cap"] for r in rows),
              "summed_input_cap": sum(r["input_cap"] for r in rows),
              "max_input_cap": max(r["input_cap"] for r in rows),
              "total_input_estimate": {arm: sum(r["arms"][arm]["estimate"] for r in rows) for arm in ARMS}}
    check_path = out / "preflight" / "freeze.json"
    if check_path.exists():
        assert json.loads(check_path.read_text(encoding="utf-8")) == checks, "Preflight freeze changed"
    else:
        S143.write_json(check_path, checks)
    print(S142.dump(checks), flush=True)
    print(f"preflight elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)
    if not checks["changed_excerpts"]:
        raise RuntimeError("Preflight found no change in displayed excerpts")
    return prepared, checks


def decode(text, candidates):
    returned, partial = S148.values(text, "functions")
    allowed = set(candidates)
    picked, invalid, duplicate = [], 0, 0
    for item in returned[:ADDITIONS]:
        vid = item.get("id") if isinstance(item, dict) else item
        if type(vid) is not int or vid not in allowed:
            invalid += 1
        elif vid in picked:
            duplicate += 1
        else:
            picked.append(vid)
    return {"picked": picked, "returned": len(returned), "invalid": invalid, "duplicate": duplicate,
            "partial": partial, "over": max(0, len(returned) - ADDITIONS)}


def score_references():
    with (S142.PRECHECK / "tasks.jsonl").open(encoding="utf-8") as stream:
        targets = {row["iid"]: sorted(t["win_rank"] for t in row["targets_window"])
                   for row in map(json.loads, stream)}
    reference = {r["iid"]: r["b_hit"] for r in S142.rows(S143.REFERENCE)}
    assert sum(map(len, targets.values())) == 68 and sum(map(len, reference.values())) == 38
    return targets, reference


def run_arms(tasks, prepared, out, client):
    targets, reference = score_references()
    path = out / "rows.jsonl"
    rows = S148.indexed_rows(path)
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        if iid in rows:
            continue
        prompts, pre = prepared[iid]
        print(f"{n}/48 {iid}", flush=True)
        gold = set(targets[iid])
        direct = gold & set(pre["kept"])
        record = {"iid": iid, "targets": targets[iid], "kept": pre["kept"], "direct_hits": sorted(direct),
                  "reference_hits": reference[iid], "arms": {}, "call_order": ARMS if n % 2 else ARMS[::-1],
                  "changed_target_excerpts": sorted(set(pre["changed"]) & gold),
                  "targets_with_excerpt": sorted({e[0] for e in pre["arms"]["A"]["excerpts"]} & gold)}
        for arm in record["call_order"]:
            event = client.once(iid, arm, prompts[arm])
            assert event["prompt_sha256"] == pre["arms"][arm]["prompt_sha256"]
            result = decode(event.get("text", ""), pre["candidate_ids"])
            added = gold & set(result["picked"])
            record["arms"][arm] = {**result, "final": pre["kept"] + result["picked"], "added": sorted(added),
                                   "hits": sorted(direct | added), "request_id": event["request_id"],
                                   "finish_reason": event.get("finish_reason"), "status": event["status"]}
        a, b = (set(record["arms"][arm]["hits"]) for arm in ARMS)
        record.update(B_gained=sorted(b - a), B_lost=sorted(a - b))
        S140.append(path, record)
        rows[iid] = record
        peak = max(peak, memguard.rss_mb())
        S148.progress("arms", n, iid, started)
    assert len(rows) == len(tasks) == 48
    return [rows[task["iid"]] for task in tasks], peak


def summarize(rows, events, history, checks, peak, out):
    def tokens(records):
        return sum((row.get("prompt_tokens") or 0) + (row.get("completion_tokens") or 0) for row in records)

    assert len(events) == len(rows) * len(ARMS) == 96
    totals = {stage: tokens(r[stage] for r in history.values()) for stage in ("full", "nav", "fill")}
    direct = sum(len(r["direct_hits"]) for r in rows)
    assert direct == 30
    arms = {}
    for arm in ARMS:
        arm_events = [e for e in events if e["stage"] == arm]
        results = [r["arms"][arm] for r in rows]
        final = sum(len(r["hits"]) for r in results)
        arms[arm] = {"final_hits": final, "recall10": final / 68, "recovered": final - direct,
                     "requests": len(arm_events), "ok": sum(e["status"] == "ok" for e in arm_events),
                     "finished_length": sum(r["finish_reason"] == "length" for r in results),
                     "zero_legal_picks": sum(not r["picked"] for r in results),
                     "invalid": sum(r["invalid"] for r in results), "duplicate": sum(r["duplicate"] for r in results),
                     "second_call_input_tokens": sum(e.get("prompt_tokens") or 0 for e in arm_events),
                     "second_call_total_tokens": tokens(arm_events),
                     "two_call_total_tokens": totals["full"] + tokens(arm_events),
                     "vs_140": S144.compare((r["reference_hits"], r["arms"][arm]["hits"]) for r in rows)}
    elapsed = (datetime.fromisoformat(events[-1]["finished_at"]) -
               datetime.fromisoformat(events[0]["sent_at"])).total_seconds()
    summary = {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(rows), "gold_window": 68,
               "first_hits": direct, "new_requests": len(events), "arms": arms, "preflight": checks,
               "B_vs_A": S144.compare((r["arms"]["A"]["hits"], r["arms"]["B"]["hits"]) for r in rows),
               "history_140": {"final_hits": 38, "three_call_total_tokens": sum(totals.values()),
                               "tokens_by_phase": totals},
               "missing_targets_with_excerpt": sum(len(r["targets_with_excerpt"]) for r in rows),
               "missing_targets_with_changed_excerpt": sum(len(r["changed_target_excerpts"]) for r in rows),
               "sampled_peak_rss_mib": round(peak, 1), "request_span_s": round(elapsed, 1)}
    S143.write_json(out / "summary.json", summary)
    print(S142.dump(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    tasks = S148.dataset()
    history, kept = history_for(tasks)
    prepared, checks = prepare(tasks, kept, history, out)
    if args.preflight:
        return
    client = S148.SingleAttemptClient(out)
    try:
        rows, peak = run_arms(tasks, prepared, out, client)
        summarize(rows, client.events, history, checks, peak, out)
    finally:
        client.close()


if __name__ == "__main__":
    main()
