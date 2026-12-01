"""Freeze issue observations, localize them with shared static evidence, then score."""
from __future__ import annotations

import argparse
import ast
import builtins
import gc
import importlib.util
import json
import re
import time
import warnings
from collections import defaultdict
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s146", ROOT / "scripts/2026-11-30-s3-edit-obstruction.py")
S146 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S146)
S127, S140, S142, S143 = S146.S127, S146.S140, S146.S142, S146.S143
memguard = S146.memguard
EXPERIMENT = "153-s3-joint-observation-localization"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
HISTORY = S142.RUNS / "127-conditional-outcome-facts/20261126-arms"
ISSUES = ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl"
SAMPLES = {"matplotlib__matplotlib-23563", "django__django-14999"}
K = 10
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NESTED = (*FUNCTIONS, ast.ClassDef, ast.Lambda)

ERR = r"(?:[A-Za-z_]\w*\.)*(?:[A-Za-z_]\w*(?:Error|Exception|Warning)|Error|Exception|Warning|KeyboardInterrupt|SystemExit)"
TERMINAL = re.compile(rf"^(?:E\s+)?(?P<type>{ERR})(?:\s*:\s*(?P<message>.*))?$")
LABELED_ERROR = re.compile(rf"(?<![\w.])(?P<type>{ERR})\s*:\s*(?P<message>.*?)(?=\s+(?:will appear|will occur|was raised|is raised|which|when)\b|$)", re.I)
PROSE_RAISE = re.compile(rf"\b(?:raise[sd]?|raising|got|get|getting|receiv(?:e|ed)|throws?)\s+(?:an?\s+|the\s+)?[`']?(?P<type>{ERR})\b")
QUOTED = re.compile(r"\b(?:reports?|gives?|raises?|gets?|shows?|throws?|got|get)\s+(?:the\s+)?(?:following\s+)?error\s+(['\"])(?P<message>.+?)\1", re.I)
BACKEND = re.compile(r"\bIn\s+(?P<backend>PostgreSQL|Postgres|SQLite|MySQL|MariaDB|Oracle)\s*,?\s+(?P<message>it\s+(?:drops?|recreates?|creates?|renames?|raises?|fails?|returns?|alters?|deletes?)\b[^.\n]+)", re.I)
HEADER = re.compile(r"^(?:#{1,6}\s+|\*\*|__)?(?P<kind>actual(?:\s+(?:output|behavior|behaviour|result|outcome))?|observed(?:\s+(?:output|behavior|behaviour|result|outcome))?|expected(?:\s+(?:output|behavior|behaviour|result|outcome))?|code for reproduction|steps to reproduce|reproduction)\s*(?:\*\*|__)?\s*:?[ \t]*(?P<inline>.*)$", re.I)
TRACE_FRAME = re.compile(r'^\s*File ["\'](?P<file>.*?)["\'], line (?P<line>\d+), in (?P<name>.+?)\s*$')
CHAIN = re.compile(r"During handling of the above exception|The above exception was the direct cause", re.I)
SEQUENCE = re.compile(r"\b(?:when next|after (?:the first|that error|this error|that exception|this exception)|subsequently)\b", re.I)
CONDITION = re.compile(r"\b(?:if|when|after|with)\b[^.;]{4,260}$", re.I)
FIELD = re.compile(r"\bhas no attribute ['\"](\w+)['\"]")


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, (line for line in stream if line.strip()))


def type_name(name):
    return name.rsplit(".", 1)[-1] if name else None


def norm(text):
    return " ".join(re.sub(r"0x[0-9a-fA-F]{6,}", "<address>", text).replace("`", "").split()).strip()


def message_key(text, typ):
    value = re.sub(r"\*\*(\w+)\*\*(?=\()", r"__\1__", norm(text))
    value = re.sub(r'"\s+(?:warnings?|in\s+.*)$', "", value, flags=re.I)
    if typ == "SyntaxError":
        value = re.sub(r"\s+\(<string>, line \d+\)$", "", value)
    return value.strip().rstrip(' .:)"]').strip('"')


def merge_observation(left, right):
    left["positions"].extend(right["positions"])
    left["type"] = left["type"] or right["type"]
    left["trigger"] = left["trigger"] or right["trigger"]
    if right["frames"] and not left["frames"]:
        left["frames"] = right["frames"]
        left["actual"] = right["actual"]


def one_typo(a, b):
    if len(a) > len(b):
        a, b = b, a
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    return len(b) == len(a) + 1 and any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def freeze_file(path, data):
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == data, path
    else:
        S143.write_json(path, data)


def load_issues(ids):
    wanted = set(ids)
    issues = {row["instance_id"]: row["problem_statement"] for row in jsonl(ISSUES)
              if row["instance_id"] in wanted}
    assert set(issues) == wanted
    return issues


def observations(iid, text):
    lines = text.replace("\r\n", "\n").replace("\r", "").splitlines()
    hits, expected, actual_sections = [], [], []
    section = None
    stack, open_frame = [], None
    trace = False
    in_code = False

    def add(line, col, kind, actual, typ=None, frames=(), trigger=None):
        actual = actual.strip().strip("`")
        if not actual:
            return
        source = lines[line - 1]
        if trigger is None:
            context = CONDITION.search(source[max(0, col - 260):col].rstrip())
            trigger = context[0] if context else None
        hits.append({"kind": kind, "type": type_name(typ), "actual": actual, "positions": [[line, col]],
                     "trigger": trigger, "expected": None, "frames": list(frames)})

    for line, raw in enumerate(lines, 1):
        value = raw.strip().lstrip(">").strip()
        if value.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        heading = HEADER.fullmatch(value)
        if heading and not in_code and not trace:
            key = heading["kind"].lower().split()[0]
            # Unmarked words at the start of ordinary prose are not headings.
            if not (value.startswith(("#", "**", "__")) or ":" in value or not heading["inline"]):
                heading = None
            else:
                section = {"kind": key, "line": line, "parts": []}
                if key in ("expected", "actual", "observed"):
                    (expected if key == "expected" else actual_sections).append(section)
                if heading["inline"]:
                    section["parts"].append(heading["inline"])
                continue
        if value.startswith("#") and not in_code and not trace:
            section = None
        if section and value:
            section["parts"].append(value)

        if "Traceback (most recent call last)" in value:
            trace, stack, open_frame = True, [], None
            continue
        frame = TRACE_FRAME.fullmatch(value)
        if frame:
            trace = True
            open_frame = {"path": frame["file"], "line": int(frame["line"]), "function": frame["name"],
                          "reported": None, "issue_line": line}
            stack.append(open_frame)
            continue
        terminal = TERMINAL.fullmatch(value.strip("`"))
        if terminal and (trace or ":" in value or value.startswith("E ")):
            if trace or not section or section["kind"] != "expected":
                typ, actual = terminal["type"], terminal["message"] or terminal["type"]
                if stack or (typ.lower() not in {"error", "exception"} and not actual.startswith("/")):
                    add(line, 0, "exception", actual, typ, stack)
            trace, stack, open_frame = False, [], None
            continue
        if open_frame and value and not CHAIN.search(value):
            if not value.startswith(("^", "~")):
                open_frame["reported"] = value
                open_frame = None
            continue
        if trace or in_code or (section and section["kind"] == "expected") or value.startswith("<!--"):
            continue
        for m in LABELED_ERROR.finditer(raw):
            actual = m["message"].strip()
            typ = m["type"]
            if typ.lower() in {"error", "exception"}:
                inner = TERMINAL.fullmatch(actual.strip("`:."))
                if inner and inner["message"]:
                    typ, actual = inner["type"], inner["message"]
                else:
                    continue
            if actual and not actual.startswith("/"):
                add(line, m.start(), "exception", actual, typ)
        for m in PROSE_RAISE.finditer(raw):
            prefix = raw[max(0, m.start() - 35):m.start()]
            if not re.search(r"\b(?:not|should|never|expected to|must|doesn't|don't)\b[^.;]{0,24}$", prefix, re.I):
                add(line, m.start(), "exception", m["type"], m["type"])
        for m in QUOTED.finditer(raw):
            add(line, m.start(), "exception", m["message"])
        for m in BACKEND.finditer(raw):
            add(line, m.start(), "backend_outcome", m["message"].strip(), trigger=f"In {m['backend']}")

    expected_parts = ["\n".join(s["parts"]).strip()[:1800] for s in expected if s["parts"]]
    requirements = [m[0] for m in re.finditer(r"[^.\n]{0,130}\b(?:must be a noop|should be a no-op)\b[^.\n]{0,60}", text, re.I)]
    for item in actual_sections:
        previous = [h for h in hits if h["positions"][0][0] >= item["line"] and
                    h["positions"][0][0] <= item["line"] + 2 + len(item["parts"])]
        actual = "\n".join(item["parts"]).strip()
        if expected_parts and actual and not previous and not re.search(r'Traceback|\bNo response\b|File ["\'].*?line \d+', actual, re.I):
            add(item["line"], 0, "stated_output", actual[:1800], trigger=None)

    groups = []
    for hit in hits:
        equal = [g for g in groups if g["kind"] == hit["kind"] and
                 message_key(g["actual"], g["type"]) == message_key(hit["actual"], hit["type"]) and
                 (str(g["type"]).lower() == str(hit["type"]).lower() or g["type"] is None or hit["type"] is None) and
                 (g["kind"] != "backend_outcome" or g["trigger"] == hit["trigger"])]
        if len(equal) == 1:
            merge_observation(equal[0], hit)
        else:
            groups.append(hit)
    for group in list(groups):
        if group["kind"] != "exception" or group["frames"] or not group["type"]:
            continue
        typ = group["type"]
        key = message_key(group["actual"], typ)
        siblings = []
        for other in groups:
            if other is group or str(other["type"]).lower() != typ.lower():
                continue
            other_key = message_key(other["actual"], other["type"])
            if (other["frames"] and key.startswith(other_key) or
                    group["positions"][0][0] == 1 and other_key.startswith(key + " ")):
                siblings.append(other)
        if len(siblings) == 1:
            merge_observation(siblings[0], group)
            groups.remove(group)
    for group in list(groups):
        typ = group["type"]
        if typ and norm(group["actual"]) == typ:
            siblings = [g for g in groups if g is not group and g["type"] == typ and norm(g["actual"]) != typ]
            if not siblings and not group["frames"] and not hasattr(builtins, typ):
                siblings = [g for g in groups if g is not group and g["type"] and g["frames"] and
                            hasattr(builtins, g["type"]) and one_typo(typ, g["type"])]
            if len(siblings) == 1:
                merge_observation(siblings[0], group)
                groups.remove(group)
    for g in groups:
        g["positions"] = sorted({tuple(p) for p in g["positions"]})
        g["expected"] = expected_parts[0] if len(expected_parts) == 1 else (
            requirements[-1].strip() if g["kind"] == "backend_outcome" and requirements else None)
    groups.sort(key=lambda g: g["positions"][0])
    for i, group in enumerate(groups, 1):
        group["id"] = i

    relations = []
    for a, b in zip(groups, groups[1:]):
        stops = b["positions"] + ([(b["frames"][0]["issue_line"], 0)] if b["frames"] else [])
        for (lo, lcol), (hi, hcol) in ((p, q) for p in a["positions"] for q in stops if p < q):
            if hi - lo > 16:
                continue
            piece = lines[lo - 1][lcol:hcol] if lo == hi else "\n".join(
                [lines[lo - 1][lcol:], *lines[lo:hi - 1], lines[hi - 1][:hcol]])
            cue = CHAIN.search(piece) or SEQUENCE.search(piece)
            if cue:
                relations.append({"first": a["id"], "second": b["id"], "cue": cue[0],
                                  "issue_lines": [lo, hi]})
                break
    return {"iid": iid, "issue_sha256": S146.sha(text), "observations": groups, "sequence": relations,
            "sample_only": iid in SAMPLES}


def own_nodes(nodes):
    for node in nodes:
        yield node
        if not isinstance(node, NESTED):
            yield from own_nodes(ast.iter_child_nodes(node))


def dotted(node):
    return S146.dotted_name(node)


def raise_signature(node):
    if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
        return None
    name = dotted(node.exc.func)
    if name and len(node.exc.args) == 1 and not node.exc.keywords and isinstance(node.exc.args[0], ast.Constant):
        value = node.exc.args[0].value
        if isinstance(value, str):
            return type_name(name), norm(value)
    return None


def source_point(path, vid, qname, node, raw, line=None):
    line = node.lineno if line is None else line
    return {"id": vid, "path": path, "function": qname, "line": line, "source": raw[line - 1].strip()}


class Source:
    def __init__(self, task, content, files):
        self.members = {m["id"]: (b["path"], m) for b in task["blocks"] for m in b["members"]}
        self.path_order = {path: i for i, path in enumerate(files)}
        self.lines = {path: content[path].splitlines() for path in {p for p, _ in self.members.values()}}
        self.trees = {path: S146.parse_tree(content[path]) for path in self.lines}
        indexed = {path: {(n.lineno, n.end_lineno): n for n in ast.walk(tree) if isinstance(n, FUNCTIONS)}
                   for path, tree in self.trees.items() if tree is not None}
        self.nodes = {vid: indexed.get(path, {}).get((m["start"], m["end"]))
                      for vid, (path, m) in self.members.items()}
        self.raises = defaultdict(list)
        by_path_name = defaultdict(list)
        self.by_path_name = by_path_name
        for vid, fn in self.nodes.items():
            if fn is None:
                continue
            path, m = self.members[vid]
            by_path_name[(path, m["qname"].rsplit(".", 1)[-1])].append(vid)
            for node in own_nodes(fn.body):
                signature = raise_signature(node)
                if signature:
                    self.raises[signature].append((vid, node))

    def point(self, vid, node, line=None):
        path, member = self.members[vid]
        return source_point(path, vid, member["qname"], node, self.lines[path], line)

    def frame(self, frame):
        if not frame["reported"] or frame["path"].startswith("<"):
            return None
        reported_path = frame["path"].replace("\\", "/")
        match = []
        for path in self.lines:
            n = 0
            for a, b in zip(reversed(path.split("/")), reversed(reported_path.split("/"))):
                if a != b:
                    break
                n += 1
            if n >= 2 or path == reported_path:
                match.append((n, path))
        if not match:
            return None
        depth = max(n for n, _ in match)
        paths = [path for n, path in match if n == depth]
        if len(paths) != 1:
            return None
        path = paths[0]
        matches = []
        for vid in self.by_path_name[(path, frame["function"].split()[0])]:
            fn = self.nodes[vid]
            lines = self.lines[path]
            hits = [line for line in range(fn.lineno, fn.end_lineno + 1)
                    if lines[line - 1].strip() == frame["reported"]]
            if frame["line"] in hits:
                hits = [frame["line"]]
            for line in hits:
                statements = [n for n in own_nodes(fn.body) if isinstance(n, ast.stmt)
                              and not isinstance(n, NESTED) and n.lineno <= line <= n.end_lineno]
                if statements:
                    node = min(statements, key=lambda n: (n.end_lineno - n.lineno, -n.col_offset))
                    matches.append((vid, node, line))
        if len(matches) == 1:
            return matches[0]
        same_line = [item for item in matches if item[2] == frame["line"]]
        return same_line[0] if len(same_line) == 1 else None

    def evidence(self, observation):
        typ = observation["type"]
        message = norm(observation["actual"])
        result = []
        for vid, node in self.raises.get((typ, message), []):
            result.append((0, vid, node, self.point(vid, node), "exact_literal_raise", None))
        frames = observation["frames"]
        for index, frame in enumerate(frames):
            located = self.frame(frame)
            if located is None:
                continue
            vid, node, line = located
            priority = 0 if index == len(frames) - 1 else 1
            result.append((priority, vid, node, self.point(vid, node, line), "exact_stack_source", frame["issue_line"]))
        return sorted(result, key=lambda e: (e[0], self.path_order[e[3]["path"]], e[3]["line"], e[1]))

    def decisions(self, a, b):
        result = []
        a, b = ([e for e in group if e[4] == "exact_stack_source" or
                 sum(x[4] == "exact_literal_raise" for x in group) == 1] for group in (a, b))
        for left, right in ((x, y) for x in a for y in b if x[1] == y[1] and x[2] is not y[2]):
            vid = left[1]
            for node in own_nodes(self.nodes[vid].body):
                if not isinstance(node, ast.If) or not node.orelse:
                    continue
                then = set(own_nodes(node.body))
                other = set(own_nodes(node.orelse))
                if (left[2] in then and right[2] in other) or (left[2] in other and right[2] in then):
                    result.append({"kind": "opposite_branches", "choose": vid, "decider": self.point(vid, node),
                                   "locations": [left[3], right[3]]})
        return result

    def direct_callee(self, caller, call):
        path = self.members[caller][0]
        if not isinstance(call.func, ast.Name) or self.nodes[caller] not in self.trees[path].body:
            return None
        symbol = call.func.id
        if symbol in local_symbols(self.nodes[caller].body, self.nodes[caller]):
            return None
        candidates = [vid for vid in self.by_path_name[(path, symbol)] if self.nodes[vid] in self.trees[path].body]
        if len(candidates) != 1:
            return None
        vid = candidates[0]
        node = self.nodes[vid]
        if node.decorator_list or not isinstance(node, ast.FunctionDef):
            return None
        other = [s for s in self.trees[path].body if s is not node]
        return None if symbol in local_symbols(other) else vid

    def state_relations(self, before, after, first, second):
        first_type = before["type"]
        field_match = FIELD.search(after["actual"])
        exception = getattr(builtins, first_type, None) if first_type else None
        if not isinstance(exception, type) or not issubclass(exception, Exception) or after["type"] != "AttributeError" or field_match is None:
            return []
        field = field_match[1]
        relations = []
        for _, reader, read_node, read_point, basis, _ in second:
            if basis != "exact_stack_source":
                continue
            value = getattr(read_node, "value", None)
            if not isinstance(value, ast.Attribute) or not isinstance(value.value, ast.Name) or value.attr != field:
                continue
            receiver = value.value.id
            if first_type in local_symbols(self.nodes[reader].body, self.nodes[reader]) | local_symbols(
                    self.trees[read_point["path"]].body):
                continue
            for node in own_nodes(self.nodes[reader].body):
                if not isinstance(node, ast.Try) or node.finalbody or not node.handlers:
                    continue
                handler = node.handlers[0]
                if handler.name or dotted(handler.type) != first_type or handler.body[0] is not read_node:
                    continue
                for _, writer, fail_node, fail_point, _, _ in first:
                    if raise_signature(fail_node) != (first_type, norm(before["actual"])):
                        continue
                    if first_type in local_symbols(self.nodes[writer].body, self.nodes[writer]):
                        continue
                    write = None
                    call_point = None
                    if writer == reader:
                        write = deleted_before(node.body, fail_node, receiver, field)
                    elif len(node.body) == 1 and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Call):
                        call = node.body[0].value
                        if self.direct_callee(reader, call) != writer or call.keywords or any(isinstance(a, ast.Starred) for a in call.args):
                            continue
                        function = self.nodes[writer]
                        parameters = [*function.args.posonlyargs, *function.args.args]
                        for arg, param in zip(call.args, parameters):
                            if isinstance(arg, ast.Name) and arg.id == receiver:
                                write = deleted_before(function.body, fail_node, param.arg, field, strict_prefix=True)
                                if write is not None:
                                    call_point = self.point(reader, node.body[0])
                                    break
                    if write is not None:
                        relations.append({"kind": "caught_field_deletion", "choose": writer, "field": field,
                                          "receiver": receiver, "write": self.point(writer, write), "failure": fail_point,
                                          "read": read_point, "handler": self.point(reader, node, handler.lineno),
                                          "call": call_point})
        return relations


def local_symbols(nodes, fn=None):
    names = set()
    if fn:
        names.update(n.arg for n in ast.iter_child_nodes(fn.args) if isinstance(n, ast.arg))
    for node in own_nodes(nodes):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
    return names


def deleted_before(body, fail, receiver, field, strict_prefix=False):
    if fail not in body:
        return None
    preceding = [n for n in body[:body.index(fail)] if not isinstance(n, ast.Pass)]
    if strict_prefix:
        preceding = [n for n in preceding if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
                    and isinstance(n.value.value, str))]
    if not preceding or (strict_prefix and len(preceding) != 1):
        return None
    deletion = preceding[-1]
    if not isinstance(deletion, ast.Delete) or len(deletion.targets) != 1:
        return None
    target = deletion.targets[0]
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == receiver and target.attr == field:
        return deletion
    return None


def choose(located, relations):
    original = [e[0][1] for e in located.values() if e]
    by_pair = defaultdict(list)
    for proof in relations:
        by_pair[tuple(proof["observations"])].append(proof)
    owners = defaultdict(set)
    for pair, proofs in by_pair.items():
        for obs in pair:
            owners[obs].update(proof["choose"] for proof in proofs)
    covered, joint = set(), []
    for pair, proofs in by_pair.items():
        if all(len(owners[o]) == 1 for o in pair):
            joint.append(proofs[0]["choose"])
            covered.update(pair)
    rest = [e[0][1] for obs, e in located.items() if e and obs not in covered]
    return list(dict.fromkeys(original))[:K], list(dict.fromkeys(joint + rest))[:K], sorted(covered)


def verify_samples(iid, s):
    if iid not in SAMPLES:
        return None
    if iid.startswith("matplotlib"):
        statements = ("line.__class__ = Line3D", "line.set_3d_properties(zs, zdir)",
                      "art3d.line_2d_to_3d(line, zs=zs, zdir=zdir)", "xs3d, ys3d, zs3d = self._verts3d",
                      "self.add_line(line)", "self._children.append(line)")
        points = [{"path": path, "line": i, "source": line.strip()} for path, ls in s.lines.items()
                  if "/mplot3d/" in path or path.endswith(("axes/_base.py", "axes/_axes.py"))
                  for i, line in enumerate(ls, 1) if line.strip() in statements or
                  "/mplot3d/" in path and ("np.broadcast_to(zs" in line or
                      line.strip().startswith(("self._verts3d = juggle_axes", "lines = super().plot")))]
        return {"status": "unknown", "source": points,
                "unknown": ["first_runtime_site_without_stack", "same_artist_across_issue_observations_unbound"]}
    statements = ("schema_editor.alter_db_table(", "def _remake_table(", "def alter_db_table(")
    points = [{"path": path, "line": i, "source": line.strip()} for path, ls in s.lines.items()
              if path.endswith(("migrations/operations/models.py", "sqlite3/schema.py", "base/schema.py"))
              for i, line in enumerate(ls, 1) if line.strip().startswith(statements)]
    return {"status": "unknown", "source": points,
            "unknown": ["postgresql_implementation_outside_window", "both_backend_paths_unbound"]}


def localize(iid, task, world, files, frozen):
    records = frozen["observations"]
    s = Source(task, world.content, files)
    located = {obs["id"]: s.evidence(obs) for obs in records}
    sequence = {(link["first"], link["second"]): link for link in frozen["sequence"]}
    proof, unknown = [], []
    for left, right in combinations(records, 2):
        pair = (left["id"], right["id"])
        ea, eb = (located[x] for x in pair)
        stated_sequence = sequence.get(pair)
        support = s.state_relations(left, right, ea, eb) if stated_sequence else s.decisions(ea, eb)
        proof.extend({"observations": list(pair), **record} for record in support)
        if not support:
            reason = ("unbound_observation" if not ea or not eb else
                      "same_object_write_read_unverified" if stated_sequence else "same_decision_unverified")
            unknown.append({"observations": list(pair), "reason": reason})
    pre_a, pre_b, coupled = choose(located, proof)
    evidence = {str(obs): [{"strength": p, **point, "basis": kind, "issue_line": issue_line}
                           for p, _, _, point, kind, issue_line in entries] for obs, entries in located.items()}
    return {"iid": iid, "keys": {str(vid): [p, m["qname"]] for vid, (p, m) in s.members.items()},
            "observation_count": len(records), "evidence": evidence, "relations": proof,
            "joint_observations": coupled, "prefill": {"A": pre_a, "B": pre_b},
            "unknown_observations": [obs for obs, entries in located.items() if not entries], "unknown_pairs": unknown,
            "sample_check": verify_samples(iid, s)}


def progress(stage, index, total, iid, started):
    rss = memguard.check(S140.S.RSS_LIMIT, iid)
    if index == 1 or index % 16 == 0 or index == total:
        print(f"{stage} {index}/{total} {iid} rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
              f"elapsed={time.monotonic() - started:.0f}s", flush=True)
    return rss


def text_hash(path):
    return S146.sha(path.read_text(encoding="utf-8"))


def indexed(path):
    records = S142.rows(path)
    lookup = {r["iid"]: r for r in records}
    assert len(records) == len(lookup)
    return lookup


def clean_stage(path, ids):
    done = indexed(path)
    assert set(done) <= set(ids)
    return done


def observe(ids, issues, out):
    path = out / "observations" / "rows.jsonl"
    done = clean_stage(path, ids)
    for iid in ids:
        row = observations(iid, issues[iid])
        row = json.loads(S142.dump(row))
        if iid in done:
            assert row == done[iid]
        else:
            S140.append(path, row)
    done = indexed(path)
    assert set(done) == set(ids)
    manifest = {"tasks": len(done), "rows_sha256": text_hash(path), "model_calls": 0,
                "multi": sum(len(r["observations"]) > 1 for r in done.values()),
                "any": sum(bool(r["observations"]) for r in done.values()),
                "sequence": sum(bool(r["sequence"]) for r in done.values())}
    freeze_file(path.with_name("freeze.json"), manifest)
    print(S142.dump(manifest), flush=True)
    return done


def select(ids, prior, issues, frozen, out):
    nav = {r["iid"]: {"n_func": r["n_func"], "budget": r["per_func_tok"], "kept": [1]}
           for r in jsonl(HISTORY / "rows.jsonl")}
    hashes = {r["iid"]: r["prompt_sha256"] for r in jsonl(HISTORY / "requests.jsonl")
              if r["stage"] == "A" and r["status"] == "ok"}
    assert set(nav) == set(hashes) == set(ids)
    path = out / "selection" / "rows.jsonl"
    done = clean_stage(path, ids)
    started = time.monotonic()
    peak = memguard.rss_mb()
    for i, iid in enumerate(ids, 1):
        if iid in done:
            continue
        world = None
        try:
            issue = issues[iid]
            terms = S140.P0.tokenize_text(issue)
            world = S140.P1.P1World(iid, query_mode="single")
            task = S146.task_for_holdout(iid, world, nav[iid], hashes[iid], prior[iid], terms, issue)
            files = list(dict.fromkeys(prior[iid]["s1_10"] + prior[iid]["extra"]))
            row = localize(iid, task, world, files, frozen[iid])
            row["source_prompt_sha256"] = task["source_prompt_hash"]
            row["snapshot_id"] = world.snapshot_id
            S140.append(path, row)
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        peak = max(peak, progress("selection", i, len(ids), iid, started))
    assert set(indexed(path)) == set(ids)
    freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": text_hash(path)})
    print(f"selection elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)


def final_lists(ids, out):
    selection = out / "selection" / "rows.jsonl"
    assert json.loads(selection.with_name("freeze.json").read_text(encoding="utf-8"))["rows_sha256"] == text_hash(selection)
    evidence = indexed(selection)
    fallback = {r["iid"]: r["arms"]["A"]["picks"] for r in jsonl(HISTORY / "rows.jsonl")}
    assert set(fallback) == set(evidence) == set(ids)
    path = out / "final" / "rows.jsonl"
    done = clean_stage(path, ids)
    for iid in ids:
        row = evidence[iid]
        lookup = {int(p): tuple(key) for p, key in row["keys"].items()}
        assert len(fallback[iid]) == K and all(v in lookup for v in fallback[iid])

        def fill(ranked):
            seen, predictions, prefill = set(), [], []
            for vid in [*ranked, *fallback[iid]]:
                name = lookup[vid]
                if name in seen or len(predictions) == K:
                    continue
                predictions.append(vid)
                if vid in ranked:
                    prefill.append(vid)
                seen.add(name)
            return {"before_fill": prefill, "final": predictions}

        result = {"iid": iid, "arms": {arm: fill(r) for arm, r in row["prefill"].items()},
                  "fallback": fallback[iid]}
        if iid in done:
            assert result == done[iid]
        else:
            S140.append(path, result)
    freeze_file(path.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": text_hash(path)})


def score(ids, out):
    path = out / "final" / "rows.jsonl"
    assert json.loads(path.with_name("freeze.json").read_text(encoding="utf-8"))["rows_sha256"] == text_hash(path)
    predictions = indexed(path)
    evidence = indexed(out / "selection" / "rows.jsonl")
    assert set(predictions) == set(evidence) == set(ids)
    labels = S140.S.E.load_gold(set(ids))
    records = []
    for iid in ids:
        ev = evidence[iid]
        result = predictions[iid]
        keys = {int(i): tuple(key) for i, key in ev["keys"].items()}
        gold = set(labels[iid]["targets"])
        window = gold & set(keys.values())
        before, final = ({arm: [keys[vid] for vid in variant[field]] for arm, variant in result["arms"].items()}
                         for field in ("before_fill", "final"))
        a, b = (set(final[arm]) & window for arm in ("A", "B"))
        gain, loss = b - a, a - b
        records.append({"iid": iid, "sample_only": iid in SAMPLES, "observation_count": ev["observation_count"],
                        "bound_observations": sum(bool(v) for v in ev["evidence"].values()),
                        "verified_relations": len(ev["relations"]), "joint_observations": ev["joint_observations"],
                        "target_count_full": len(gold), "targets_window": sorted(window), "prefill": before,
                        "final": final, "prefill_changed": set(before["A"]) != set(before["B"]),
                        "final_changed": set(final["A"]) != set(final["B"]), "A_hits": sorted(a), "B_hits": sorted(b),
                        "B_gained": sorted(gain), "B_lost": sorted(loss),
                        "B_gained_via_fill": sorted(gain - set(before["B"])),
                        "B_lost_via_A_fill": sorted(loss - set(before["A"])),
                        "A_full_success": bool(gold) and gold <= a, "B_full_success": bool(gold) and gold <= b})

    def aggregate(rows):
        win = sum(len(r["targets_window"]) for r in rows)
        multi = [r for r in rows if len(r["targets_window"]) > 1]
        multi_all = [r for r in rows if r["target_count_full"] > 1]
        return {"tasks": len(rows), "multi_observation": sum(r["observation_count"] > 1 for r in rows),
                "has_bound_observation": sum(bool(r["bound_observations"]) for r in rows),
                "multiple_bound": sum(r["bound_observations"] > 1 for r in rows),
                "verified_relation_tasks": sum(bool(r["verified_relations"]) for r in rows),
                "used_relation_tasks": sum(bool(r["joint_observations"]) for r in rows),
                "prefill_changed_tasks": sum(r["prefill_changed"] for r in rows),
                "final_changed_tasks": sum(r["final_changed"] for r in rows),
                "prefill_order_only": sum(r["prefill"]["A"] != r["prefill"]["B"] and not r["prefill_changed"] for r in rows),
                "gained": sum(len(r["B_gained"]) for r in rows), "lost": sum(len(r["B_lost"]) for r in rows),
                "gained_via_fill": sum(len(r["B_gained_via_fill"]) for r in rows),
                "lost_via_fill": sum(len(r["B_lost_via_A_fill"]) for r in rows), "gold_window": win,
                "hits": {arm: sum(len(r[f"{arm}_hits"]) for r in rows) for arm in ("A", "B")},
                "multi_window_tasks": len(multi),
                "multi_window_complete": {arm: sum(len(r[f"{arm}_hits"]) == len(r["targets_window"]) for r in multi)
                                          for arm in ("A", "B")},
                "multi_all_tasks": len(multi_all),
                "multi_all_complete": {arm: sum(r[f"{arm}_full_success"] for r in multi_all) for arm in ("A", "B")}}

    result = {"experiment": EXPERIMENT, "model_calls": 0, "all": aggregate(records),
              "excluding_samples": aggregate([r for r in records if not r["sample_only"]]),
              "samples": {iid: {"check": evidence[iid]["sample_check"],
                                "row": next(r for r in records if r["iid"] == iid)} for iid in sorted(SAMPLES)}}
    (out / "rows.jsonl").write_text("".join(S142.dump(r) + "\n" for r in records), encoding="utf-8")
    S143.write_json(out / "summary.json", result)
    print(S142.dump({k: v for k, v in result.items() if k != "samples"}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--stage", choices=("observe", "select", "score", "all"), default="all")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    prior = {r["iid"]: {k: r[k] for k in ("s1_10", "extra")} for r in jsonl(S127.SOURCE)}
    ids = sorted(prior)
    assert len(ids) == 299 and SAMPLES <= set(ids)
    tracked = (Path(__file__).resolve(), DEFINITION, *(ROOT / p for p in S146.DEPENDENCIES))
    freeze_file(out / "rules.json", {"ids": ids, "samples": sorted(SAMPLES), "model_calls": 0,
                                     "rules_sha256": {p.relative_to(ROOT).as_posix(): text_hash(p) for p in tracked}})
    if args.stage != "score":
        issues = load_issues(ids)
        frozen = observe(ids, issues, out)
        if args.stage == "observe":
            return
        select(ids, prior, issues, frozen, out)
        final_lists(ids, out)
    if args.stage in ("score", "all"):
        score(ids, out)


if __name__ == "__main__":
    main()
