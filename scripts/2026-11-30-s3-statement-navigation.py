"""Run a shared statement-navigation call and a gated, paired function-localization call."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import io
import json
import re
import time
import tokenize
import warnings
from bisect import bisect_left
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s144", ROOT / "scripts/2026-11-30-s3-frozen-nav-joint-fill.py")
S144 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S144)

import memguard  # noqa: E402

S140, S142, S143 = S144.S140, S144.S142, S144.S143
S137 = S140.S137
EXPERIMENT = "148-s3-statement-navigation"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
STATEMENTS = 20
FUNCTIONS = 10
SOURCE_CAP = 2000
BENCHMARK = 38
ARMS = ("A", "B")
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
OUTCOMES = (ast.Return, ast.Raise, ast.Assign, ast.AnnAssign, ast.AugAssign)
BRANCHES = (ast.If, ast.While)
READ = (
    "You are choosing source locations to inspect for a Python issue. Each function has a window ID. "
    "An @number at the end of a source line is a selectable location in that function. "
    "Select up to 20 locations most relevant to where the issue arises, most useful first. Select at most "
    "one per function. Use line 0 to request source for a function with no @number. Use only displayed IDs "
    "and labels. Return only JSON, for example {\"positions\":[[12,231],[8,0]]}.\n"
)
LOCATE = (
    "Read the issue and the candidate Python functions. Return up to 10 distinct function IDs most likely "
    "to require edits to resolve the issue, most likely first. Use only the supplied IDs. "
    "Return only JSON, for example {\"functions\":[12,8]}.\n"
)


def dataset():
    keys = ("iid", "n_func", "blocks", "keys", "prompts")
    with (S142.PRECHECK / "tasks.jsonl").open(encoding="utf-8") as stream:
        tasks = [{k: row[k] for k in keys} for row in map(json.loads, stream)]
    cohort, _ = S140.S.load_sample()
    assert [t["iid"] for t in tasks] == cohort and len(tasks) == len(set(cohort)) == 48
    return tasks


def continuations(node):
    for _, item in ast.iter_fields(node):
        if not isinstance(item, list) or not item:
            continue
        if all(isinstance(child, ast.stmt) for child in item):
            yield item
        else:
            for child in item:
                if isinstance(child, (ast.ExceptHandler, ast.match_case)):
                    yield from continuations(child)


class SourceFile:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.comments = S137.comment_only_lines(text)
        self.nodes = {}
        self.colons = []
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return
        self.nodes = {(n.lineno, n.end_lineno): n for n in ast.walk(tree)
                      if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.colons = [t.start for t in tokenize.generate_tokens(io.StringIO(text).readline)
                       if t.type == tokenize.OP and t.string == ":"]

    def column(self, line, byte_offset):
        return len(self.lines[line - 1].encode()[:byte_offset].decode())

    def branch_header(self, node):
        test_end = node.test.end_lineno
        after_test = bisect_left(self.colons, (test_end, self.column(test_end, node.test.end_col_offset)))
        if after_test == len(self.colons):
            return None
        line, col = self.colons[after_test]
        first = node.body[0]
        if (line, col) < (first.lineno, self.column(first.lineno, first.col_offset)):
            return node.lineno, line
        return None

    def opposite_header(self, node):
        if not node.orelse:
            return None
        indent = self.column(node.lineno, node.col_offset)
        for line in range(node.body[-1].end_lineno, node.orelse[0].lineno + 1):
            text = self.lines[line - 1]
            if re.match(r"else\s*:", text[indent:]) and not text[:indent].strip():
                return line, line
        return None

    def sites(self, start, end):
        function = self.nodes.get((start, end))
        if function is None:
            return {}, None
        doc = S137.doc_span(function)
        sites = {}

        def visit(body, controls):
            for node in body:
                if isinstance(node, NESTED) or (node.lineno, node.end_lineno) == doc:
                    continue
                span = (node.lineno, node.end_lineno)
                if isinstance(node, BRANCHES):
                    header = self.branch_header(node)
                    if header:
                        sites.setdefault(node.lineno, (header, controls, node))
                        visit(node.body, (*controls, (node, "body")))
                        visit(node.orelse, (*controls, (node, "orelse")))
                        continue
                sites.setdefault(node.lineno, (span, controls, None))
                for items in continuations(node):
                    visit(items, controls)

        visit(function.body, ())
        return sites, doc

    def numbered(self, head, body, member):
        start, end = member["start"], member["end"]
        line_ids = [i for i in range(start + 1, end + 1) if self.lines[i - 1].strip()][:len(body)]
        assert body == ["  " + self.lines[i - 1].rstrip() for i in line_ids], head
        sites, doc = self.sites(start, end)
        shown = set(line_ids)
        valid = {line for line, (span, _, _) in sites.items()
                 if line in shown and all(i in shown or not self.lines[i - 1].strip()
                                          for i in range(span[0], span[1] + 1))}
        protected = {i for line in valid for i in range(sites[line][0][0], sites[line][0][1] + 1)}
        tagged = [(text + f"  @{i}" if i in valid else text,
                   i not in protected and (i in self.comments or (doc is not None and doc[0] <= i <= doc[1])))
                  for i, text in zip(line_ids, body)]
        return tagged, sorted(valid)

    def pack(self, spans, budget, seen):
        if any(span is None for span in spans):
            return False, 0
        rows = {i for lo, hi in spans for i in range(lo, hi + 1) if self.lines[i - 1].strip()} - seen
        cost = sum(S137.line_tok("  " + self.lines[line - 1]) for line in rows)
        if cost > budget:
            return False, 0
        seen.update(rows)
        return True, cost

    def outcome(self, branch):
        options = [n for n in branch if isinstance(n, OUTCOMES)]
        terminal = next((n for n in options if isinstance(n, (ast.Return, ast.Raise))), None)
        chosen = terminal if terminal is not None else next(reversed(options), None)
        return (chosen.lineno, chosen.end_lineno) if chosen is not None else None


def window(task, world):
    payload = json.loads(task["prompts"]["A"][len(S140.S.TEXT_A):])
    assert len(payload["functions"]) == task["n_func"]
    members = {m["id"]: (block["path"], m) for block in task["blocks"] for m in block["members"]}
    assert set(members) == set(range(1, task["n_func"] + 1))
    index = {path: SourceFile(world.content[path]) for path in {path for path, _ in members.values()}}
    return payload, members, index


def first_input(task, world):
    payload, members, index = window(task, world)
    entries, allowed = [], []
    for vid, entry in enumerate(payload["functions"], 1):
        head, *body = entry.split("\n")
        path, member = members[vid]
        assert head.startswith(f"[{vid}]") and task["keys"][vid - 1] == [path, member["qname"]]
        tagged, labels = index[path].numbered(head, body, member)
        entries.append((head, tagged))
        allowed.append(labels)

    def prompt(compact):
        functions = ["\n".join([head, *(text for text, removable in lines if not (compact and removable))])
                     for head, lines in entries]
        return READ + json.dumps({"issue": payload["issue"], "functions": functions},
                                 ensure_ascii=False, separators=(",", ":"))

    text = prompt(False)
    compacted = S140.m.estimate(text) > S140.S.INPUT_CAP
    if compacted:
        text = prompt(True)
    estimate = S140.m.estimate(text)
    if estimate > S140.S.INPUT_CAP:
        raise ValueError(f"{task['iid']}: labelled window estimate {estimate} exceeds {S140.S.INPUT_CAP}")
    return text, allowed, {"iid": task["iid"], "snapshot_id": world.snapshot_id, "functions": len(allowed),
                           "sites": sum(map(len, allowed)), "without_numbered_site": sum(not x for x in allowed),
                           "compacted": compacted, "estimate": estimate, "prompt_sha256": S144.digest(text)}


def values(text, key):
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.match(rf'\s*{{\s*"{key}"\s*:\s*(\[.*)', text, re.S)
        return (S143.recover_array_prefix(match[1]) if match else []), bool(match)
    raw = parsed.get(key) if isinstance(parsed, dict) else None
    return (raw if isinstance(raw, list) else []), False


def decode_positions(text, allowed):
    raw, partial = values(text, "positions")
    chosen, seen = [], set()
    errors = {"invalid": 0, "duplicate": 0, "over": max(0, len(raw) - STATEMENTS), "partial": partial}
    for value in raw[:STATEMENTS]:
        if not isinstance(value, list) or len(value) != 2 or not all(type(n) is int for n in value):
            errors["invalid"] += 1
            continue
        vid, line = value
        if not 1 <= vid <= len(allowed) or (line not in (allowed[vid - 1] or [0])):
            errors["invalid"] += 1
        elif vid in seen:
            errors["duplicate"] += 1
        else:
            chosen.append(value)
            seen.add(vid)
    return chosen, errors


def section_source(source, lines):
    out = []
    for line in sorted(lines):
        if not out or out[-1]["lines"][-1] != line - 1:
            out.append({"lines": [], "source": []})
        out[-1]["lines"].append(line)
        out[-1]["source"].append("  " + source.lines[line - 1].rstrip())
    return out


def focus(candidates, budget):
    records = []
    for item in candidates:
        sf = item["file"]
        vid, line = item["chosen"]
        seen = set()
        site = sf.sites(item["start"], item["end"])[0].get(line)
        if line and site is None:
            raise RuntimeError(f"Validated source line shifted: {vid}:{line}")
        fitted, cost = sf.pack([site[0]], budget, seen) if site else (False, 0)
        budget -= cost
        records.append({"source": sf, "rows": seen, "cost": cost, "site": site if fitted else None,
                        "condition_spans": [], "outcome_spans": []})
    for rec in records:
        if not rec["site"]:
            continue
        _, controls, chosen_branch = rec["site"]
        sf = rec["source"]
        for branch, side in reversed(controls):
            header = sf.branch_header(branch)
            alternate = sf.opposite_header(branch) if side == "orelse" else None
            spans = [header] + ([alternate] if alternate else [])
            added, cost = sf.pack(spans, budget, rec["rows"])
            if added:
                rec["condition_spans"].extend(spans)
                rec["cost"] += cost
                budget -= cost
        rec["branches"] = ([(chosen_branch, "body"), (chosen_branch, "orelse")] if chosen_branch else []) + [
            (branch, "orelse" if side == "body" else "body") for branch, side in reversed(controls)
            if sf.branch_header(branch) in rec["condition_spans"]]
    for rec in records:
        sf = rec["source"]
        for branch, side in rec.get("branches", []):
            outcome = sf.outcome(getattr(branch, side))
            if outcome is None:
                continue
            spans = [outcome]
            if side == "orelse":
                header = sf.opposite_header(branch)
                if header:
                    spans.insert(0, header)
            added, cost = sf.pack(spans, budget, rec["rows"])
            if added:
                rec["outcome_spans"].extend(spans)
                rec["cost"] += cost
                budget -= cost
    return records, budget


def second_inputs(task, world, chosen):
    payload = json.loads(task["prompts"]["A"][len(S140.S.TEXT_A):])
    members = {m["id"]: (b["path"], m) for b in task["blocks"] for m in b["members"]}
    files, entries, signature_tokens = {}, [], 0
    for vid, line in chosen:
        path, member = members[vid]
        header = payload["functions"][vid - 1].split("\n", 1)[0]
        signature = header.split(" :: ", 1)[1]
        cost = S137.S127.tok(signature)
        if signature_tokens + cost > SOURCE_CAP:
            continue
        signature_tokens += cost
        if path not in files:
            files[path] = SourceFile(world.content[path])
        entries.append({"head": header, "file": files[path], "text": world.content[path], "chosen": [vid, line],
                        "start": member["start"], "end": member["end"]})
    focused, remaining_b = focus(entries, SOURCE_CAP - signature_tokens)
    rendered, diagnostics = {}, {}
    for arm in ARMS:
        remaining = SOURCE_CAP - signature_tokens if arm == "A" else remaining_b
        needs_fallback = len(entries) if arm == "A" else sum(not rec["rows"] for rec in focused)
        functions, detail = [], []
        for item, rec in zip(entries, focused):
            vid, line = item["chosen"]
            if arm == "B" and rec["rows"]:
                sections = section_source(rec["source"], rec["rows"])
                body = [f"  [source line {s['lines'][0]}]" + "\n" + "\n".join(s["source"]) for s in sections]
                info = {"mode": "focus", "tok": rec["cost"], "code_lines": len(rec["rows"]),
                        "selected_span": rec["site"][0], "condition_spans": rec["condition_spans"],
                        "outcome_spans": rec["outcome_spans"]}
            else:
                body, info = S137.render_exec(item["text"], item["start"], item["end"], remaining // needs_fallback)
                remaining -= info["tok"]
                needs_fallback -= 1
            functions.append("\n".join([item["head"], *body]))
            detail.append({"id": vid, "line": line, **info})
        total = signature_tokens + sum(d["tok"] for d in detail)
        assert total <= SOURCE_CAP and needs_fallback == 0
        diagnostics[arm] = {"source_tokens": total, "rendering": detail}
        rendered[arm] = LOCATE + S142.dump({"issue": payload["issue"], "functions": functions})
        assert S140.m.estimate(rendered[arm]) <= S140.S.INPUT_CAP
    ids = [item["chosen"][0] for item in entries]
    assert all([d["id"] for d in r["rendering"]] == ids for r in diagnostics.values())
    return {"iid": task["iid"], "ids": ids, "signature_tokens": signature_tokens,
            "arms": diagnostics, "prompts": rendered,
            "prompt_sha256": {arm: S144.digest(text) for arm, text in rendered.items()}}


class SingleAttemptClient(S140.Client):
    """Keep the existing model and throttle while charging every attempt to the stated cap."""

    def once(self, iid, stage, prompt):
        import openai

        digest = S144.digest(prompt)
        previous = [e for e in self.events if e["iid"] == iid and e["stage"] == stage]
        if previous:
            assert len(previous) == 1 and previous[0]["prompt_sha256"] == digest
            return previous[0]
        if sum(e["stage"] == stage for e in self.events) >= 48:
            raise RuntimeError(f"Reached the {stage} request limit")
        estimate = S140.m.estimate(prompt)
        self.gate.reserve_task(max(1, int(estimate * 1.15)))
        event = {"iid": iid, "stage": stage, "request_id": f"{iid}:{stage}:r1",
                 "estimate": estimate, "prompt_sha256": digest,
                 "sent_at": datetime.now().astimezone().isoformat()}
        S140.append(self.out / "started.jsonl", event)
        started = time.monotonic()
        try:
            response = self.client.chat.completions.create(
                model=S140.MODEL,
                messages=[{"role": "system", "content": S140.S135RUN.SYSTEM}, {"role": "user", "content": prompt}],
                temperature=0.3, max_tokens=512, response_format={"type": "json_object"},
                extra_body={"enable_thinking": False})
            choice = response.choices[0]
            event.update(status="ok", text=choice.message.content or "", finish_reason=choice.finish_reason,
                         prompt_tokens=getattr(response.usage, "prompt_tokens", None),
                         completion_tokens=getattr(response.usage, "completion_tokens", None))
        except openai.APIStatusError as exc:
            event.update(status="http_error", http=exc.status_code)
        except openai.APIError:
            event.update(status="outcome_unknown")
        event["latency_s"] = round(time.monotonic() - started, 3)
        event["finished_at"] = datetime.now().astimezone().isoformat()
        S140.append(self.out / "requests.jsonl", event)
        self.events.append(event)
        print(f"  {stage} {event['status']} tokens={event.get('prompt_tokens')} latency={event['latency_s']}s", flush=True)
        if event.get("http") in (401, 403):
            raise RuntimeError(f"Model request blocked by HTTP {event['http']}")
        if event.get("http") == 429:
            self.gate.on_reject()
        return event


def text_hash(path):
    return S144.digest(path.read_text(encoding="utf-8"))


def prepared_first(tasks, out):
    inputs, metadata = {}, []
    started = time.monotonic()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            prompt, allowed, meta = first_input(task, world)
            inputs[iid] = (prompt, allowed)
            metadata.append(meta)
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        progress("preflight", n, iid, started)
    preflight = {"model": S140.MODEL, "tasks": metadata, "source_cap": SOURCE_CAP,
                 "sha256": {p.relative_to(ROOT).as_posix(): text_hash(p) for p in (Path(__file__).resolve(), DEFINITION)},
                 "max_estimate": max(r["estimate"] for r in metadata), "sum_estimates": sum(r["estimate"] for r in metadata)}
    path = out / "preflight.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == preflight, "Frozen first-round inputs changed"
    else:
        S143.write_json(path, preflight)
    print(f"preflight complete: tasks={len(tasks)} max_estimate={preflight['max_estimate']} "
          f"sum_estimates={preflight['sum_estimates']}", flush=True)
    return inputs


def progress(stage, n, iid, started):
    rss = memguard.check(S140.S.RSS_LIMIT, iid)
    if n == 1 or n % 4 == 0 or n == 48:
        print(f"{stage} {n}/48 {iid} rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
              f"elapsed={time.monotonic()-started:.0f}s", flush=True)


def indexed_rows(path):
    rows = S142.rows(path)
    indexed = {r["iid"]: r for r in rows}
    assert len(rows) == len(indexed), path
    return indexed


def stage_first(tasks, inputs, out, client):
    log = out / "first" / "rows.jsonl"
    first = indexed_rows(log)
    started = time.monotonic()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        if iid in first:
            continue
        prompt, allowed = inputs[iid]
        event = client.once(iid, "read", prompt)
        chosen, checks = decode_positions(event.get("text", ""), allowed)
        row = {"iid": iid, "positions": chosen, "checks": checks,
               "request_id": event["request_id"], "status": event["status"],
               "finish_reason": event.get("finish_reason"), "prompt_sha256": event["prompt_sha256"]}
        S140.append(log, row)
        first[iid] = row
        progress("read", n, iid, started)
    assert set(first) == set(inputs)
    return first


def stage_pack(tasks, first, out):
    log = out / "second" / "inputs.jsonl"
    prepared = indexed_rows(log)
    started = time.monotonic()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        if iid in prepared:
            continue
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            packed = second_inputs(task, world, first[iid]["positions"])
            S140.append(log, packed)
            prepared[iid] = packed
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        progress("pack", n, iid, started)
    assert set(first) == set(prepared)
    seal = {"first_sha256": text_hash(out / "first" / "rows.jsonl"), "inputs_sha256": text_hash(log)}
    freeze = out / "second" / "freeze.json"
    if freeze.exists():
        assert json.loads(freeze.read_text(encoding="utf-8")) == seal
    else:
        S143.write_json(freeze, seal)
    return prepared


def score_gate(tasks, prepared, out):
    labels = S140.S.E.load_gold(set(prepared))
    detail = []
    for task in tasks:
        iid = task["iid"]
        gold = set(labels[iid]["targets"])
        canonical = {}
        for i, key in enumerate(task["keys"], 1):
            canonical.setdefault(tuple(key), i)
        # 140 assigns a repeated (path, qualified name) to its first window ID.
        targets = sorted(canonical[key] for key in gold if key in canonical)
        packed = prepared[iid]
        reachable = sorted(set(targets) & set(packed["ids"]))
        readable = {arm: sorted(set(targets) & {d["id"] for d in a["rendering"] if d["code_lines"]})
                    for arm, a in packed["arms"].items()}
        detail.append({"iid": iid, "targets": targets, "reachable": reachable, "readable": readable,
                       "upper": min(FUNCTIONS, len(reachable))})
    assert sum(len(r["targets"]) for r in detail) == 68
    upper = sum(r["upper"] for r in detail)
    gate = {"tasks": len(tasks), "gold_window": 68, "upper": upper, "benchmark_140": BENCHMARK,
            "run_second": upper > BENCHMARK, "rows": detail,
            "readable_upper": {arm: sum(min(FUNCTIONS, len(r["readable"][arm])) for r in detail) for arm in ARMS},
            "signature_only_requests": sum(d["line"] == 0 for row in prepared.values()
                                           for d in row["arms"]["A"]["rendering"]),
            "positions_focused": sum(d["mode"] == "focus" for row in prepared.values()
                                     for d in row["arms"]["B"]["rendering"]),
            "candidates": sum(len(row["ids"]) for row in prepared.values())}
    S143.write_json(out / "gate.json", gate)
    print(S142.dump({k: v for k, v in gate.items() if k != "rows"}), flush=True)
    return gate


def final_reply(text, ids):
    raw, partial = values(text, "functions")
    final, invalid, duplicate = [], 0, 0
    for vid in raw[:FUNCTIONS]:
        if isinstance(vid, dict):
            vid = vid.get("id")
        if type(vid) is not int or vid not in ids:
            invalid += 1
        elif vid in final:
            duplicate += 1
        else:
            final.append(vid)
    return {"final": final, "invalid": invalid, "duplicate": duplicate,
            "over": max(0, len(raw) - FUNCTIONS), "partial": partial}


def stage_second(tasks, prepared, gate, out, client):
    scored = {r["iid"]: r["targets"] for r in gate["rows"]}
    ref = {r["iid"]: r["b_hit"] for r in S142.rows(S143.REFERENCE)}
    log = out / "rows.jsonl"
    done = indexed_rows(log)
    started = time.monotonic()
    for n, task in enumerate(tasks, 1):
        iid = task["iid"]
        if iid in done:
            continue
        packed = prepared[iid]
        order = ARMS if n % 2 else ARMS[::-1]
        results = {}
        for arm in order:
            prompt = packed["prompts"][arm]
            assert packed["prompt_sha256"][arm] == S144.digest(prompt)
            event = client.once(iid, arm, prompt)
            result = final_reply(event.get("text", ""), packed["ids"])
            results[arm] = {**result, "hits": sorted(set(scored[iid]) & set(result["final"])),
                            "status": event["status"], "request_id": event["request_id"],
                            "finish_reason": event.get("finish_reason")}
        a, b = (set(results[arm]["hits"]) for arm in ARMS)
        row = {"iid": iid, "targets": scored[iid], "history_140": ref[iid], "ids": packed["ids"],
               "call_order": order, "arms": results, "B_gained": sorted(b - a), "B_lost": sorted(a - b)}
        S140.append(log, row)
        done[iid] = row
        progress("locate", n, iid, started)
    return list(done.values())


def summarize(first, gate, final, events, out):
    history = [e for e in S142.rows(S143.REFERENCE.with_name("requests.jsonl")) if e["status"] == "ok"]
    assert len(history) == 144

    def tokens(events):
        return {k: sum(e.get(k) or 0 for e in events) for k in ("prompt_tokens", "completion_tokens")}

    groups = {stage: [e for e in events if e["stage"] == stage] for stage in ("read", *ARMS)}
    use = {stage: {"attempts": len(group), "ok": sum(e["status"] == "ok" for e in group), **tokens(group)}
           for stage, group in groups.items()}
    original = tokens(history)
    summary = {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(first), "requests": len(events),
               "tokens_by_stage": use, "gate": {k: v for k, v in gate.items() if k != "rows"},
               "history_140": {"hits": BENCHMARK, **original, "total_tokens": sum(original.values())},
               "first_decode": {"chosen": sum(len(r["positions"]) for r in first.values()),
                                "partial": sum(r["checks"]["partial"] for r in first.values()),
                                "invalid": sum(r["checks"]["invalid"] for r in first.values()),
                                "finish_length": sum(r["finish_reason"] == "length" for r in first.values())}}
    if final:
        assert len(final) == len(first) == 48
        summary["arms"] = {}
        for arm in ARMS:
            hits = sum(len(r["arms"][arm]["hits"]) for r in final)
            combined = {k: use["read"][k] + use[arm][k] for k in original}
            summary["arms"][arm] = {"hits": hits, "recall_at_10": hits / 68, **combined,
                                    "total_tokens": sum(combined.values()),
                                    "vs_140": S144.compare((r["history_140"], r["arms"][arm]["hits"]) for r in final)}
        summary["B_vs_A"] = S144.compare((r["arms"]["A"]["hits"], r["arms"]["B"]["hits"]) for r in final)
    S143.write_json(out / "summary.json", summary)
    print(S142.dump(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning, module="ast")
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    tasks = dataset()
    if not args.preflight and (out / "second" / "freeze.json").exists():
        first = indexed_rows(out / "first" / "rows.jsonl")
        sealed = indexed_rows(out / "second" / "inputs.jsonl")
        assert set(first) == set(sealed) == {task["iid"] for task in tasks}
        prepared = stage_pack(tasks, first, out)
        events = S142.rows(out / "requests.jsonl")
        shared = {e["iid"]: e for e in events if e["stage"] == "read"}
        assert len(shared) == sum(e["stage"] == "read" for e in events) == len(first)
        assert all(shared[iid]["prompt_sha256"] == row["prompt_sha256"] and
                   shared[iid]["request_id"] == row["request_id"] for iid, row in first.items())
        gate = score_gate(tasks, prepared, out)
        if gate["run_second"]:
            client = SingleAttemptClient(out)
            try:
                final = stage_second(tasks, prepared, gate, out, client)
                events = client.events
            finally:
                client.close()
        else:
            assert not any(e["stage"] in ARMS for e in events)
            final = []
        summarize(first, gate, final, events, out)
        return
    inputs = prepared_first(tasks, out)
    if args.preflight:
        return
    client = SingleAttemptClient(out)
    try:
        first = stage_first(tasks, inputs, out, client)
        del inputs
        gc.collect()
        prepared = stage_pack(tasks, first, out)
        gate = score_gate(tasks, prepared, out)
        final = stage_second(tasks, prepared, gate, out, client) if gate["run_second"] else []
        summarize(first, gate, final, client.events, out)
    finally:
        client.close()


if __name__ == "__main__":
    main()
