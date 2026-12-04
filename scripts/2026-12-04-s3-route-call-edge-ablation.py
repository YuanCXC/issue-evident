"""Freeze and run I/N/G routing with legacy query splits and S0 call edges."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import random
import re
import sqlite3
import time
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load("s176", "2026-12-04-s3-optional-source-request.py")
S174 = load("s174", "2026-12-04-s3-on-demand-receiver.py")
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
R, S125, BIND = P.R.R165, P.P.S125, S162.S146
S112 = S174.S112
EXPERIMENT = "178-s3-route-call-edge-ablation"
ARMS = ("I", "N", "G")
EXPECTED = {"I": 52, "N": 22, "G": 18}
SEED = 17820261204
CALL = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\(")
KINDS = {"function", "method"}
INSTRUCTION = (
    "为这条 Python issue 选择一条函数检索路线，让后续重排更容易选中真正需要修改的函数。"
    "A 用完整 issue 作为一次 BM25 查询，保留同一文件窗中的前 20 个非测试函数。"
    "B 用给出的 actual_B_queries 分别做 BM25，各取前 40，按等权 RRF（k=60）融合出全仓前 40。"
    "未进入融合头的函数按 A 的单查询顺序接在后面，再从同一文件窗取前 20 个非测试函数。"
    "两条路线随后用同一重排方式交付 10 个函数。actual_B_queries 已按本题真正使用的顺序列出，"
    "标题可能在正文段中再次出现。判断标题线索是否值得单独参与融合，以及正文中的限定条件是否应放在一次查询里处理。"
    "如果给出了函数节点或有向调用边，可以用它们判断线索指向哪里。不要输出函数名单。"
    '返回 JSON 对象，route 仅为 "A" 或 "B"，reason 为一句具体依据。\n'
)


def history():
    outputs = S153.indexed(S162.REF125 / "rows.jsonl")
    original = S153.indexed(P.P.ORDINARY)
    labels = S162.R159.frozen_gold(S162.REF159)
    refs = {}
    for iid, row in outputs.items():
        files = original[iid]["files"]
        target = {tuple(x) for x in labels[iid]["targets"] if x[0] in files}
        picks = {a: row["arms"][a]["final"][:10] for a in ("A", "B")}
        hits = {a: target & P.keys(picks[a]) for a in picks}
        if len(hits["A"]) != len(hits["B"]):
            refs[iid] = {"target": target, "picks": picks, "hits": hits}
    assert Counter(len(r["hits"]["A"]) - len(r["hits"]["B"]) for r in refs.values()) == {1: 16, -1: 35, -2: 1}
    return refs, original


def bound_nodes(issue, packet, sources):
    per_file = {path: [] for path in sources}
    for mid, member in packet["members"].items():
        path, qname = member["key"]
        if path in per_file:
            lo, hi = member["span"]
            per_file[path].append({"id": int(mid), "qname": qname, "start": lo, "end": hi})
    binding = BIND.Binding({"blocks": [{"path": p, "members": v} for p, v in per_file.items()]}, sources)
    matches = defaultdict(list)

    def note(mid, match, kind):
        if mid is None or binding.nodes.get(mid) is None:
            return
        line = issue.count("\n", 0, match.start()) + 1
        quote = {"kind": kind, "issue_line": line, "text": match.group().strip()}
        if quote not in matches[mid]:
            matches[mid].append(quote)

    for expression, kind, capture in ((BIND.DOTTED, "qualified_name", 0), (BIND.INLINE, "inline_name", 1),
                                      (CALL, "call_expression", 1)):
        for match in expression.finditer(issue):
            note(binding.named(match[capture].strip()), match, kind)
    for frame in BIND.TRACE.finditer(issue):
        target = binding.frame(frame[1], int(frame[2]), frame[3].strip(), "")
        if target is not None:
            note(target[0], frame, "stack_frame")
    nodes = []
    for mid, hints in matches.items():
        path, member = binding.members[mid]
        nodes.append({"path": path, "function": member["qname"], "start": member["start"],
                      "end": member["end"], "issue_clues": sorted(hints, key=lambda r: r["issue_line"])})
    return nodes


def add_context(anchors, repo, files):
    by_span = {(s.path, s.start, s.end): sid for sid, s in repo.symbols.items() if s.kind in KINDS and s.path in files}
    seeds = {sid for a in anchors if (sid := by_span.get((a["path"], a["start"], a["end"]))) is not None}
    around = {n for sid in seeds for n in repo.calls[sid] | repo.called_by[sid]
              if repo.symbols[n].path in files and repo.symbols[n].kind in KINDS}
    neighbors = sorted(around - seeds, key=lambda sid: (repo.symbols[sid].path, repo.symbols[sid].start))
    nodes = list(anchors)
    for sid in neighbors:
        node = repo.symbols[sid]
        nodes.append({"path": node.path, "function": node.name, "start": node.start,
                      "end": node.end, "issue_clues": []})
    numbered = [{"id": f"F{i}", **node} for i, node in enumerate(nodes, 1)]
    ids = {sid: n["id"] for n in numbered if (sid := by_span.get((n["path"], n["start"], n["end"]))) is not None}
    edges = [[label, ids[dest]] for sid, label in ids.items() for dest in sorted(repo.calls[sid]) if dest in ids]
    return numbered, edges


def package(iid, packet, original, db, meter):
    issue = packet["issue"]
    subs = S125.MQ.split_queries(issue, level=S125.MQ.DEFAULT_LEVEL)
    assert len(subs) == original["n_sub_queries"] and packet["files"] == original["files"]
    sources = S163.sources_for(db, packet["snapshot_id"], packet["files"])
    anchors = bound_nodes(issue, packet, sources)
    nodes, edges = [], []
    if anchors:
        graph = S112.Repository(db, packet["snapshot_id"], *S112.identity(db, packet["snapshot_id"]))
        try:
            nodes, edges = add_context(anchors, graph, set(packet["files"]))
        finally:
            del graph
            gc.collect()
    core = {"issue": issue, "actual_B_queries": [{"type": k, "query": q} for k, q in subs]}
    i = INSTRUCTION + P.P.compact(core)
    with_nodes = {**core, "function_nodes": nodes}
    n = INSTRUCTION + P.P.compact(with_nodes) if nodes else i
    g = INSTRUCTION + P.P.compact({**with_nodes, "directed_calls": edges}) if edges else n
    prompts = dict(zip(ARMS, (i, n, g)))
    hashes = {a: S162.S146.sha(v) for a, v in prompts.items()}
    sources_by_arm = {"I": "I", "N": "N" if nodes else "I", "G": "G" if edges else "N"}
    assert all(hashes[a] == hashes[sources_by_arm[a]] for a in ARMS)
    return {"iid": iid, "snapshot_id": packet["snapshot_id"], "queries": core["actual_B_queries"],
            "nodes": nodes, "edges": edges, "anchors": len(anchors), "prompts": prompts,
            "prompt_sha256": hashes, "prompt_tokens": {a: meter.prompt(v) for a, v in prompts.items()},
            "reuse_from": sources_by_arm}


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    refs, original = history()
    ids = sorted(refs)
    all_ids = S162.jload(S163.OFFLINE / "sample.json")["ids"]
    previous, freeze = S162.frozen_stage(S163.OFFLINE, "inputs", all_ids)
    cfg = S162.jload(P.P.INTERFACE)["request_config"]
    meter = P.P.S171.Meter(tokenizer, cfg["system"])
    S153.freeze_file(out / "sample.json", {"ids": ids, "experiment": EXPERIMENT, "request_config": cfg,
                     "runner_sha256": S153.text_hash(Path(__file__)), "window_sha256": freeze["rows_sha256"],
                     "125_rows_sha256": S153.text_hash(S162.REF125 / "rows.jsonl"),
                     "gold_sha256": S153.text_hash(S162.REF159 / "gold/rows.jsonl"), "request_ceiling": EXPECTED, "seed": SEED})
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for index, iid in enumerate(ids, 1):
            dest = S163.artifact(out, "preflight", iid)
            if iid in done:
                assert S155.digest(dest) == done[iid]["packet_sha256"]
                continue
            assert S155.digest(S162.serial_file(S163.OFFLINE, iid)) == previous[iid]["packet_sha256"]
            packet = S162.load_packet(S163.OFFLINE, iid)
            p = package(iid, packet, original[iid], db, meter)
            sha = S163.write_packet(dest, p)
            query = p["queries"]
            duplicated_title = len(query) == 2 and query[0]["type"] == "title" and query[1]["type"] == "section" and query[0]["query"] in query[1]["query"]
            S140.append(path, {"iid": iid, "packet_sha256": sha, "anchors": p["anchors"], "nodes": len(p["nodes"]),
                              "edges": len(p["edges"]), "query_count": len(query), "duplicated_title": duplicated_title,
                              "prompt_sha256": p["prompt_sha256"], "prompt_tokens": p["prompt_tokens"], "reuse_from": p["reuse_from"]})
            S153.progress("route-inputs", index, len(ids), iid, started)
    rows = S153.indexed(path)
    actual = {a: sum(r["reuse_from"][a] == a for r in rows.values()) for a in ARMS}
    edge_directions = Counter("A" if len(refs[i]["hits"]["A"]) > len(refs[i]["hits"]["B"]) else "B"
                              for i, r in rows.items() if r["edges"])
    totals = {"tasks": len(rows), "rows_sha256": S153.text_hash(path), "request_counts": actual,
              "edge_cases_by_preferred_route": dict(edge_directions), "duplicate_title_two_query_cases": sum(r["duplicated_title"] for r in rows.values()),
              "tokens": {a: sum(r["prompt_tokens"][a] for r in rows.values() if r["reuse_from"][a] == a) for a in ARMS},
              "sample_sha256": S153.text_hash(out / "sample.json")}
    S153.freeze_file(path.with_name("freeze.json"), totals)
    print(json.dumps(totals, indent=2), flush=True)


def decode(text):
    try:
        obj = json.loads(text, object_pairs_hook=P.R.S168.S166.ObjectPairs)
    except (ValueError, TypeError):
        return "B", None, "invalid_json"
    if not isinstance(obj, P.R.S168.S166.ObjectPairs):
        return "B", None, "invalid_envelope"
    labels = [v for k, v in obj if k == "route"]
    reasons = [v for k, v in obj if k == "reason"]
    reason = reasons[0].strip() if len(reasons) == 1 and isinstance(reasons[0], str) and reasons[0].strip() else None
    if len(labels) != 1 or labels[0] not in ("A", "B"):
        return "B", reason, "invalid_route"
    return labels[0], reason, "parsed"


def run(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    inputs, pre = S162.frozen_stage(preflight, "preflight", ids)
    assert pre["sample_sha256"] == S153.text_hash(preflight / "sample.json")
    assert pre["request_counts"] == EXPECTED and pre["edge_cases_by_preferred_route"] == {"A": 6, "B": 12}
    assert pre["duplicate_title_two_query_cases"] == 31
    cfg = plan["request_config"]
    assert cfg["system"] == R.P.SYSTEM and cfg["model"] == R.S125.MODEL and cfg["max_tokens"] == R.P.MAX_OUTPUT
    out.mkdir(parents=True, exist_ok=True)
    R.P.CAP = max(pre["tokens"][a] + EXPECTED[a] * cfg["max_tokens"] for a in ARMS)
    S153.freeze_file(out / "sample.json", {"ids": ids, "request_config": cfg, "requests": EXPECTED,
                     "preflight_rows_sha256": pre["rows_sha256"], "seed": SEED, "max_workers": R.WORKERS})
    path = out / "responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    client = R.Client(out)
    start_file = out / "started.jsonl"
    starts = {(e["iid"], e["stage"]) for e in S153.jsonl(start_file)} if start_file.exists() else set()
    interrupted = starts - set(client.by_pair)
    started = time.monotonic()

    def one(index, iid):
        p = P.artifact(preflight, inputs, iid)
        required = [a for a in ARMS if p["reuse_from"][a] == a]
        random.Random(SEED + index).shuffle(required)
        replies = {}
        for a in required:
            if (iid, a) in interrupted:
                e = {"status": "outcome_unknown", "request_id": f"{iid}:{a}:1"}
            else:
                e = client.once(iid, a, p["prompts"][a], p["prompt_tokens"][a])
                if e["status"] == "ok":
                    assert e["prompt_tokens"] == p["prompt_tokens"][a]
            route, reason, parsed = decode(e.get("text", ""))
            replies[a] = {"request_id": e["request_id"], "status": e["status"], "finish_reason": e.get("finish_reason"),
                          "route": route, "reason": reason, "parse": parsed if e["status"] == "ok" else "request_error",
                          "prompt_tokens": e.get("prompt_tokens"), "completion_tokens": e.get("completion_tokens"),
                          "prompt_sha256": p["prompt_sha256"][a], "reply_arm": a}
        for a in ARMS:
            if a not in replies:
                base = replies[p["reuse_from"][a]]
                assert base["prompt_sha256"] == p["prompt_sha256"][a]
                replies[a] = {**base}
        return {"iid": iid, "request_order": required, "arms": replies}

    try:
        with ThreadPoolExecutor(max_workers=R.WORKERS) as pool:
            tasks = [pool.submit(one, j, iid) for j, iid in enumerate(ids) if iid not in done]
            for index, future in enumerate(as_completed(tasks), len(done) + 1):
                row = future.result()
                S140.append(path, row)
                S153.progress("route-ablation", index, len(ids), row["iid"], started)
    finally:
        client.close()
    assert set(S153.indexed(path)) == set(ids)
    assert set(client.by_pair) | interrupted == {(i, a) for i, x in inputs.items() for a in ARMS if x["reuse_from"][a] == a}
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(path),
                     "requests_sha256": S153.text_hash(out / "requests.jsonl"), "request_counts": EXPECTED,
                     "preflight_rows_sha256": pre["rows_sha256"], "interrupted": sorted(interrupted)})


def score(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    inputs, pre = S162.frozen_stage(preflight, "preflight", ids)
    raw, fr = S162.frozen_stage(out, "responses", ids)
    assert fr["preflight_rows_sha256"] == pre["rows_sha256"] and fr["requests_sha256"] == S153.text_hash(out / "requests.jsonl")
    assert plan["gold_sha256"] == S153.text_hash(S162.REF159 / "gold/rows.jsonl")
    assert plan["125_rows_sha256"] == S153.text_hash(S162.REF125 / "rows.jsonl")
    refs, _ = history()
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    list_rows = []
    for iid in ids:
        r, hist = raw[iid], refs[iid]
        outcomes = {a: hist["hits"][r["arms"][a]["route"]] for a in ARMS}
        compared = {}
        for name, base in (("B", hist["hits"]["B"]), ("I", outcomes["I"]), ("N", outcomes["N"])):
            compared[name] = {"gained": sorted(outcomes["G"] - base), "lost": sorted(base - outcomes["G"])}
        value = {**r, "nodes": inputs[iid]["nodes"], "edges": inputs[iid]["edges"],
                 "targets": sorted(hist["target"]), "125_lists": hist["picks"],
                 "125_hits": {a: sorted(h) for a, h in hist["hits"].items()}, "hits": {a: sorted(h) for a, h in outcomes.items()},
                 "G_against": compared}
        value = json.loads(json.dumps(value))
        if iid in done:
            assert value == done[iid]
        else:
            S140.append(path, value)
        list_rows.append(value)

    def totals(rows):
        differences = {}
        for a in ("B", "I", "N"):
            adds = [len(r["G_against"][a]["gained"]) for r in rows]
            loses = [len(r["G_against"][a]["lost"]) for r in rows]
            differences[a] = {"gained": sum(adds), "lost": sum(loses), "net": sum(adds) - sum(loses),
                              "up": sum(x > y for x, y in zip(adds, loses)), "down": sum(x < y for x, y in zip(adds, loses))}
        return {"tasks": len(rows), "targets": sum(len(r["targets"]) for r in rows),
                "fixed_125": {a: sum(len(r["125_hits"][a]) for r in rows) for a in ("A", "B")},
                "hits": {a: sum(len(r["hits"][a]) for r in rows) for a in ARMS}, "G_against": differences,
                "routes": {a: dict(Counter(r["arms"][a]["route"] for r in rows)) for a in ARMS}}

    report = {"all": totals(list_rows), "with_edges": totals([r for r in list_rows if r["edges"]]), "requests": EXPECTED,
              "rows_sha256": S153.text_hash(path), "issue_executions": 0, "direct_calls": {}}
    for a in ARMS:
        own = [r["arms"][a] for r in list_rows if r["arms"][a]["reply_arm"] == a]
        report["direct_calls"][a] = {"statuses": dict(Counter(r["status"] for r in own)),
                                     "parses": dict(Counter(r["parse"] for r in own)),
                                     "reasons_present": sum(r["reason"] is not None for r in own),
                                     "tokens": sum((r["prompt_tokens"] or 0) + (r["completion_tokens"] or 0) for r in own),
                                     "reused": len(ids) - len(own)}
    S153.freeze_file(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("prepare", "run", "score"))
    p.add_argument("--preflight", required=True, type=Path)
    p.add_argument("--outdir", type=Path)
    p.add_argument("--tokenizer", type=Path)
    args = p.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    S162.memguard.watch()
    if args.stage == "prepare":
        prepare(args.preflight, args.tokenizer)
    elif args.stage == "run":
        run(args.preflight, args.outdir)
        score(args.preflight, args.outdir)
    else:
        score(args.preflight, args.outdir)


if __name__ == "__main__":
    main()
