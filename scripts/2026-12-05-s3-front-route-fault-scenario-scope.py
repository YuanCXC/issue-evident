"""Run the remaining three front-routing comparisons in the original S3 plan."""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sqlite3
import textwrap
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


T = load("s182_two_routes", "2026-12-05-s3-front-route-two-branches.py")
NAMES = (
    "184-s3-fault-chain-front-route",
    "185-s3-input-contrast-front-route",
    "186-s3-local-scope-front-route",
)
COHORT = T.RUNS / "182-s3-window-front-route/20261205T085628-arms/sample.json"
S158 = T.RUNS / "158-s3-issue-input-contrast/20261202T004910-arms"
TOKEN_CAP = 22000
MAX_CARDS = 20
SCENARIO_OUTPUT = 1024
ROUTE_TEXT = {
    184: "ALT 按报错栈和已静态绑定的值来源读源码。只有故障链所读函数更能解释 issue 时选 ALT。",
    186: "ALT 把检索集中在给定文件或类，候选不足二十时补原多查询候选。只有 issue 所述改动集中于该范围时选 ALT。",
}
SCENARIO_ROUTE = (
    "你在为 Python issue 选择函数定位流程。CORE 是原多查询短表，ALT 是双场景源码对照。"
    "只有原文明确报告同一个公开操作在两组不同输入或状态下的实际结果，且源码清单允许核对时，选择 ALT。"
    "期望、建议和仅版本差异不能作为第二场景。输出 JSON，route 为 CORE 或 ALT。"
    "若有明确对照，同时给 pair，包含 entry、entry_quote、entry_id、bad、other。"
    "bad 和 other 各有 condition、outcome、condition_quote、outcome_quote 字段。"
    "引句必须是原文中的连续短句。有调用表达式时把它写入 condition_quote。"
    "entry_id 取同一公开操作的源码编号。若只有一组实际结果，pair 返回 null。"
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, obj):
    T.freeze(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


def key(point):
    return point["path"], point["function"]


def identifier(pattern, issue):
    return bool(re.search(r"(?<![\w.])" + re.escape(pattern) + r"(?!\w)", issue))


class Window:
    def __init__(self, packet, sources, core, graph):
        self.packet = packet
        self.sources = sources
        self.lines = {path: text.splitlines() for path, text in sources.items()}
        self.core = {(c["path"], c["qname"]): c for c in core}
        self.files = packet["files"]
        self.issue = packet["issue"]
        self.members = {}
        by_path = defaultdict(list)
        for ident, member in sorted(packet["members"].items(), key=lambda item: int(item[0])):
            function = tuple(member["key"])
            start, end = member["span"]
            if function[0] not in self.lines or not 1 <= start <= end <= len(self.lines[function[0]]):
                continue
            by_path[function[0]].append({"id": int(ident), "qname": function[1], "start": start, "end": end})
            if function not in self.members or tuple(member["span"]) < self.members[function]["span"]:
                self.members[function] = {"span": tuple(member["span"]), "id": int(ident)}
        self.task = {"blocks": [{"path": path, "members": group} for path, group in by_path.items()]}
        self.graph = graph

    def merge(self, preferred):
        return list(dict.fromkeys([*preferred, *self.core]))[:MAX_CARDS]

    def point(self, point):
        if not point or "function" not in point:
            return False
        function = key(point)
        line = point["line"]
        return function in self.members and self.members[function]["span"][0] <= line <= self.members[function]["span"][1]

    def card(self, function, common, anchor=None):
        if anchor is None and function in self.core:
            return self.core[function]
        path, name = function
        start, end = self.members[function]["span"]
        lo = start if anchor is None else max(start, min(anchor - 3, end - common.S125.SNIPPET_LINES + 1))
        hi = min(end, lo + common.S125.SNIPPET_LINES - 1)
        return {"path": path, "qname": name, "start": lo, "end": end, "use_end": hi,
                "src": "\n".join(self.lines[path][lo-1:hi])}


def static_graph(frozen, members):
    return [r for r in frozen["reachable"]
            if all(k in members for k in T.keys(r["call_path"]))]


def chain(window, previous, v154):
    traces = []
    observations = v154.S153.observations(window.packet["iid"], window.issue)["observations"]
    for observation in observations:
        group = previous["evidence"].get(str(observation["id"]), [])
        bound = [p for p in group if window.point(p) and
                 window.lines[p["path"]][p["line"]-1].strip() == p["source"]]
        frames = {p["issue_line"]: p for p in bound if p["basis"] == "exact_stack_source"}
        reported = observation["frames"]
        for parent, child in reversed(list(zip(reported, reported[1:]))):
            upstream = frames.get(parent["issue_line"])
            inner = frames.get(child["issue_line"])
            if upstream is None or inner is None or key(upstream) == key(inner):
                continue
            leaf = key(inner)[1].rsplit(".", 1)[-1]
            if re.search(r"(?<!\w)" + re.escape(leaf) + r"\s*\(", upstream["source"]):
                traces.append({"use": inner, "upstream": upstream, "basis": "observed_stack_call"})

    if observations:
        tracer = v154.Trace(window.task, SimpleNamespace(content=window.sources), window.files)
        result = tracer.evaluate(window.packet["iid"], window.issue)
        use = result["observation"]
        if use is not None and window.point(use):
            traces.extend({"use": use, "upstream": p, "basis": p["binding"]} for p in result["origins"]
                          if window.point(p) and key(p) != key(use) and
                          p["binding"] in {"bound_return", "exact_caller_argument"})

    anchors = {}
    for trace in traces:
        point = trace["upstream"]
        anchors.setdefault(key(point), point["line"])
    for trace in traces:
        point = trace["use"]
        anchors.setdefault(key(point), point["line"])
    return anchors, traces


def scope_order(window, common):
    file_hits = Counter(p for p, _ in window.core)
    files = window.files
    basenames = Counter(p.rsplit("/", 1)[-1] for p in files)
    classes = defaultdict(list)
    for p, name in window.members:
        first, dot, _ = name.partition(".")
        if dot and first[0].isupper():
            classes[p, first].append((p, name))
    class_owners = Counter(cl for _, cl in classes)
    features = []
    for p in files:
        filename = p.rsplit("/", 1)[-1]
        explicit = identifier(p, window.issue) or (basenames[filename] == 1 and identifier(filename, window.issue))
        if explicit or file_hits[p]:
            features.append((2 if explicit else 0, file_hits[p], p, None))
    for (p, cl), functions in classes.items():
        if class_owners[cl] == 1 and identifier(cl, window.issue):
            features.append((3, sum(f in window.core for f in functions), p, cl))
    assert features
    support, votes, p, cl = min(features, key=lambda f: (-f[0], -f[1], files.index(f[2]), f[3] or ""))
    members = classes[p, cl] if cl else [f for f in window.members if f[0] == p]
    p0 = common.S125.P0
    meta, docs = [], []
    for path, name in members:
        start, end = window.members[path, name]["span"]
        body = "\n".join(window.lines[path][start-1:end])
        terms = Counter(p0.tokenize_text(name) * 2 + p0.tokenize_text(body))
        if terms:
            meta.append({"path": path, "qname": name})
            docs.append(terms)
    bm = p0.BM25(docs, [sum(d.values()) for d in docs])
    mq = common.S125.MQ
    subs = mq.split_queries(window.issue, level=mq.DEFAULT_LEVEL)
    ranked = mq.fuse(subs, meta, bm, p0.tokenize_text)
    return ranked, {"file": p, "class": cl, "explicit": support > 0, "functions": len(meta), "prior_cards": votes}


def terminal(window, preferred, common, meter, anchors=None, pair=None):
    anchors = anchors or {}
    candidates = window.merge(preferred)
    cards = [window.card(f, common, anchors.get(f)) for f in candidates]
    cap = common.S125.SOURCE_TOKEN_CAP
    used = sum(common.S125.m.estimate(c["src"]) - 128 for c in cards)
    for i in sorted(range(len(cards)), key=lambda i: -(common.S125.m.estimate(cards[i]["src"])-128)):
        if used <= cap:
            break
        card = cards[i]
        text = card["src"].splitlines()
        if len(text) <= 1:
            continue
        old = common.S125.m.estimate(card["src"]) - 128
        anchor = anchors.get(candidates[i], card["start"])
        at = min(len(text)-1, anchor - card["start"])
        card = {**card, "src": text[at], "start": card["start"] + at, "use_end": card["start"] + at}
        cards[i] = card
        used += common.S125.m.estimate(card["src"]) - 128 - old
    assert len(cards) == MAX_CARDS == len(set(candidates)) and used <= cap
    shown = common.S125.present(cards, window.packet["iid"])
    prompt = common.S125.build_prompt(window.issue, shown)
    if anchors:
        prompt = prompt.replace("and the first lines of its source", "and a short source excerpt", 1)
    if pair:
        prompt += "\nCompare these two observed cases and the corresponding implementation.\n" + T.compact(pair)
    count = meter(prompt)
    assert count <= TOKEN_CAP, (window.packet["iid"], count)
    return {"order": candidates, "shown": shown, "terminal": prompt,
            "terminal_tokens": count, "terminal_sha256": T.digest(prompt.encode())}


def route_fixed(window, number, alt, evidence, old, meter):
    inputs = T.route_input(
        window.packet["iid"], window.issue, window.files, list(window.core), alt["order"], window.graph,
        ("多查询全窗候选二十卡", ROUTE_TEXT[number] + T.compact(evidence)),
        (old, alt["terminal_tokens"]), meter,
    )
    assert max(inputs["tokens"].values()) <= TOKEN_CAP
    return {**inputs, **alt, "evidence": evidence}


def scenario_prompt(window, meter, known):
    mentioned = []
    leaves = Counter(q.rsplit(".", 1)[-1] for _, q in window.members)
    for function in window.members:
        name = function[1]
        leaf = name.rsplit(".", 1)[-1]
        if (("." in name and identifier(name, window.issue)) or
                (leaves[leaf] == 1 and re.search(r"(?<!\w)" + re.escape(leaf) + r"\s*\(", window.issue))):
            mentioned.append(function)
    hinted = [key(known["entry"])] if known and known["entry"] and window.point(known["entry"]) else []
    entry_functions = list(dict.fromkeys([*mentioned, *hinted, *window.core]))[:36]
    graph = [r for r in window.graph if T.keys(r["call_path"])[0] in entry_functions]
    nodes = list(dict.fromkeys([*entry_functions, *(f for r in graph[:40] for f in T.keys(r["call_path"]))]))
    numbering = {f: n for n, f in enumerate(nodes, 1)}
    calls = sorted({(numbering[a], numbering[b]) for r in graph[:40]
                    for a, b in zip(T.keys(r["call_path"]), T.keys(r["call_path"])[1:])})
    payload = {"issue": window.issue, "functions": [[numbering[f], *f] for f in nodes], "calls": calls}
    prompt = SCENARIO_ROUTE + "\n" + T.compact(payload)
    tokens = meter(prompt)
    assert tokens <= TOKEN_CAP
    return {"iid": window.packet["iid"], "issue": window.issue, "nodes": nodes, "edges": len(calls),
            "prompt": prompt, "tokens": tokens, "sha256": T.digest(prompt.encode())}


def prepare(out, selected, common):
    ids = read(COHORT)["ids"]
    meter = T.tokenizer_for(common.P.SYSTEM)
    inputs = T.indexed(T.INPUTS / "rows.jsonl")
    call_paths = T.indexed(T.GRAPH / "rows.jsonl")
    c_rows = T.indexed(T.REF / "20261126-candidates/candidates.jsonl")
    old = T.usage(T.REF / "20261126-arms", "B")
    verified = T.indexed(S158 / "B/rows.jsonl")
    previous = T.indexed(T.RUNS / "153-s3-joint-observation-localization/20261201T164500-offline/selection/rows.jsonl")
    v154 = load("s184_value_trace", "2026-12-01-s3-value-use-requirements.py")
    protocol = {
        "ids": ids, "model": common.S125.MODEL, "terminal_width": MAX_CARDS,
        "terminal_input_cap": TOKEN_CAP, "issue_executions": 0,
        "runner_sha256": T.digest(Path(__file__).read_bytes()),
    }
    folders = {i: p for i, p in enumerate(out, 184) if i in selected}
    for folder in folders.values():
        dump(folder / "protocol.json", protocol)
    paths = {i: p / "inputs.jsonl" for i, p in folders.items()}
    done = {i: T.indexed(p) if p.exists() else {} for i, p in paths.items()}
    with closing(sqlite3.connect(common.S125.P0.DB, uri=True)) as db:
        for index, iid in enumerate(ids, 1):
            if all(iid in existing for existing in done.values()):
                continue
            packet = T.frozen_packet(T.INPUTS, iid, inputs)
            frozen = T.frozen_packet(T.GRAPH, iid, call_paths)
            assert packet["files"] == frozen["window"] == c_rows[iid]["files"]
            assert packet["snapshot_id"] == frozen["snapshot_id"] == previous[iid]["snapshot_id"]
            sources = common.S163.sources_for(db, packet["snapshot_id"], packet["files"])
            core = c_rows[iid]["cand"]["B"]
            reconstructed = common.S125.build_prompt(packet["issue"], common.S125.present(core, iid))
            assert T.digest(reconstructed.encode()) == old[iid]["prompt_sha256"]
            window = Window(packet, sources, core, frozen)
            window.graph = static_graph(frozen, window.members)
            if 184 in done and iid not in done[184]:
                anchors, traces = chain(window, previous[iid], v154)
                row = {"iid": iid, "evidence": traces}
                if traces:
                    alt = terminal(window, list(anchors), common, meter, anchors)
                    brief = [{k: [*key(p), p["line"]] if isinstance(p, dict) else p for k, p in edge.items()}
                             for edge in traces]
                    row = route_fixed(window, 184, alt, brief, old[iid]["prompt_tokens"], meter)
                    row["trace_sources"] = traces
                common.S140.append(paths[184], row)
            if 185 in done and iid not in done[185]:
                common.S140.append(paths[185], scenario_prompt(window, meter, verified.get(iid)))
            if 186 in done and iid not in done[186]:
                order, scope = scope_order(window, common)
                alt = terminal(window, order, common, meter)
                common.S140.append(paths[186], route_fixed(window, 186, alt, scope, old[iid]["prompt_tokens"], meter))
            if index == 1 or index % 30 == 0 or index == len(ids):
                cache = len(common.S125.P0.Pool._cache)
                print(f"prepare {index}/{len(ids)} rss={common.S162.memguard.rss_mb():.0f} MiB cache={cache}", flush=True)

    for number, path in paths.items():
        folder = folders[number]
        data = T.indexed(path)
        assert set(data) == set(ids)
        fixed = [r for r in data.values() if "terminal" in r]
        budget = T.budget_routes(fixed) if number != 185 else {
            "requests": len(data), "prompt_tokens": sum(r["tokens"] for r in data.values()), "output_cap": SCENARIO_OUTPUT,
        }
        plan = {"id": NAMES[number-184], "ids": ids, "input_sha256": T.digest(path.read_bytes()),
                "routing": budget, "prepared_terminals": len(fixed),
                "prepared_terminal_prompt_tokens": sum(r["terminal_tokens"] for r in fixed)}
        dump(folder / "sample.json", plan)
        print(folder.parent.name, T.compact({k: v for k, v in plan.items() if k != "ids"}), flush=True)


def run_front(folder, data, common, gate, scenario=False):
    tasks = list(data.values()) if scenario else [r for r in data.values() if "terminal" in r]
    if not tasks:
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    common.P.MAX_OUTPUT = SCENARIO_OUTPUT if scenario else 128
    common.P.CAP = sum((r["tokens"] if scenario else max(r["tokens"].values())) + common.P.MAX_OUTPUT
                       for r in tasks) * 4
    client = common.Client(folder)
    client.gate = gate
    if not scenario:
        has_edges = sorted((r["iid"] for r in tasks if r["graph_edges"]), key=lambda i: T.digest(i.encode()))
        first_g = set(has_edges[:len(has_edges)//2])

    def execute(r):
        iid = r["iid"]
        if scenario:
            event = T.request(client, iid, "G", r["prompt"], r["tokens"])
            assert event["prompt_sha256"] == r["sha256"]
            route, status = T.choice(event)
            return {"iid": iid, "route": route, "parse": status, "status": event["status"],
                    "text": event.get("text"), "request_id": event["request_id"]}
        arms = T.visible_arms(r)
        order = arms[::-1] if iid in first_g else arms
        votes = {}
        for tone in order:
            response = T.request(client, iid, tone, r["prompts"][tone], r["tokens"][tone])
            assert response["prompt_sha256"] == r["sha256"][tone]
            route, status = T.choice(response)
            votes[tone] = {"route": route, "parse": status, "status": response["status"],
                           "request_id": response["request_id"]}
        votes.setdefault("G", votes["N"])
        return {"iid": iid, "order": order, "arms": votes}

    try:
        print(f"{folder.parent.parent.name} route {len(tasks)} eligible issues", flush=True)
        return T.run_tasks(common, folder, tasks, execute)
    finally:
        client.close()


def observed_call(quote, leaf, s153):
    text = textwrap.dedent(quote.strip().strip("`"))
    text = "\n".join(line.removeprefix(">>> ").removeprefix("... ") for line in text.splitlines())
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and
             (s153.dotted(n.func) or "").rsplit(".", 1)[-1] == leaf]
    return calls[0] if len(calls) == 1 else None


def literal_split(statements, bad, other, v154):
    for statement in statements:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            name = statement.targets[0].id
            bad[name] = v154.literal(statement.value, bad)
            other[name] = v154.literal(statement.value, other)
        elif isinstance(statement, ast.If):
            left = v154.literal(statement.test, bad)
            right = v154.literal(statement.test, other)
            if left is v154.UNKNOWN or right is v154.UNKNOWN:
                return None
            if bool(left) != bool(right):
                return statement.lineno
            return literal_split([*(statement.body if left else statement.orelse),
                                  *statements[statements.index(statement)+1:]], bad, other, v154)
        elif not (isinstance(statement, ast.Pass) or isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)):
            return None
    return None


def bind_pair(data, event, window, v154, prior, pair_record):
    try:
        reply = json.loads(event["text"] or "{}")
        if reply.get("pair") is None:
            return None, "no_scenario_selection"
        entry_id = reply.get("pair", {}).get("entry_id")
    except (ValueError, TypeError, AttributeError):
        return None, "no_scenario_selection"
    pair, _ = v154.extractor.validate(event, window.issue)
    if pair is None:
        return None, "reply_not_a_quoted_pair"
    if type(entry_id) is not int or not 1 <= entry_id <= len(data["nodes"]):
        return None, "entry_id_invalid"
    entry = tuple(data["nodes"][entry_id-1])
    if entry not in window.members:
        return None, "entry_not_in_window"
    leaf = entry[1].rsplit(".", 1)[-1]
    if leaf not in (pair["entry"] + " " + pair["entry_quote"]):
        return None, "issue_quote_does_not_name_entry"
    names = pair_record["pair"] if pair_record and pair_record["pair"] else None
    if (prior and prior["observed_pair"] and prior["proposal"] and
            window.point(prior["entry"]) and key(prior["entry"]) == entry and names and
            pair["entry_quote"].strip() in names["entry_quote"].strip() and
            all(pair[side]["condition_quote"].strip() in names[side]["condition_quote"].strip() and
                pair[side]["outcome_quote"].strip() in names[side]["outcome_quote"].strip() for side in ("bad", "other")) and
            window.point(prior["proposal"])):
        return (entry, key(prior["proposal"]), prior["proposal"]["line"], pair, "158_source_trace"), None

    if sum(name.rsplit(".", 1)[-1] == leaf for _, name in window.members) > 1:
        if not identifier(entry[1], pair["entry_quote"]):
            return None, "entry_definition_ambiguous"
    parsed = [observed_call(pair[s]["condition_quote"], leaf, v154.S153) for s in ("bad", "other")]
    if any(n is None for n in parsed):
        return None, "calls_not_both_in_quotes"
    if v154.S153.dotted(parsed[0].func) != v154.S153.dotted(parsed[1].func):
        return None, "same_callable_not_bound"
    source = v154.S153.Source(window.task, window.sources, window.files)
    fn = source.nodes[window.members[entry]["id"]]
    if fn is None:
        return None, "entry_definition_missing"
    if fn.args.args and fn.args.args[0].arg in {"self", "cls"}:
        return None, "receiver_binding_unknown"
    values = [v154.actuals(fn, n) for n in parsed]
    if any(v is None for v in values):
        return None, "argument_binding_unknown"
    literal_values = [{k: v154.literal(v, {}) for k, v in mapping.items()} for mapping in values]
    branch = literal_split(fn.body, *literal_values, v154)
    if branch is None:
        return None, "first_divergent_source_branch_unknown"
    return (entry, entry, branch, pair, "first_literal_branch"), None


def scenario_terminals(folder, data, front, common, meter):
    v154 = load("s185_values", "2026-12-01-s3-value-use-requirements.py")
    v154.extractor = load("s185_quotes", "2026-12-02-s3-issue-input-extraction.py")
    previous = T.indexed(S158 / "B/rows.jsonl")
    pairs = T.indexed(S158 / "extraction/rows.jsonl")
    old = T.indexed(T.REF / "20261126-candidates/candidates.jsonl")
    inputs = T.indexed(T.INPUTS / "rows.jsonl")
    path = folder / "scenario-bindings.jsonl"
    done = T.indexed(path) if path.exists() else {}
    with closing(sqlite3.connect(common.S125.P0.DB, uri=True)) as db:
        for iid, event in front.items():
            if iid in done:
                continue
            packet = T.frozen_packet(T.INPUTS, iid, inputs)
            sources = common.S163.sources_for(db, packet["snapshot_id"], packet["files"])
            window = Window(packet, sources, old[iid]["cand"]["B"], [])
            result, reason = bind_pair(data[iid], event, window, v154, previous.get(iid), pairs.get(iid))
            row = {"iid": iid, "unknown": reason}
            if result:
                entry, target, line, pair, basis = result
                row.update(terminal(window, [target, entry], common, meter, {target: line}, pair))
                row["binding"] = {"entry": entry, "function": target, "line": line, "pair": pair, "basis": basis}
            common.S140.append(path, row)
    return T.indexed(path)


def replay_158_scenarios(folder, original, common, meter):
    planned = read(original / "sample.json")
    check_path = original / "inputs.jsonl"
    assert T.digest(check_path.read_bytes()) == planned["input_sha256"]
    data = T.indexed(check_path)
    front = T.indexed(original / "route/results.jsonl")
    requests = {r["request_id"]: r for r in T.rows(original / "route/requests.jsonl")}
    previous_cases = T.indexed(original / "scenario-bindings.jsonl")
    assert set(front) == set(data) == set(previous_cases) == set(planned["ids"])
    for iid, r in front.items():
        response = requests[r["request_id"]]
        assert response["prompt_sha256"] == data[iid]["sha256"] and response.get("text") == r["text"]

    path_158 = S158 / "B/rows.jsonl"
    extraction_path = S158 / "extraction/rows.jsonl"
    source_path = S158 / "source/rows.jsonl"
    frozen = read(S158 / "B/freeze.json")
    for field, path in (("rows_sha256", path_158), ("extraction_sha256", extraction_path), ("source_sha256", source_path)):
        assert T.digest(path.read_text(encoding="utf-8").encode()) == frozen[field]
    sample = read(S158 / "sample.json")
    prior = T.indexed(path_158)
    pairs = T.indexed(extraction_path)
    sources_158 = T.indexed(source_path)
    inputs = T.indexed(T.INPUTS / "rows.jsonl")
    old = T.indexed(T.REF / "20261126-candidates/candidates.jsonl")
    corrections = read(T.ROOT / "experiments" / NAMES[1] / "scenario-quote-recheck.json")
    quotes = load("s185_reused_quotes", "2026-12-02-s3-issue-input-extraction.py")
    cases = previous_cases.copy()
    accepted = []
    with closing(sqlite3.connect(common.S125.P0.DB, uri=True)) as db:
        for iid, old_trace in prior.items():
            proposal = old_trace["proposal"]
            if iid not in data or not old_trace["observed_pair"] or proposal is None:
                continue
            frame = T.frozen_packet(T.INPUTS, iid, inputs)
            source = sources_158[iid]
            assert frame["snapshot_id"] == source["snapshot_id"] and frame["files"] == source["files"]
            assert T.digest(frame["issue"].encode()) == sample["issue_sha256"][iid]
            pair = pairs[iid]["pair"]
            if iid in corrections:
                correction = corrections[iid]
                pair = {**pair, **{s: {**pair[s], **correction[s]} for s in ("bad", "other") if s in correction}}
            quote_fields = [pair["entry_quote"], *(pair[s][f] for s in ("bad", "other")
                                                  for f in ("condition_quote", "outcome_quote"))]
            assert all(quotes.original_quote(frame["issue"], value) for value in quote_fields)
            for field in ("condition_quote", "outcome_quote"):
                assert " ".join(pair["bad"][field].split()) != " ".join(pair["other"][field].split())
            snapshot = common.S163.sources_for(db, frame["snapshot_id"], frame["files"])
            window = Window(frame, snapshot, old[iid]["cand"]["B"], [])
            archived = S158 / "source" / (iid + ".zip")
            assert T.digest(archived.read_bytes()) == source["source_sha256"]
            with ZipFile(archived) as evidence:
                for point in (old_trace["entry"], proposal, *old_trace["evidence"]):
                    path = point["path"]
                    prior_code = evidence.read(f"code/{path}").decode().splitlines()
                    assert prior_code == window.lines[path]
                    assert 1 <= point["line"] <= point["end_line"] <= len(prior_code)
            assert window.point(proposal)
            owner = key(proposal)
            entry = old_trace["entry"]
            preferred = [owner, key(entry)] if window.point(entry) else [owner]
            new = terminal(window, preferred, common, meter, {owner: proposal["line"]}, pair)
            cases[iid] = {"iid": iid, "unknown": None, **new,
                          "binding": {"entry": entry, "function": owner, "line": proposal["line"],
                                      "pair": pair, "basis": "158_frozen_source_trace"}}
            accepted.append(iid)

    T.freeze(folder / "scenario-bindings.jsonl", T.jsonl_bytes(cases.values()))
    dump(folder / "reuse.json", {
        "router_artifact": str(original.relative_to(T.ROOT)),
        "requests": len(requests), "route_results_sha256": T.digest((original / "route/results.jsonl").read_bytes()),
        "input_sha256": planned["input_sha256"], "source_evidence_sha256": frozen["rows_sha256"],
        "accepted": accepted,
    })
    print(f"scenario replay reused {len(front)} route decisions and bound {len(accepted)} source contrasts", flush=True)
    return planned, front, cases


def settle_terminal(folder, lists, common, gate):
    targets = [r for r in lists.values() if "terminal" in r]
    if not targets:
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    return T.run_terminals(folder.parent, targets, common, gate, arm="ALT")


def score(folder, ids, front, lists, actual_alt, core_usage, arms):
    gold, core = T.scoring_inputs(ids)
    detail = []
    for iid in ids:
        alt = actual_alt.get(iid)
        alternate = T.keys(alt["final"]) if alt else core[iid]
        fixed_hits = set(core[iid]) & gold[iid]
        alt_hits = set(alternate) & gold[iid]
        record = {"iid": iid, "gold": sorted(gold[iid]), "fixed": sorted(fixed_hits),
                  "alternate": sorted(alt_hits), "alt_delivered": alt is not None,
                  "alt_list": alternate if alt else None, "arms": {}}
        for arm in arms:
            request = front.get(iid)
            vote = (request if len(arms) == 1 else request["arms"][arm]) if request else None
            picked = bool(vote and vote["route"] == "ALT" and alt is not None)
            hits = alt_hits if picked else fixed_hits
            record["arms"][arm] = {"requested_route": vote["route"] if vote else None, "route": "ALT" if picked else "CORE",
                                    "hits": sorted(hits), "gained": sorted(hits-fixed_hits), "lost": sorted(fixed_hits-hits)}
        detail.append(record)
    T.freeze(folder / "rows.jsonl", T.jsonl_bytes(detail))
    rollup = {}
    for arm in arms:
        choices = [r["arms"][arm] for r in detail]
        support = Counter(len(k["gained"])-len(k["lost"]) for k in choices)
        rollup[arm] = {
            "hits": sum(len(k["hits"]) for k in choices), "gained": sum(len(k["gained"]) for k in choices),
            "lost": sum(len(k["lost"]) for k in choices), "net": sum(v*n for v, n in support.items()),
            "up": sum(n for v, n in support.items() if v > 0), "down": sum(n for v, n in support.items() if v < 0),
            "selected_alt": sum(k["route"] == "ALT" for k in choices),
            "alt_unavailable_after_vote": sum(k["requested_route"] == "ALT" and k["route"] == "CORE" for k in choices),
            "selected_terminal_tokens": sum(actual_alt[r["iid"]]["usage"] if r["arms"][arm]["route"] == "ALT"
                                            else core_usage[r["iid"]] for r in detail),
        }
    ledger = {}
    for stage in ("route", "terminal"):
        path = folder / stage / "requests.jsonl"
        events = T.rows(path) if path.exists() else []
        ledger[stage] = {"requests": len(events), "status": Counter(e["status"] for e in events),
                         "tokens": sum((e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0) for e in events)}
    checks = [v for request in front.values() for v in
              (list(request["arms"].values()) if len(arms) == 2 else [request])]
    result = {
        "cases": len(ids), "gold": sum(map(len, gold.values())), "core_hits": sum(len(r["fixed"]) for r in detail),
        "fixed_alternate_hits_with_core_fallback": sum(len(r["alternate"]) for r in detail),
        "alternate_cases": len(actual_alt), "queried_cases": len(front), "route_parse_fallback": sum(v["parse"] != "parsed" for v in checks),
        "candidate_gained": sum(len((set(T.keys(lists[i]["order"]))-set(T.keys(lists[i]["core_order"]))) & gold[i])
                                for i in actual_alt if "core_order" in lists[i]),
        "alternate_filled_slots": sum(r["filled"] for r in actual_alt.values()),
        "best_available_two_branches": sum(max(len(r["fixed"]),len(r["alternate"])) for r in detail),
        "fixed_core_tokens": sum(core_usage[i] for i in ids), "arms": rollup, "api": ledger, "issue_executions": 0,
    }
    if len(arms) == 1:
        result["scenario_unknown"] = Counter(r["unknown"] for r in lists.values() if r["unknown"])
        result["scenario_bindings"] = Counter(r["binding"]["basis"] for r in lists.values() if "binding" in r)
    dump(folder / "summary.json", result)
    print(folder.parent.name, T.compact(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "run"))
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--only", nargs="+", type=int, choices=(184, 185, 186), default=(184, 185, 186))
    parser.add_argument("--scenario-replay-from")
    args = parser.parse_args()
    common = T.shared()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    start = time.monotonic()
    out = [T.RUNS / name / (args.stamp + "-arms") for name in NAMES]
    if args.stage == "prepare":
        prepare(out, args.only, common)
    else:
        meter = T.tokenizer_for(common.P.SYSTEM)
        gate = common.Gate()
        core_usage = {i: r["prompt_tokens"] + r["completion_tokens"]
                      for i, r in T.usage(T.REF / "20261126-arms", "B").items()}
        core = T.indexed(T.REF / "20261126-candidates/candidates.jsonl")
        for number, folder in enumerate(out, 184):
            if number not in args.only:
                continue
            scenario = number == 185
            if scenario and args.scenario_replay_from:
                original = T.RUNS / NAMES[1] / (args.scenario_replay_from + "-arms")
                plan, front, cases = replay_158_scenarios(folder, original, common, meter)
            else:
                path = folder / "inputs.jsonl"
                plan = read(folder / "sample.json")
                assert T.digest(path.read_bytes()) == plan["input_sha256"]
                data = T.indexed(path)
                assert set(data) == set(plan["ids"])
                front = run_front(folder / "route", data, common, gate, scenario=scenario)
                cases = scenario_terminals(folder, data, front, common, meter) if scenario else data
            alternate = settle_terminal(folder / "terminal", cases, common, gate)
            for iid in alternate:
                cases[iid]["core_order"] = [[c["path"], c["qname"]] for c in core[iid]["cand"]["B"]]
            score(folder, plan["ids"], front, cases, alternate, core_usage, ("G",) if scenario else ("N", "G"))
    print(f"three-route {args.stage} elapsed {time.monotonic()-start:.1f}s", flush=True)


if __name__ == "__main__":
    main()
