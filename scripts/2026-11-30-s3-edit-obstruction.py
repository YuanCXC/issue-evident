"""Blind candidate-coverage replay for confirmed Python keyword obstructions."""
from __future__ import annotations

import argparse
import ast
import doctest
import gc
import importlib.util
import io
import json
import re
import statistics
import textwrap
import time
import tokenize
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s145_runner", ROOT / "scripts/2026-11-30-s3-mechanical-blocks.py")
S145 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S145)

import memguard  # noqa: E402

S143, S142, S140 = S145.S143, S145.S142, S145.S140
S127 = S140.S.S127
RUNS = S142.RUNS
EXPERIMENT = "146-s3-edit-obstruction"
CAPS = {"blocks": 4, "candidates": 40, "source_tokens": 2000}
DEPENDENCIES = ("scripts/2026-11-30-s3-mechanical-blocks.py", "scripts/2026-11-29-s3-executable-source.py",
                "scripts/2026-11-28-s3-scope-nav.py", "scripts/2026-11-26-s3-conditional-outcome.py",
                "experiments/009-mechanism-library/code/p1_access.py", "experiments/009-mechanism-library/code/pool.py")
TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)
TRACE = re.compile(r'^\s*File "([^"\n]+)", line (\d+), in ([^\r\n]+)', re.M)
UNEXPECTED = re.compile(r"\bTypeError:\s+([\w.]+)\(\) got an unexpected keyword argument ['\"](\w+)['\"]")
FENCE = re.compile(r"^\s*```([^\r\n]*)\r?\n(.*?)^\s*```[^\r\n]*", re.M | re.S)
INLINE = re.compile(r"`([^`\r\n]+)`")
DOTTED = re.compile(r"(?<!\w)[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?!\w)")
FORWARD = re.compile(r"\b(?:pass\w*|forward\w*|propagat\w*|preserv\w*|ignor\w*|overwrit\w*|respect\w*)\b", re.I)
PARAMETER = re.compile(r"\b(?:keyword|argument|parameter|option)s?\b", re.I)
REQUEST = re.compile(r"\b(?:accept\w*|support\w*|allow\w*|honou?r\w*|should|expect\w*)\b", re.I)
NOT_LITERAL = object()


def sha(value):
    return sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def sources_for_140():
    sampler = ast.parse((ROOT / "scripts/2026-11-29-s3-holdout-sample.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(stmt.value) for stmt in sampler.body if isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "SOURCES" for t in stmt.targets))


def cohort():
    reference = S142.rows(S143.REFERENCE)
    used = {r["iid"] for rel in sources_for_140() + ["133-group-schema/20261128T1540-pilot/rows.jsonl"]
            for r in S142.rows(RUNS / rel)}
    dev = {r["iid"]: r["kept"] for r in reference}
    used.update(dev)
    for folder in RUNS.iterdir():
        if folder.name[:3] in {str(i) for i in range(141, 146)}:
            assert all(row["iid"] in used for path in folder.glob("*/rows.jsonl") for row in S142.rows(path))
    historical = RUNS / "127-conditional-outcome-facts/20261126-arms"
    candidates = {r["iid"]: {"n_func": r["n_func"], "budget": r["per_func_tok"], "kept": r["arms"]["A"]["picks"][:7]}
                  for r in S142.rows(historical / "rows.jsonl") if r["iid"] not in used}
    requests = {r["iid"]: r["prompt_sha256"] for r in S142.rows(historical / "requests.jsonl")
                if r["iid"] in candidates and r["stage"] == "A" and r["status"] == "ok"}
    assert len(dev) == 48 and len(used) == 149 and len(candidates) == 150
    assert set(candidates) == set(requests) and all(len(r["kept"]) == 7 for r in candidates.values())
    return dev, candidates, requests


def parse_tree(text):
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def import_bindings(nodes):
    names = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for item in node.names:
                root = item.name.split(".")[0]
                names[item.asname or root] = item.name if item.asname else root
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.update({item.asname or item.name: f"{node.module}.{item.name}"
                          for item in node.names if item.name != "*"})
    return names


def dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = dotted_name(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def expand(name, imports):
    if not name:
        return None
    first, dot, rest = name.partition(".")
    return imports[first] + dot + rest if first in imports else None


def issue_examples(text):
    chunks = []
    for lang, body in FENCE.findall(text):
        if lang.strip().lower() not in ("", "python", "py", "pycon", "ipython"):
            continue
        if ">>>" in body:
            try:
                chunks.extend(example.source for example in doctest.DocTestParser().get_examples(body))
            except ValueError:
                continue
        else:
            chunks.append(textwrap.dedent(body))
    chunks.extend(value for value in INLINE.findall(text) if "(" in value and "=" in value)
    imports, seen, result = {}, set(), []
    for chunk in chunks:
        tree = parse_tree(chunk)
        if tree is None:
            continue
        for stmt in tree.body:
            imports.update(import_bindings([stmt]))
            for call in (n for n in ast.walk(stmt) if isinstance(n, ast.Call)):
                name = dotted_name(call.func)
                snippet = ast.get_source_segment(chunk, call) or ""
                for kw in call.keywords:
                    if kw.arg is None:
                        continue
                    key = (snippet, kw.arg)
                    if key in seen:
                        continue
                    seen.add(key)
                    result.append({"name": name, "qualified": expand(name, imports), "keyword": kw.arg,
                                   "quote": snippet, "value": literal(kw.value), "expanded": any(
                                       isinstance(a, ast.Starred) for a in call.args) or any(
                                           k.arg is None for k in call.keywords)})
    return result


def literal(node):
    try:
        return ast.literal_eval(node)
    except (TypeError, ValueError):
        return NOT_LITERAL


def admits(node, keyword):
    return bool(node.args.kwarg or any(arg.arg == keyword for arg in node.args.args + node.args.kwonlyargs))


def signature_rows(source, node):
    end = node.body[0].lineno
    fragment = textwrap.dedent("\n".join(source.splitlines()[node.lineno - 1:end]))
    depth = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(fragment).readline):
            if tok.type != tokenize.OP:
                continue
            if tok.string in "([{":
                depth += 1
            elif tok.string in ")]}":
                depth -= 1
            elif tok.string == ":" and depth == 0:
                return list(range(node.lineno, node.lineno + tok.start[0]))
    except (IndentationError, tokenize.TokenError):
        pass
    return [node.lineno]


class Binding:
    def __init__(self, task, source):
        self.source = source
        self.members = {m["id"]: (b["path"], m) for b in task["blocks"] for m in b["members"]}
        self.by_name = defaultdict(list)
        self.by_path = defaultdict(list)
        for vid, (path, member) in self.members.items():
            name = member["qname"]
            module = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            self.by_name[name].append(vid)
            qualified = f"{module}.{name}".split(".")
            for start in range(len(qualified) - 1):
                self.by_name[".".join(qualified[start:])].append(vid)
            self.by_path[path].append(vid)
        self.trees = {path: parse_tree(source[path]) for path in self.by_path}
        indexed = {path: {(n.lineno, n.end_lineno): n for n in ast.walk(tree) if isinstance(n, TYPES)}
                   for path, tree in self.trees.items() if tree is not None}
        self.nodes = {vid: indexed.get(path, {}).get((m["start"], m["end"]))
                      for vid, (path, m) in self.members.items()}

    def named(self, name, constructor=False):
        if not name:
            return None
        ids = set(self.by_name.get(name, []))
        if not ids and constructor:
            ids = set(self.by_name.get(f"{name}.__init__", []))
        return next(iter(ids)) if len(ids) == 1 else None

    def frame(self, path, lineno, name, reported):
        path = path.replace("\\", "/")
        matching = [p for p in self.by_path if path == p or path.endswith(f"/{p}")]
        if len(matching) != 1:
            return None
        source = self.source[matching[0]].splitlines()
        same_name = [vid for vid in self.by_path[matching[0]] if self.nodes[vid] is not None
                     and self.members[vid][1]["qname"].rsplit(".", 1)[-1] == name]
        matches = []
        for vid in same_name:
            lo, hi = self.nodes[vid].lineno, self.nodes[vid].end_lineno
            if reported:
                matches.extend((vid, line) for line in range(lo, hi + 1) if source[line - 1].strip() == reported)
            elif lo <= lineno <= hi:
                matches.append((vid, lineno))
        return matches[0] if len(matches) == 1 else None

    def point(self, vid, line):
        path, member = self.members[vid]
        return {"id": vid, "path": path, "function": member["qname"], "line": line}

    def source_callee(self, vid, call, keyword):
        path, _ = self.members[vid]
        tree = self.trees[path]
        if tree is None:
            return None
        dotted = dotted_name(call.func)
        if dotted is None:
            return None
        first = dotted.split(".")[0]
        # Rebound source names, nested scopes, descriptors and dynamic calls stay unknown.
        node = self.nodes[vid]
        local = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        local.update(x.arg for x in ast.walk(node.args) if isinstance(x, ast.arg))
        if first in local:
            return None
        imported = expand(dotted, import_bindings(tree.body))
        ids = [other for other in self.by_path[path] if self.members[other][1]["qname"] == dotted]
        result = self.named(imported) if imported else (ids[0] if len(ids) == 1 and "." not in dotted else None)
        other = self.nodes.get(result)
        if (other is None or other.decorator_list or not admits(other, keyword)
                or any(isinstance(n, ast.Name) and n.id == first and isinstance(n.ctx, ast.Store)
                       for stmt in tree.body if not isinstance(stmt, (*TYPES, ast.ClassDef)) for n in ast.walk(stmt))):
            return None
        return result


def evidence(binding, vid, keyword, quote, call_point, kind, lines, kept, receiver=None):
    node = binding.nodes[vid]
    actual_receiver = receiver if receiver is not None else vid
    return {"kind": kind, "keyword": keyword, "issue_quote": quote, "call_point": call_point,
            "receiver": binding.point(actual_receiver, binding.nodes[actual_receiver].lineno),
            "restriction": binding.point(vid, lines[0]), "restriction_lines": lines,
            "in_top7": vid in kept, "source": "\n".join(
                binding.source[binding.members[vid][0]].splitlines()[line - 1] for line in lines),
            "function_span": [node.lineno, node.end_lineno]}


def check_forward(binding, vid, example, kept, intent):
    keyword, node = example["keyword"], binding.nodes[vid]
    if not intent or node.decorator_list:
        return None, "no_confirmed_forward_intent"
    body = [s for s in node.body if not isinstance(s, ast.Pass) and not (
        isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))]
    if not body or not isinstance(body[-1], (ast.Return, ast.Expr)) or not isinstance(body[-1].value, ast.Call):
        return None, "no_straight_line_forward_call"
    call = body[-1].value
    callee = binding.source_callee(vid, call, keyword)
    if callee is None:
        return None, "forward_callee_unresolved"
    point = binding.point(vid, call.lineno)
    point["callee"] = binding.point(callee, binding.nodes[callee].lineno)
    fixed = next((kw for kw in call.keywords if kw.arg == keyword and isinstance(kw.value, ast.Constant)), None)
    fixed_call = all(k.arg is not None for k in call.keywords) and not any(
        isinstance(arg, ast.Starred) for arg in call.args)
    if len(body) == 1 and fixed and fixed_call and example["value"] is not NOT_LITERAL:
        if type(example["value"]) is not type(fixed.value.value) or example["value"] != fixed.value.value:
            return evidence(binding, vid, keyword, intent, point, "constant_forward", [fixed.lineno], kept), None
    if len(body) == 2 and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Call):
        pop = body[0].value
        kwarg = node.args.kwarg
        expansion = [k for k in call.keywords if k.arg is None]
        if (kwarg and dotted_name(pop.func) == f"{kwarg.arg}.pop" and pop.args
                and literal(pop.args[0]) == keyword and len(expansion) == 1
                and dotted_name(expansion[0].value) == kwarg.arg and all(k.arg != keyword for k in call.keywords)):
            return evidence(binding, vid, keyword, intent, point, "discard_forward", [pop.lineno], kept), None
    if len(body) == 2 and isinstance(body[0], ast.Delete) and fixed_call:
        deleted = body[0].targets
        if (len(deleted) == 1 and dotted_name(deleted[0]) == keyword
                and any(a.arg == keyword for a in node.args.args + node.args.kwonlyargs)
                and all(k.arg != keyword for k in call.keywords)
                and not any(isinstance(n, ast.Name) and n.id == keyword for n in ast.walk(call))):
            return evidence(binding, vid, keyword, intent, point, "discard_forward", [body[0].lineno], kept), None
    return None, "no_confirmed_forward_restriction"


def bind_issue(text, binding, kept):
    examples = issue_examples(text)
    quotes = text.splitlines()
    stable_quotes = [line.strip() for line in quotes if PARAMETER.search(line) and REQUEST.search(line)]
    frames = list(TRACE.finditer(text))
    frame_points = {}
    for frame in frames:
        following = text[frame.end():].splitlines()
        reported = following[1].strip() if len(following) > 1 and following[1].startswith("    ") else ""
        frame_points[frame.start()] = binding.frame(frame[1], int(frame[2]), frame[3].strip(), reported)
    anchors = [point[0] for frame in reversed(frames) if (point := frame_points[frame.start()]) is not None]
    names = [match.group() for match in DOTTED.finditer(text)] + [x.strip() for x in INLINE.findall(text)]
    anchors += [vid for name in names if (vid := binding.named(name)) is not None]
    direct = list(dict.fromkeys(anchors))
    bound, confirmed, unknown = [], [], Counter()
    handled = set()
    for error in UNEXPECTED.finditer(text):
        name, keyword = error.groups()
        vid = binding.named(name)
        preceding = [(text.rfind(x["quote"], 0, error.start()), x["quote"])
                     for x in examples if x["keyword"] == keyword]
        last_position, quote = max(preceding, default=(-1, ""))
        if last_position < 0:
            quote = next((line for line in stable_quotes if re.search(rf"\b{re.escape(keyword)}\b", line)), None)
        frame = next((f for f in reversed(frames) if f.end() < error.start()), None)
        located = frame_points[frame.start()] if frame is not None else None
        node = binding.nodes.get(vid)
        if vid is not None and vid not in direct:
            direct.append(vid)
        if not quote or located is None or node is None:
            unknown["trace_receiver_or_callpoint_unresolved"] += 1
            continue
        caller, line = located
        calls = [c for c in ast.walk(binding.nodes[caller]) if isinstance(c, ast.Call)
                 and c.lineno <= line <= c.end_lineno]
        if len(calls) != 1:
            unknown["trace_callpoint_ambiguous"] += 1
            continue
        point = binding.point(caller, line)
        source = binding.source[point["path"]]
        point.update(source=ast.get_source_segment(source, calls[0]), runtime=error.group(),
                     reported_line=int(frame[2]))
        bound.append({"keyword": keyword, "receiver": vid, "call_point": point})
        handled.add((vid, keyword))
        if not admits(node, keyword):
            path = binding.members[vid][0]
            confirmed.append(evidence(binding, vid, keyword, quote, point, "reception_signature",
                                      signature_rows(binding.source[path], node), kept))
        else:
            unknown["trace_receiver_signature_accepts_keyword"] += 1

    for example in examples:
        qualified, keyword = example["qualified"], example["keyword"]
        vid = binding.named(qualified, constructor=True)
        node = binding.nodes.get(vid)
        if node is None or node.decorator_list or example["expanded"]:
            unknown["example_binding_or_expansion_unresolved"] += 1
            continue
        if (vid, keyword) in handled:
            continue
        handled.add((vid, keyword))
        direct.append(vid)
        point = {"issue_call": example["quote"], "qualified": qualified}
        bound.append({"keyword": keyword, "receiver": vid, "call_point": point})
        if not admits(node, keyword):
            path = binding.members[vid][0]
            confirmed.append(evidence(binding, vid, keyword, example["quote"], point, "reception_signature",
                                      signature_rows(binding.source[path], node), kept))
            continue
        line = next((line.strip() for line in quotes if FORWARD.search(line)
                     and re.search(rf"\b{re.escape(keyword)}\b", line)), None)
        found, why = check_forward(binding, vid, example, kept, line)
        if found:
            confirmed.append(found)
        else:
            unknown[why] += 1
    if not examples and not UNEXPECTED.search(text):
        unknown["no_explicit_keyword_example_or_reported_rejection"] += 1
    return list(dict.fromkeys(direct)), bound, confirmed, dict(unknown)


def task_for_holdout(iid, world, original, recorded_hash, prior, terms, issue):
    files = list(dict.fromkeys(prior["s1_10"] + prior["extra"]))
    world.build(terms, q_text=issue)
    meta, _, index = world._p0.fn_index
    scores = index.score_query(terms)
    file_set = set(files)
    win = sorted((i for i, m in enumerate(meta) if m["path"] in file_set
                  and not S140.P0._is_test_path(m["path"])), key=lambda i: (-scores[i], meta[i]["path"], meta[i]["qname"]))
    assert len(win) == original["n_func"] and max(original["kept"]) <= len(win), iid
    bodies, _ = S127.render_arm(meta, win, world, set(terms), original["budget"], "A")
    rebuilt_hash = sha(S127.build_prompt(issue, bodies))
    if rebuilt_hash != recorded_hash:
        raise RuntimeError(f"127 raw source prompt hash mismatch: {iid}")
    funcs = [{"id": vid, **{k: meta[i][k] for k in ("path", "qname", "start", "end")}}
             for vid, i in enumerate(win, 1)]
    blocks, mapping, _ = S140.S135.build_blocks(files, world.content, funcs)
    assert len(mapping) == len(win)
    return {"iid": iid, "blocks": blocks, "id_to_block": {str(k): v for k, v in mapping.items()},
            "per_func_tok": original["budget"], "source_prompt_hash": rebuilt_hash}


def body_rows(binding, vid, lines, info):
    if not info["code_lines"]:
        return set()
    path = binding.members[vid][0]
    source = binding.source[path]
    raw = source.splitlines()
    node = binding.nodes[vid]
    comments = S140.S137.comment_only_lines(source)
    positions = [i for lo, hi in S140.S137.stmt_spans(node) for i in range(lo, hi + 1)
                 if raw[i - 1].strip() and i not in comments]
    if info["mode"] == "clip":
        positions = positions[:info["code_lines"]]
    elif info["omitted"]:
        lo, hi = info["omitted"]
        positions = [i for i in positions if not lo <= i <= hi]
    clean_output = [line for line in lines if line.strip() != S140.S137.MARK.strip()]
    # Real ellipsis statements have the same rendered spelling as the omission marker.
    clean_source = ["  " + raw[i - 1].rstrip() for i in positions if raw[i - 1].strip() != "..."]
    assert clean_source == clean_output, (path, vid, info)
    return {i for i in positions if raw[i - 1].strip() != "..."}


def plan(task, issue, kept, source):
    binding = Binding(task, source)
    direct, bound, proofs, unknown = bind_issue(issue, binding, set(kept))
    mapping = task["id_to_block"]
    baseline = list(dict.fromkeys(mapping[str(vid)] for vid in direct + sorted(binding.members)))
    first = [mapping[str(p["restriction"]["id"])] for p in proofs if not p["in_top7"]]
    block_source = S145.BlockSources(task, set(kept), source)
    selected = {"A": block_source.take(baseline, CAPS),
                "B": block_source.take(list(dict.fromkeys(first + baseline)), CAPS)}
    arms = {}
    for arm, blocks in selected.items():
        resources = block_source.resources(blocks)
        assert all(resources[k] <= v for k, v in CAPS.items())
        pool = [m["id"] for bid in blocks for m in block_source.members[bid]]
        shown = {vid for bid in blocks for vid in block_source.render(bid)[1]}
        visible_proofs = []
        for i, proof in enumerate(proofs):
            vid = proof["restriction"]["id"]
            if vid not in pool:
                continue
            path, member = binding.members[vid]
            lines, info = S140.S137.render_exec(source[path], member["start"], member["end"], task["per_func_tok"])
            actual = body_rows(binding, vid, lines, info)
            head = source[path].splitlines()[member["start"] - 1].strip()
            if len(" ".join(head.split())) <= S140.S.SIG_CHARS:
                actual.add(member["start"])
            if set(proof["restriction_lines"]) <= actual:
                visible_proofs.append(i)
        arms[arm] = {"selected": blocks, "pool": pool, "readable": sorted(shown),
                     "visible_proofs": visible_proofs, **resources}
    keys = {str(vid): [path, m["qname"]] for vid, (path, m) in binding.members.items()}
    return {"iid": task["iid"], "source_prompt_hash": task.get("source_prompt_hash"), "kept": kept,
            "keys": keys, "direct_anchors": direct, "bound": bound, "evidence": proofs,
            "unknown": unknown, "prioritised_blocks": list(dict.fromkeys(first)), "arms": arms}


def selection_stage(stage, out, dev, holdout, hashes):
    prior = {r["iid"]: {"s1_10": r["s1_10"], "extra": r["extra"]} for r in S142.rows(S127.SOURCE)}
    dev_tasks = {t["iid"]: {"iid": t["iid"], "blocks": t["blocks"], "id_to_block": t["id_to_block"],
                            "per_func_tok": t["per_func_tok"]} for t in S140.load_precheck(S142.PRECHECK)}
    dest = out / stage / "rows.jsonl"
    done = {row["iid"] for row in S142.rows(dest)}
    cohort_ids = sorted(dev if stage == "develop" else holdout)
    assert done <= set(cohort_ids)
    started = time.monotonic()
    for n, iid in enumerate(cohort_ids, 1):
        if iid in done:
            continue
        world = None
        try:
            terms, issue = S140.P0.issue_terms(iid)
            world = S140.P1.P1World(iid, query_mode="single")
            if stage == "develop":
                task, kept = dev_tasks[iid], dev[iid]
            else:
                original = holdout[iid]
                task = task_for_holdout(iid, world, original, hashes[iid], prior[iid], terms, issue)
                kept = original["kept"]
            result = plan(task, issue, kept, world.content)
            S140.append(dest, result)
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        rss = memguard.check(S140.S.RSS_LIMIT, iid)
        if n == 1 or n % 8 == 0 or n == len(cohort_ids):
            print(f"{stage} {n}/{len(cohort_ids)} {iid} rss={rss:.0f}MiB "
                  f"pool_cache={len(S140.P0.Pool._cache)} elapsed={time.monotonic()-started:.0f}s", flush=True)


def score_rows(rows, labels, path):
    totals = Counter()
    result = []
    for row in rows:
        keys = {int(vid): tuple(key) for vid, key in row["keys"].items()}
        by_key = defaultdict(set)
        for vid, key in keys.items():
            by_key[key].add(vid)
        gold = set(labels[row["iid"]]["targets"])
        kept = {keys[vid] for vid in row["kept"]}
        missed = (gold & by_key.keys()) - kept
        def visible_ids(arm):
            return set(row["arms"][arm]["readable"])
        hits = {arm: sorted(key for key in missed if by_key[key] & visible_ids(arm)) for arm in ("A", "B")}
        actual_proofs = {arm: {keys[row["evidence"][i]["restriction"]["id"]]
                               for i in row["arms"][arm]["visible_proofs"]} for arm in ("A", "B")}
        gains, losses = set(hits["B"]) - set(hits["A"]), set(hits["A"]) - set(hits["B"])
        prioritised = {keys[p["restriction"]["id"]] for p in row["evidence"] if not p["in_top7"]}
        anchors = {keys[vid] for vid in row["direct_anchors"]}
        result.append({**{k: v for k, v in row.items() if k != "keys"}, "missed_window_targets": sorted(missed),
                       "readable_targets": hits, "gained": sorted(gains), "lost": sorted(losses),
                       "gained_by_confirmed_constraint": sorted(gains & prioritised & actual_proofs["B"]),
                       "anchor_targets": sorted(anchors & missed),
                       "shown_constraint_targets": {arm: sorted(actual_proofs[arm] & missed) for arm in ("A", "B")},
                       "three_slot_upper": {arm: len(kept & gold) + min(3, len(hits[arm])) for arm in ("A", "B")}})
        totals.update({"tasks": 1, "gold_total": len(gold), "gold_window": len(gold & by_key.keys()),
                       "direct_hits": len(kept & gold), "missed_window": len(missed),
                       "tasks_bound": bool(row["bound"]), "tasks_confirmed": bool(row["evidence"]),
                       "tasks_prioritised": bool(row["prioritised_blocks"]), "tasks_unknown": bool(row["unknown"]),
                       "tasks_changed_blocks": set(row["arms"]["A"]["selected"]) != set(row["arms"]["B"]["selected"]),
                       "direct_anchor_targets": len(anchors & missed), "gained": len(gains), "lost": len(losses),
                       "gained_by_confirmed_constraint": len(gains & prioritised & actual_proofs["B"])})
        for arm in ("A", "B"):
            totals.update({f"{arm}_readable_targets": len(hits[arm]),
                           f"{arm}_shown_constraint_targets": len(actual_proofs[arm] & missed),
                           f"{arm}_three_slot_upper": result[-1]["three_slot_upper"][arm],
                           f"{arm}_source_tokens": row["arms"][arm]["source_tokens"]})
    path.write_text("".join(S142.dump(row) + "\n" for row in result), encoding="utf-8")
    totals["net"] = totals["gained"] - totals["lost"]
    summary = dict(totals)
    summary["unknown_reasons"] = dict(sum((Counter(row["unknown"]) for row in rows), Counter()))
    for arm in ("A", "B"):
        summary[f"{arm}_median_candidates"] = statistics.median(r["arms"][arm]["candidates"] for r in rows)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--stage", choices=("develop", "freeze", "blind", "score"), required=True)
    args = parser.parse_args()
    memguard.watch(S140.S.RSS_LIMIT)
    dev, holdout, hashes = cohort()
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": EXPERIMENT, "caps": CAPS, "model_calls": 0,
                "runner_sha256": sha(Path(__file__).read_bytes()),
                "dependencies_sha256": {p: sha((ROOT / p).read_bytes()) for p in DEPENDENCIES},
                "dev_ids": sorted(dev), "holdout_ids": sorted(holdout), "127_prompt_sha256": hashes}
    frozen = out / "freeze.json"
    if args.stage == "develop":
        if frozen.exists():
            raise RuntimeError("Development already frozen")
        selection_stage("develop", out, dev, holdout, hashes)
        return
    development = S142.rows(out / "develop" / "rows.jsonl")
    if len(development) != 48:
        raise RuntimeError("Development results are incomplete")
    if args.stage == "freeze":
        if frozen.exists():
            raise RuntimeError("Freeze manifest already exists")
        S143.write_json(frozen, manifest)
        print(f"frozen dev={len(dev)} holdout={len(holdout)} sha256={manifest['runner_sha256']}", flush=True)
        return
    if json.loads(frozen.read_text(encoding="utf-8")) != manifest:
        raise RuntimeError("Frozen rules or cohort changed")
    if args.stage == "blind":
        selection_stage("blind", out, dev, holdout, hashes)
        return
    blind = S142.rows(out / "blind" / "rows.jsonl")
    assert len(blind) == 150 and {r["iid"] for r in blind} == set(holdout)
    assert all(r["source_prompt_hash"] == hashes[r["iid"]] for r in blind)
    labels = S140.S.E.load_gold(set(dev) | set(holdout))
    summary = {"model_calls": 0, "development": score_rows(development, labels, out / "develop" / "scored.jsonl"),
               "holdout": score_rows(blind, labels, out / "rows.jsonl")}
    S143.write_json(out / "summary.json", summary)
    print(S142.dump(summary), flush=True)


if __name__ == "__main__":
    main()
