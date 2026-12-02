"""Pack source lookup keys, freeze unique AST bindings, and score windows."""
from __future__ import annotations

import argparse
import ast
import gzip
import importlib.util
import json
import sqlite3
import statistics
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s162", ROOT / "scripts/2026-12-02-s3-static-constraint-localization.py")
S162 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S162)
S140, S146, S153, S155 = S162.S140, S162.S146, S162.S153, S162.S155
EXPERIMENT = "163-s3-source-lookup-keys"
OFFLINE = S162.RUNS / "162-s3-static-constraint-localization/20261202T210111-offline"
GENERIC = {"self", "cls", "args", "kwargs"}
OPS = ("read", "write", "call", "branch", "return", "raise", "branch_return", "branch_raise")
COMMON = (
    "Locate up to ten Python functions to edit, ordered by relevance to the issue. "
    "The source key directory lists identifiers found in each scope. "
    "The issue and source key directory supply visible identifiers. Use the scope number after S. "
)
PREFIX = {
    "name": COMMON + 'Specify an exact visible function name in a scope. Return only JSON '
            '{"locations":[{"scope":1,"name":"example"}]}.\n\n',
    "constraint": COMMON + 'Specify an exact visible function name or a visible key and an operation in a scope. '
                  'Operations are read, write, call, branch, return, raise, branch_return and branch_raise. '
                  'Use the key tested in a condition for branch, branch_return and branch_raise. '
                  'For the last two, the condition directly leads to a return or raise. '
                  'Each lookup must match exactly one function in the scope. Return only JSON '
                  '{"locations":[{"scope":1,"name":"example"},{"scope":2,"key":"_field","op":"branch_return"}]}.\n\n',
}


def symbol(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def operand_keys(node):
    keys = set()
    pending = [node] if node is not None else []
    while pending:
        part = pending.pop()
        if isinstance(part, S162.STOP):
            continue
        if key := symbol(part):
            keys.add(key)
        pending.extend(ast.iter_child_nodes(part))
    return keys


def body_operations(fn):
    """Keep the first exact source range for each key and operation."""
    locations = {}
    catalog = {}
    pending = list(reversed(fn.body))

    def add(keys, op, lo, hi):
        for key in keys:
            locations.setdefault((key, op), (lo, hi))

    while pending:
        node = pending.pop()
        if isinstance(node, S162.STOP):
            continue
        pending.extend(reversed(list(ast.iter_child_nodes(node))))
        if isinstance(node, (ast.Name, ast.Attribute)):
            key = symbol(node)
            if isinstance(node, ast.Attribute):
                catalog.setdefault(key, None)
            if isinstance(node.ctx, (ast.Load, ast.Store, ast.Del)):
                add([key], "read" if isinstance(node.ctx, ast.Load) else "write", node.lineno, node.end_lineno)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if key := symbol(node.value):
                add([key], "write", node.lineno, node.end_lineno)
        elif isinstance(node, ast.Call):
            if key := symbol(node.func):
                catalog.setdefault(key, None)
                add([key], "call", node.lineno, node.end_lineno)
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
            keys = operand_keys(node.test)
            add(keys, "branch", node.lineno, node.test.end_lineno)
            if isinstance(node, (ast.If, ast.While)):
                first = node.body[0]
                if isinstance(first, (ast.Return, ast.Raise)):
                    op = "branch_return" if isinstance(first, ast.Return) else "branch_raise"
                    add(keys, op, node.lineno, first.end_lineno)
        elif isinstance(node, (ast.Return, ast.Raise)):
            op, value = ("return", node.value) if isinstance(node, ast.Return) else ("raise", node.exc)
            add(operand_keys(value), op, node.lineno, node.end_lineno)
    return locations, [k for k in catalog if k not in GENERIC]


def sources_for(db, snapshot, files):
    places = ",".join("?" for _ in files)
    rows = db.execute("SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
                      "JOIN file_versions f USING(file_version_id) "
                      f"WHERE m.snapshot_id=? AND m.path IN ({places})", (snapshot, *files))
    return {path: json.loads(payload).get("content") for path, payload in rows}


def lookup_index(packet, sources):
    parsed = {}
    lookup, keys_by_member = {}, {}
    unknown = Counter()
    for scope in packet["scopes"]:
        sid, path = scope["scope"], scope["path"]
        if path not in parsed:
            content = sources.get(path)
            try:
                tree = ast.parse(content) if content is not None else None
            except SyntaxError:
                tree = None
            if tree is None:
                unknown["unparsed_files"] += 1
            parsed[path] = {(n.lineno, n.end_lineno): n for n in ast.walk(tree) if isinstance(n, S162.FUNCTIONS)} if tree else {}
        scoped = defaultdict(dict)
        for raw in scope["members"]:
            mid = str(raw)
            fn = parsed[path].get(tuple(packet["members"][mid]["span"]))
            if fn is None:
                unknown["unknown_spans"] += 1
                continue
            ops, keys_by_member[mid] = body_operations(fn)
            for relation, lines in ops.items():
                scoped[relation][mid] = lines
        lookup[sid] = scoped
    return lookup, keys_by_member, dict(unknown)


def catalog_order(scopes, files, member_keys, issue_keys):
    pools = {path: {True: [], False: []} for path in files}
    for scope in scopes:
        sid = scope["scope"]
        seen = set()
        lists = [member_keys.get(str(i), []) for i in scope["members"]]
        high = [[key for key in keys if key in issue_keys] for keys in lists]
        low = [[key for key in keys if key not in issue_keys] for keys in lists]
        for priority, group in ((True, high), (False, low)):
            unique = []
            for key in S162.rotate(group):
                if key not in seen:
                    seen.add(key)
                    unique.append((sid, key))
            pools[scope["path"]][priority].append(unique)
    for flag in (True, False):
        yield from S162.rotate([S162.rotate(pools[path][flag]) for path in files])


def estimates(body):
    return {arm: S140.m.estimate(prefix + body) for arm, prefix in PREFIX.items()}


def pack(packet, keys_by_member, cap):
    files, scopes = packet["files"], packet["scopes"]
    header = "Issue\n" + packet["issue"] + "\n\n"
    suffix = "\n\nSource keys"
    base = header + S162.directory(scopes, files) + suffix
    base_cost = max(estimates(base).values())
    if base_cost > cap:
        scopes = []
        by_file = defaultdict(list)
        for scope in packet["scopes"]:
            by_file[scope["path"]].append(scope)
        for scope in S162.rotate([by_file[path] for path in files]):
            trial = header + S162.directory([*scopes, scope], files) + suffix
            if max(estimates(trial).values()) <= cap:
                scopes.append(scope)
        base = header + S162.directory(scopes, files) + suffix
        base_cost = max(estimates(base).values())
    if base_cost > cap:
        return None, [], {}, {}

    issue_keys = S162.identifiers(packet["issue"]) - GENERIC
    enc = S140.m.ENCODING
    packed = {}
    order = []
    remaining = cap - base_cost
    for sid, key in catalog_order(scopes, files, keys_by_member, issue_keys):
        cost = len(enc.encode_ordinary(" " + key))
        if sid not in packed:
            cost += len(enc.encode_ordinary(f"\nS{sid}"))
        if cost <= remaining:
            packed.setdefault(sid, []).append(key)
            order.append(sid)
            remaining -= cost
        if remaining == 0:
            break
    while True:
        body = base + "".join(f"\nS{sid} {' '.join(keys)}" for sid, keys in packed.items())
        counts = estimates(body)
        if max(counts.values()) <= cap:
            return body, scopes, packed, counts
        sid = order.pop()
        packed[sid].pop()
        if not packed[sid]:
            del packed[sid]


def bindings(packet, index):
    issue_keys = S162.identifiers(packet["issue"])
    shown_keys = {key for keys in packet["catalog"].values() for key in keys}
    visible = issue_keys | shown_keys
    names, relations = [], []
    counts = {"name": Counter(), **{op: Counter() for op in OPS}}
    for scope in packet["scopes"]:
        sid = scope["scope"]
        scoped = defaultdict(list)
        for raw in scope["members"]:
            mid = str(raw)
            entry = packet["members"][mid]
            if entry["leaf"] in visible:
                scoped[entry["leaf"]].append(mid)
        for name, mids in scoped.items():
            state = "unique" if len(mids) == 1 else "ambiguous"
            counts["name"][state] += 1
            if state == "unique":
                names.append([sid, name, mids[0], packet["members"][mids[0]]["span"][0]])
        for (key, op), matches in sorted(index[sid].items()):
            if key not in visible:
                continue
            state = "unique" if len(matches) == 1 else "ambiguous"
            counts[op][state] += 1
            if state == "unique":
                mid, lines = next(iter(matches.items()))
                relations.append([sid, key, op, mid, *lines])
    possible = len(packet["scopes"]) * len(visible)
    for counter in counts.values():
        counter["empty"] = possible - sum(counter.values())
    return names, relations, counts


def artifact(out, stage, iid):
    return out / stage / f"{iid}.json.gz"


def write_packet(path, packet):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(gzip.compress(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode(),
                                  compresslevel=5, mtime=0))
    temp.replace(path)
    return S155.digest(path)


def load_packet(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def prepare(out, limit):
    ids = S162.jload(OFFLINE / "sample.json")["ids"]
    prior, prior_freeze = S162.frozen_stage(OFFLINE, "inputs", ids)
    ipath, bpath = (out / stage / "rows.jsonl" for stage in ("inputs", "bindings"))
    for path in (ipath, bpath):
        path.parent.mkdir(parents=True, exist_ok=True)
    S153.freeze_file(out / "sample.json", {"experiment": EXPERIMENT, "ids": ids,
                     "162_input_rows_sha256": prior_freeze["rows_sha256"],
                     "runner_sha256": S153.text_hash(Path(__file__))})
    done_i, done_b = S153.clean_stage(ipath, ids), S153.clean_stage(bpath, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids[:limit], 1):
            input_file = artifact(out, "inputs", iid)
            bind_file = artifact(out, "bindings", iid)
            if iid in done_b:
                assert S155.digest(input_file) == done_i[iid]["packet_sha256"]
                assert S155.digest(bind_file) == done_b[iid]["packet_sha256"]
                continue
            r = prior[iid]
            assert S155.digest(S162.serial_file(OFFLINE, iid)) == r["packet_sha256"]
            original = S162.load_packet(OFFLINE, iid)
            assert len(original["scopes"]) == r["scopes_total"] and original["window_order_sha256"] == r["window_order_sha256"]
            lookup, keys_by_member, unknown = lookup_index(
                original, sources_for(db, r["snapshot_id"], original["files"]))
            body, visible_scopes, catalog, tokens = pack(original, keys_by_member, r["cap"])
            packet = {k: original[k] for k in ("iid", "issue", "files", "snapshot_id", "window_order_sha256", "members")}
            packet.update(body=body, scopes=visible_scopes, catalog=catalog, prefix=PREFIX)
            sha = write_packet(input_file, packet)
            item = {"iid": iid, "packet_sha256": sha, "body_sha256": S146.sha(body) if body is not None else None,
                    "snapshot_id": r["snapshot_id"], "window_order_sha256": r["window_order_sha256"],
                    "estimate": tokens, "cap": r["cap"], "scopes_visible": len(visible_scopes),
                    "scopes_total": len(original["scopes"]), "directory_entries": sum(map(len, catalog.values())),
                    "directory_distinct_keys": len({key for keys in catalog.values() for key in keys}), "unknown": unknown}
            if iid in done_i:
                assert item == done_i[iid], iid
            else:
                S140.append(ipath, item)
            names, relations, counts = bindings(packet, lookup)
            bind_sha = write_packet(bind_file, {"iid": iid, "input_sha256": sha, "names": names, "relations": relations})
            S140.append(bpath, {"iid": iid, "input_sha256": sha, "packet_sha256": bind_sha, "counts": counts})
            S153.progress("catalog", n, len(ids[:limit]), iid, started)

    if limit is not None:
        return
    ir, br = (S153.indexed(path) for path in (ipath, bpath))
    assert set(ir) == set(br) == set(ids) and len(ids) == 299
    summary = {
        "tasks": len(ids), "rows_sha256": S153.text_hash(ipath),
        "budget_median": statistics.median(r["cap"] for r in ir.values()),
        "input_median": {a: statistics.median(r["estimate"][a] for r in ir.values() if r["estimate"]) for a in PREFIX},
        "budget_over": sum(max(r["estimate"].values(), default=0) > r["cap"] for r in ir.values()),
        "unpackable": sum(not r["estimate"] for r in ir.values()),
        "scopes_omitted": sum(r["scopes_total"] - r["scopes_visible"] for r in ir.values()),
        "directory_entries": sum(r["directory_entries"] for r in ir.values()),
        "directory_unique_keys_median": statistics.median(r["directory_distinct_keys"] for r in ir.values()),
        "unknown": dict(sum((Counter(r["unknown"]) for r in ir.values()), Counter())),
    }
    S153.freeze_file(ipath.with_name("freeze.json"), summary)
    totals = {op: dict(sum((Counter(r["counts"][op]) for r in br.values()), Counter())) for op in ("name", *OPS)}
    S153.freeze_file(bpath.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(bpath),
                     "input_rows_sha256": summary["rows_sha256"], "expression_counts": totals})
    print(json.dumps(summary, indent=2), flush=True)


def score(out):
    ids = S162.jload(out / "sample.json")["ids"]
    inputs, input_freeze = S162.frozen_stage(out, "inputs", ids)
    bind_meta, bind_freeze = S162.frozen_stage(out, "bindings", ids)
    assert bind_freeze["input_rows_sha256"] == input_freeze["rows_sha256"]
    replay, replay_freeze = S162.frozen_stage(S162.REF159, "replay", ids)
    gold = S162.R159.frozen_gold(S162.REF159)
    history = S153.indexed(S162.REF125 / "rows.jsonl")
    gold_hash = S153.text_hash(S162.REF159 / "gold/rows.jsonl")
    assert replay_freeze["gold_sha256"] == gold_hash
    assert set(gold) == set(history) == set(ids)
    path = out / "score/rows.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(path, ids)
    for iid in ids:
        if iid in done:
            continue
        meta, bm, ref = inputs[iid], bind_meta[iid], replay[iid]
        assert (meta["snapshot_id"], meta["window_order_sha256"]) == (ref["snapshot_id"], ref["window_order_sha256"])
        pa, ba = (artifact(out, stage, iid) for stage in ("inputs", "bindings"))
        assert S155.digest(pa) == meta["packet_sha256"] == bm["input_sha256"]
        assert S155.digest(ba) == bm["packet_sha256"]
        packet, bound = load_packet(pa), load_packet(ba)
        assert bound["input_sha256"] == meta["packet_sha256"]
        members = {i: tuple(m["key"]) for i, m in packet["members"].items()}
        targets = set(map(tuple, gold[iid]["targets"])) & set(members.values())
        assert targets == set(map(tuple, ref["new_targets_window"]))
        baseline = history[iid]["arms"]["B"]
        old_hits = targets & set(map(tuple, baseline["final"][:S162.MAX_OUT]))
        outside = targets - set(map(tuple, baseline["cand"]))
        by_name = {members[mid] for _, _, mid, _ in bound["names"]}
        by_lookup = {members[mid] for _, _, _, mid, _, _ in bound["relations"]}
        views = {}
        for method, reachable in (("name", by_name), ("name_or_lookup", by_name | by_lookup)):
            views[method] = {"reachable_functions": len(reachable), "reachable_targets": sorted(targets & reachable),
                             "top10_ceiling": min(S162.MAX_OUT, len(targets & reachable)),
                             "preserved_125_hits": sorted(old_hits & reachable),
                             "reachable_outside_125": sorted(outside & reachable)}
        S140.append(path, {"iid": iid, "target_window": sorted(targets), "125_hits": sorted(old_hits),
                           "outside_125": sorted(outside), "views": views})

    items = S153.indexed(path)
    totals = {"tasks": len(items), "window_targets": sum(len(r["target_window"]) for r in items.values()),
              "125_hits": sum(len(r["125_hits"]) for r in items.values()),
              "outside_125": sum(len(r["outside_125"]) for r in items.values()), "views": {}}
    for method in ("name", "name_or_lookup"):
        views = [r["views"][method] for r in items.values()]
        totals["views"][method] = {k: sum(v[k] for v in views) for k in ("top10_ceiling", "reachable_functions")}
        totals["views"][method].update({k: sum(len(v[k]) for v in views) for k in
                                        ("reachable_targets", "preserved_125_hits", "reachable_outside_125")})
    totals.update(threshold=S162.PASS_HITS, passed=totals["views"]["name_or_lookup"]["top10_ceiling"] > S162.PASS_HITS,
                  model_requests=0, issue_executions=0)
    S153.freeze_file(path.with_name("freeze.json"), {**totals, "rows_sha256": S153.text_hash(path),
                     "binding_rows_sha256": bind_freeze["rows_sha256"], "gold_rows_sha256": gold_hash,
                     "125_rows_sha256": S153.text_hash(S162.REF125 / "rows.jsonl")})
    print(json.dumps(totals, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score", "all"))
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.stage != "prepare":
        parser.error("--limit is only valid for prepare")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    S162.memguard.watch()
    if args.stage in {"prepare", "all"}:
        prepare(args.outdir, args.limit)
    if args.stage in {"score", "all"}:
        score(args.outdir)


if __name__ == "__main__":
    main()
