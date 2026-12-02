"""Freeze scope fact packets, enumerate exact bindings, and score zero-call ceilings."""
from __future__ import annotations

import argparse
import ast
import gc
import gzip
import importlib.util
import json
import re
import statistics
import time
import warnings
from collections import Counter, defaultdict, deque
from itertools import combinations
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("r159", ROOT / "scripts/2026-12-02-s3-gold-replay.py")
R159 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R159)
S153, S146, S140, S155 = R159.S153, R159.S146, R159.S140, R159.S155
memguard = R159.memguard
EXPERIMENT = "162-s3-static-constraint-localization"
RUNS = R159.S156.S154.S142.RUNS
REF125 = RUNS / "125-multiquery-rerank/20261126-arms"
REF159 = RUNS / "159-s3-gold-audit/20261202T111112-offline"
MAX_OUT = 10
PASS_HITS = 195
IDENT = re.compile(r"\b[^\W\d]\w*\b")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
STOP = (*FUNCTIONS, ast.ClassDef, ast.Lambda)
PREFIX = {
    "name": 'Localize up to ten functions to edit. Resolve each entry to an exact visible function name in the specified scope. Use scope IDs and exact identifiers appearing in the issue or shown source facts. Return only JSON {"locations":[{"scope":1,"name":"example"}]}.\n',
    "constraint": 'Localize up to ten functions to edit. Specify a scope and either an exact visible function name or one or two shown source-fact IDs. All facts in an entry must hold in the same function. Return only JSON {"locations":[{"scope":1,"name":"example"},{"scope":2,"facts":[3,7]}]}.\n',
}


def jload(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalized(s):
    return " ".join(s.split())


def identifiers(s):
    return set(IDENT.findall(s))


def member_records(meta, files):
    by_scope = {}
    members = {}
    pos = {path: i for i, path in enumerate(files)}
    entries = sorted(enumerate(meta, 1), key=lambda pair: (pos[pair[1]["path"]], pair[1]["start"], pair[0]))
    for i, item in entries:
        path, qname = item["path"], item["qname"]
        key = S140.S135.scope_key(path, qname)
        scope = by_scope.setdefault(key, {"scope": len(by_scope)+1, "path": path, "name": key[1], "members": []})
        scope["members"].append(i)
        members[i] = {"key": [path, qname], "span": [item["start"], item["end"]],
                      "leaf": qname.rsplit(".", 1)[-1], "scope": scope["scope"]}
    return list(by_scope.values()), members


class ParsedSource:
    def __init__(self, content):
        self.content = content
        self.lines = content.splitlines()
        self.offsets = [line.encode("utf-8") for line in self.lines]
        try:
            tree = ast.parse(content)
        except SyntaxError:
            self.nodes = {}
            self.parse_error = True
        else:
            self.nodes = {(n.lineno, n.end_lineno): n for n in ast.walk(tree) if isinstance(n, FUNCTIONS)}
            self.parse_error = False

    def text(self, node):
        lo, hi = node.lineno-1, node.end_lineno-1
        col, end = node.col_offset, node.end_col_offset
        if lo == hi:
            return normalized(self.offsets[lo][col:end].decode())
        # Limit full expressions so a dropped long expression cannot dominate the packet.
        if hi-lo > 3:
            return ""
        return normalized(b"\n".join([self.offsets[lo][col:], *self.offsets[lo+1:hi], self.offsets[hi][:end]]).decode())

    def facts(self, lo, hi):
        fn = self.nodes.get((lo, hi))
        if fn is None:
            return []
        pending = list(reversed(fn.body))
        result = []
        while pending:
            node = pending.pop()
            if isinstance(node, STOP):
                continue
            pending.extend(reversed(list(ast.iter_child_nodes(node))))
            category = value = None
            end = getattr(node, "end_lineno", None)
            if isinstance(node, (ast.If, ast.While)):
                test = self.text(node.test)
                if test:
                    category = "BRANCH"
                    value = f"{'if' if isinstance(node, ast.If) else 'while'} {test}"
                    end = node.test.end_lineno
                    exits = [s for s in node.body if isinstance(s, (ast.Return, ast.Raise))]
                    if len(exits) == 1:
                        exit_ = exits[0]
                        if isinstance(exit_, ast.Raise) and isinstance(exit_.exc, ast.Call):
                            exit_text = "raise " + self.text(exit_.exc.func)
                        else:
                            exit_text = self.text(exit_)
                        if exit_text:
                            value += " => " + exit_text
                            end = exit_.end_lineno
            elif isinstance(node, (ast.Return, ast.Raise)):
                category = "RETURN" if isinstance(node, ast.Return) else "RAISE"
                value = self.text(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                category, value = "WRITE", self.text(node)
            elif isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, ast.Load):
                category, value = "READ", self.text(node)
            elif isinstance(node, ast.Call):
                category, value = "CALL", self.text(node)
            if category and value and len(value) <= 140:
                result.append((category, value, node.lineno, end))
        return result


def gather(scopes, members, content):
    parsed = {}
    dictionaries = {}
    missing = Counter()
    for scope in scopes:
        sid, path = scope["scope"], scope["path"]
        if path not in parsed:
            parsed[path] = ParsedSource(content[path])
            missing["unparsed_files"] += parsed[path].parse_error
        segment = parsed[path]
        registry = {}
        for i in scope["members"]:
            member = members[i]
            lo, hi = member["span"]
            if (lo, hi) not in segment.nodes:
                missing["unbound_function_spans"] += 1
                continue
            for category, value, start, end in segment.facts(lo, hi):
                entry = registry.setdefault((category, value), {"scope": sid, "kind": category,
                                                                "text": value, "support": defaultdict(set)})
                entry["support"][i].add((start, end))
        dictionaries[sid] = [{**fact, "support": {i: sorted(lines) for i, lines in fact["support"].items()}}
                             for fact in registry.values()]
    return dictionaries, dict(missing)


def rotate(queues):
    pending = deque(iter(q) for q in queues if q)
    while pending:
        q = pending.popleft()
        value = next(q, None)
        if value is not None:
            yield value
            pending.append(q)


def issued_facts(scopes, members, facts, names, files):
    by_file = {path: {True: [], False: []} for path in files}
    for scope in scopes:
        for entry in facts[scope["scope"]]:
            priority = bool(names & identifiers(entry["text"])) or any(members[i]["leaf"] in names for i in entry["support"])
            by_file[scope["path"]][priority].append(entry)
    for priority in (True, False):
        yield from rotate([by_file[p][priority] for p in files])


def directory(scopes, files):
    by_file = defaultdict(list)
    for s in scopes:
        by_file[s["path"]].append(f'S{s["scope"]} {s["name"]}')
    return "Scopes\n" + "\n".join(path + ("\n" + "\n".join(by_file[path]) if by_file[path] else "") for path in files)


def line_for(fact, i):
    return f'\nF{i} S{fact["scope"]} {fact["kind"]} {fact["text"]}'


def estimate(body):
    return {k: S140.m.estimate(prefix + body) for k, prefix in PREFIX.items()}


def pack(issue, files, scopes, members, facts, cap):
    base = "Issue\n" + issue + "\n\n" + directory(scopes, files) + "\n\nFacts"
    visible = {s["scope"] for s in scopes}
    base_cost = max(estimate(base).values())
    if base_cost > cap:
        head = "Issue\n" + issue + "\n\n" + directory([], files) + "\n\nFacts"
        retained = []
        # The same order is used to break budget ties between scope entries.
        for q in rotate([[s for s in scopes if s["path"] == path] for path in files]):
            trial = "Issue\n" + issue + "\n\n" + directory([*retained, q], files) + "\n\nFacts"
            if max(estimate(trial).values()) <= cap:
                retained.append(q)
        base = "Issue\n" + issue + "\n\n" + directory(retained, files) + "\n\nFacts" if retained else head
        base_cost = max(estimate(base).values())
        visible = {s["scope"] for s in retained}
    if base_cost > cap:
        return None, set(), [], {}
    ordered = issued_facts((s for s in scopes if s["scope"] in visible), members, facts, identifiers(issue), files)
    encoding = S140.m.ENCODING
    parts = []
    chosen = []
    remaining = cap - base_cost
    for f in ordered:
        frag = line_for(f, len(parts)+1)
        cost = len(encoding.encode_ordinary(frag))
        if cost > remaining:
            if remaining < 6:
                break
            continue
        parts.append(frag)
        chosen.append({"id": len(parts), **f})
        remaining -= cost
    body = base + "".join(parts)
    estimates = estimate(body)
    while max(estimates.values()) > cap:
        parts.pop()
        chosen.pop()
        body = base + "".join(parts)
        estimates = estimate(body)
    return body, visible, chosen, estimates


def serial_file(out, iid):
    return out / "inputs" / f"{iid}.json.gz"


def load_packet(out, iid):
    with gzip.open(serial_file(out, iid), "rt", encoding="utf-8") as f:
        return json.load(f)


def source_stage(out, limit=None):
    windows = S155.original_windows()
    all_ids = sorted(windows)
    ids = all_ids[:limit]
    issues = S153.load_issues(ids)
    cap = {r["iid"]: r["estimate"] for r in S153.jsonl(REF125 / "requests.jsonl")
           if r["stage"] == "B" and r["status"] == "ok"}
    assert set(cap) == set(all_ids) and len(all_ids) == 299
    path = out / "inputs/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    S153.freeze_file(out / "sample.json", {"experiment": EXPERIMENT, "ids": all_ids,
                     "source_window_sha256": S153.text_hash(R159.S127.SOURCE),
                     "125_budget_sha256": S146.sha(json.dumps(cap, sort_keys=True)),
                     "runner_sha256": S153.text_hash(Path(__file__))})
    done = S153.clean_stage(path, all_ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            assert S155.digest(serial_file(out, iid)) == done[iid]["packet_sha256"]
            continue
        world = None
        try:
            files = windows[iid]
            assert len(files) == 15
            issue = issues[iid]
            world = S140.P1.P1World(iid, query_mode="single")
            meta = R159.fast_window(world, set(files), S140.P0.tokenize_text(issue))
            scopes, members = member_records(meta, files)
            facts, unknown = gather(scopes, members, world.content)
            body, visible, packed, estimates = pack(issue, files, scopes, members, facts, cap[iid])
            candidate_sha = S146.sha(json.dumps([(m["path"], m["qname"]) for m in meta], ensure_ascii=False))
            item = {"iid": iid, "snapshot_id": world.snapshot_id, "files": files, "issue": issue, "body": body,
                    "scopes": [s for s in scopes if s["scope"] in visible], "members": members, "facts": packed,
                    "prefix": PREFIX, "window_order_sha256": candidate_sha}
            packet = serial_file(out, iid)
            tmp = packet.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(json.dumps(item, ensure_ascii=False).encode("utf-8"), mtime=0))
            tmp.replace(packet)
            S140.append(path, {"iid": iid, "snapshot_id": world.snapshot_id, "packet_sha256": S155.digest(packet),
                              "body_sha256": S146.sha(body) if body is not None else None,
                              "cap": cap[iid], "estimate": estimates,
                              "window_order_sha256": candidate_sha, "functions": len(members), "scopes_total": len(scopes),
                              "scopes_visible": len(visible), "facts_visible": len(packed),
                              "facts_total": sum(map(len, facts.values())), "unknown": unknown})
        finally:
            if world is not None:
                world.close()
            del world
            if memguard.rss_mb() > 1000:
                R159.file_functions.cache_clear()
            gc.collect()
        S153.progress("pack", n, len(ids), iid, started)
    rows = S153.clean_stage(path, all_ids)
    if limit is None:
        assert set(rows) == set(all_ids)
        summary = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "scopes_omitted": sum(
                    r["scopes_total"]-r["scopes_visible"] for r in rows.values()),
                   "file_windows": sum(r["functions"] for r in rows.values()),
                   "facts_visible": sum(r["facts_visible"] for r in rows.values()),
                   "facts_total": sum(r["facts_total"] for r in rows.values()),
                   "input_median": {a: statistics.median(r["estimate"][a] for r in rows.values() if r["estimate"])
                                    for a in PREFIX},
                   "budget_median": statistics.median(r["cap"] for r in rows.values()),
                   "budget_over": sum(max(r["estimate"].values(), default=0) > r["cap"] for r in rows.values()),
                   "unpackable_tasks": sum(not r["estimate"] for r in rows.values())}
        S153.freeze_file(path.with_name("freeze.json"), summary)
        print(json.dumps(summary), flush=True)


def frozen_stage(out, name, ids):
    path = out / name / "rows.jsonl"
    manifest = jload(path.with_name("freeze.json"))
    rows = S153.indexed(path)
    assert set(rows) == set(ids) and len(rows) == manifest["tasks"]
    assert S153.text_hash(path) == manifest["rows_sha256"], path
    return rows, manifest


def bindings(packet):
    methods = ("name", "one_fact", "two_facts")
    counts = {method: dict.fromkeys(("unique", "ambiguous", "empty"), 0) for method in methods}
    found = {}
    members = packet["members"]
    issue_names = identifiers(packet["issue"])
    facts_by_scope = defaultdict(list)
    for fact in packet["facts"]:
        facts_by_scope[fact["scope"]].append(fact)

    def record(method, matched, expression, support):
        state = "unique" if len(matched) == 1 else "ambiguous" if matched else "empty"
        counts[method][state] += 1
        if state == "unique":
            member = next(iter(matched))
            witnesses = found.setdefault(member, {})
            if method not in witnesses:
                witnesses[method] = {**expression, "support": support(member)}

    for scope in packet["scopes"]:
        sid = scope["scope"]
        facts = facts_by_scope[sid]
        named_in_fact = {}
        for fact in facts:
            for name in identifiers(fact["text"]):
                named_in_fact.setdefault(name, fact["id"])
        physical = defaultdict(set)
        for member_id in scope["members"]:
            member_id = str(member_id)
            physical[members[member_id]["leaf"]].add(member_id)
        for name in sorted(physical.keys() & (issue_names | named_in_fact.keys())):
            record("name", physical[name], {"scope": sid, "name": name},
                   lambda m: {"function_start": members[m]["span"][0],
                              "visible_in": "issue" if name in issue_names else named_in_fact[name]})

        support_sets = {f["id"]: f["support"].keys() for f in facts}
        for fact in facts:
            record("one_fact", support_sets[fact["id"]], {"scope": sid, "facts": [fact["id"]]},
                   lambda m: [fact["support"][m]])
        for a, b in combinations(facts, 2):
            record("two_facts", support_sets[a["id"]] & support_sets[b["id"]],
                   {"scope": sid, "facts": [a["id"], b["id"]]},
                   lambda m: [a["support"][m], b["support"][m]])
    return found, counts


def bind_stage(out):
    ids = jload(out / "sample.json")["ids"]
    rows, input_freeze = frozen_stage(out, "inputs", ids)
    path = out / "bindings/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for index, iid in enumerate(ids, 1):
        if iid in done:
            assert done[iid]["packet_sha256"] == rows[iid]["packet_sha256"]
            continue
        packet_sha = S155.digest(serial_file(out, iid))
        assert packet_sha == rows[iid]["packet_sha256"], iid
        packet = load_packet(out, iid)
        witnesses, counts = bindings(packet)
        bound = [{"member": i, "key": packet["members"][i]["key"], "witnesses": w}
                 for i, w in sorted(witnesses.items(), key=lambda item: int(item[0]))]
        S140.append(path, {"iid": iid, "packet_sha256": packet_sha, "bindings": bound, "counts": counts})
        S153.progress("bind", index, len(ids), iid, started)
    done = S153.indexed(path)
    assert set(done) == set(ids)
    totals = {method: dict(sum((Counter(r["counts"][method]) for r in done.values()), Counter()))
              for method in ("name", "one_fact", "two_facts")}
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path),
                     "input_rows_sha256": input_freeze["rows_sha256"], "expression_counts": totals})
    print(json.dumps(totals), flush=True)


def score_stage(out):
    ids = jload(out / "sample.json")["ids"]
    inputs, input_freeze = frozen_stage(out, "inputs", ids)
    bound, bound_freeze = frozen_stage(out, "bindings", ids)
    assert bound_freeze["input_rows_sha256"] == input_freeze["rows_sha256"]

    gold = R159.frozen_gold(REF159)
    history = S153.indexed(REF125 / "rows.jsonl")
    replay, replay_freeze = frozen_stage(REF159, "replay", ids)
    gold_sha = S153.text_hash(REF159 / "gold/rows.jsonl")
    assert replay_freeze["gold_sha256"] == gold_sha
    assert set(gold) == set(history) == set(ids)
    path = out / "score/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)

    def keys(values):
        return {tuple(v) for v in values}

    for iid in ids:
        r, prior = inputs[iid], replay[iid]
        assert r["snapshot_id"] == prior["snapshot_id"], iid
        assert r["window_order_sha256"] == prior["window_order_sha256"], iid
        assert r["packet_sha256"] == bound[iid]["packet_sha256"], iid
        targets = keys(prior["new_targets_window"])
        assert targets <= keys(gold[iid]["targets"]), iid
        baseline = history[iid]["arms"]["B"]
        old_hits = targets & keys(baseline["final"][:MAX_OUT])
        outside = targets - keys(baseline["cand"])
        routes = bound[iid]["bindings"]
        by_name = {tuple(b["key"]) for b in routes if "name" in b["witnesses"]}
        by_one = {tuple(b["key"]) for b in routes if "one_fact" in b["witnesses"]}
        by_any = {tuple(b["key"]) for b in routes}
        views = {}
        for method, reachable in (("name", by_name), ("name_or_one_fact", by_name | by_one),
                                  ("name_or_constraints", by_any)):
            views[method] = {"reachable_functions": len(reachable), "reachable_targets": sorted(targets & reachable),
                             "top10_ceiling": min(MAX_OUT, len(targets & reachable)),
                             "preserved_125_hits": sorted(old_hits & reachable),
                             "reachable_outside_125": sorted(outside & reachable)}
        item = {"iid": iid, "target_window": sorted(targets), "125_hits": sorted(old_hits),
                "outside_125": sorted(outside), "views": views}
        item = json.loads(json.dumps(item))
        if iid in done:
            assert done[iid] == item, iid
        else:
            S140.append(path, item)

    items = S153.indexed(path)
    totals = {"tasks": len(items), "window_targets": sum(len(r["target_window"]) for r in items.values()),
              "125_hits": sum(len(r["125_hits"]) for r in items.values()),
              "outside_125": sum(len(r["outside_125"]) for r in items.values()), "views": {}}
    for method in ("name", "name_or_one_fact", "name_or_constraints"):
        views = [r["views"][method] for r in items.values()]
        totals["views"][method] = {
            "top10_ceiling": sum(v["top10_ceiling"] for v in views),
            "reachable_functions": sum(v["reachable_functions"] for v in views),
            **{k: sum(len(v[k]) for v in views) for k in
               ("reachable_targets", "preserved_125_hits", "reachable_outside_125")}}
    totals["threshold"] = PASS_HITS
    totals["passed"] = totals["views"]["name_or_constraints"]["top10_ceiling"] > PASS_HITS
    totals["model_requests"] = 0
    totals["issue_executions"] = 0
    S153.freeze_file(path.with_name("freeze.json"), {**totals, "rows_sha256": S153.text_hash(path),
                     "binding_rows_sha256": bound_freeze["rows_sha256"],
                     "gold_rows_sha256": gold_sha,
                     "125_rows_sha256": S153.text_hash(REF125 / "rows.jsonl")})
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "bind", "score", "all"))
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.stage != "prepare":
        parser.error("--limit is only valid for prepare")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch()
    if args.stage in {"prepare", "all"}:
        source_stage(args.outdir, args.limit)
        R159.file_functions.cache_clear()
    if args.stage in {"bind", "all"}:
        bind_stage(args.outdir)
    if args.stage in {"score", "all"}:
        score_stage(args.outdir)


if __name__ == "__main__":
    main()
