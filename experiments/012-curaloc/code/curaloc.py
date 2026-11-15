"""CuraLoc v2 source graph and three text stages, without behavioral summaries."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from importlib.util import resolve_name
import json
from pathlib import PurePosixPath

from pool import _is_test_path


F, T, L = 10, 3, 60
PERSPECTIVES = ("ownership", "execution", "enforcement")
ACTIONS = ("follow_calls", "follow_called_by", "expand_local", "check_override")
ROLES = (
    "entry_point", "dispatcher", "behavior_definer", "invariant_enforcer",
    "state_provider", "concrete_owner", "base_contract", "companion",
)


class InvalidOutput(ValueError):
    pass


@dataclass(frozen=True)
class Symbol:
    sid: int
    path: str
    name: str
    kind: str
    signature: str
    start: int
    end: int
    owner: int | None


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = dotted(node.value)
        return f"{parent}.{node.attr}" if parent else None
    if isinstance(node, ast.Subscript):
        return dotted(node.value)
    return None


def call_names(node):
    pending = deque(node.body)
    while pending:
        child = pending.popleft()
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(child, ast.Call) and (name := dotted(child.func)):
            yield name
        pending.extend(ast.iter_child_nodes(child))


class Repository:
    def __init__(self, connection, snapshot, repo, commit):
        identity = connection.execute(
            "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snapshot,)
        ).fetchone()
        if identity != (repo, commit):
            raise ValueError(f"Snapshot identity mismatch: {snapshot}")
        self.source = {}
        for path, payload in connection.execute(
            "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f USING(file_version_id) "
            "WHERE m.snapshot_id=? AND f.status='materialized_searchable' ORDER BY m.path",
            (snapshot,),
        ):
            if path.endswith(".py"):
                content = json.loads(payload).get("content")
                if isinstance(content, str):
                    self.source[path] = content
        if not self.source:
            raise ValueError(f"No Python sources: {snapshot}")

        self.symbols = {}
        self.by_file = defaultdict(list)
        self.lookup = defaultdict(list)
        self.qualified = defaultdict(set)
        self.methods = defaultdict(list)
        self.raw_calls = {}
        self.raw_bases = {}
        self.file_imports = defaultdict(set)
        self.skipped = []
        modules = defaultdict(set)
        for path in self.source:
            module = self.module(path)
            parts = module.split(".")
            for cut in range(len(parts) - 1):
                modules[".".join(parts[cut:])].add(path)
            modules[module].add(path)
        for path, text in self.source.items():
            try:
                tree = ast.parse(text, filename=path)
            except SyntaxError:
                self.skipped.append(path)
                continue
            self.add_symbols(path, tree.body)
            package = self.module(path).rsplit(".", 1)[0] if "/" in path else ""
            if path.endswith("/__init__.py"):
                package = self.module(path)
            for node in ast.walk(tree):
                for name in self.import_names(node, package):
                    targets = modules.get(name, set()) - {path}
                    if len(targets) == 1:
                        target = next(iter(targets))
                        self.file_imports[path].add(target)
                        self.file_imports[target].add(path)

        self.calls = defaultdict(set)
        self.called_by = defaultdict(set)
        self.bases = defaultdict(set)
        self.derived = defaultdict(set)
        self.overrides = defaultdict(set)
        self.overridden_by = defaultdict(set)
        for sid, names in self.raw_calls.items():
            for name in names:
                target = self.resolve(self.symbols[sid], name)
                if target is not None and target != sid:
                    self.calls[sid].add(target)
                    self.called_by[target].add(sid)
        for sid, names in self.raw_bases.items():
            for name in names:
                base = self.resolve(self.symbols[sid], name)
                if base is not None and base in self.raw_bases and base != sid:
                    self.bases[sid].add(base)
                    self.derived[base].add(sid)
        for cls, methods in self.methods.items():
            inherited = set()
            pending = deque(sorted(self.bases[cls]))
            while pending:
                base = pending.popleft()
                if base not in inherited and base != cls:
                    inherited.add(base)
                    pending.extend(sorted(self.bases[base]))
            for sid in methods:
                tail = self.symbols[sid].name.rsplit(".", 1)[-1]
                for base in inherited:
                    target = self.symbols[base]
                    matches = self.lookup[target.path, f"{target.name}.{tail}"]
                    if len(matches) == 1:
                        self.overrides[sid].add(matches[0])
                        self.overridden_by[matches[0]].add(sid)

    @staticmethod
    def module(path):
        if path.endswith("/__init__.py"):
            return path.removesuffix("/__init__.py").replace("/", ".")
        return path.removesuffix(".py").replace("/", ".")

    @staticmethod
    def import_names(node, package):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except ImportError:
                    return
            for alias in node.names:
                yield f"{module}.{alias.name}" if module else alias.name
            if module:
                yield module

    def add_symbols(self, path, body, parent=None):
        for node in body:
            if isinstance(node, ast.ClassDef):
                sid = self.add_symbol(path, node, node.name, "class", "", parent)
                self.raw_bases[sid] = tuple(filter(None, (dotted(base) for base in node.bases)))
                self.add_symbols(path, node.body, sid)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                method = parent is not None and self.symbols[parent].kind == "class"
                args = f"({ast.unparse(node.args)})"
                if node.returns is not None:
                    args += f" -> {ast.unparse(node.returns)}"
                kind = "method" if method else "function"
                sid = self.add_symbol(path, node, node.name, kind, args, parent)
                self.raw_calls[sid] = tuple(dict.fromkeys(call_names(node)))
                if method:
                    self.methods[parent].append(sid)
                self.add_symbols(path, node.body, sid)
            elif parent is None and isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for name in targets:
                    if isinstance(name, ast.Name) and not self.lookup[path, name.id]:
                        self.add_symbol(path, node, name.id, "variable", "", None)

    def add_symbol(self, path, node, name, kind, signature, parent):
        sid = len(self.symbols) + 1
        qname = name if parent is None else f"{self.symbols[parent].name}.{name}"
        self.symbols[sid] = Symbol(sid, path, qname, kind, signature, node.lineno, node.end_lineno, parent)
        self.by_file[path].append(sid)
        self.lookup[path, qname].append(sid)
        module = self.module(path)
        parts = module.split(".")
        for cut in range(len(parts)):
            self.qualified[f"{'.'.join(parts[cut:])}.{qname}"].add(sid)
        return sid

    def resolve(self, symbol, name):
        if name.startswith("self.") and symbol.kind == "method":
            cls = self.symbols[symbol.owner]
            name = f"{cls.name}.{name.removeprefix('self.')}"
        local = self.lookup.get((symbol.path, name), [])
        if len(local) == 1:
            return local[0]
        if local or "." not in name:
            return None
        matches = self.qualified.get(name, set())
        return next(iter(matches)) if len(matches) == 1 else None

    def views(self):
        for methods in (False, True):
            lines = []
            for path in self.source:
                names = []
                if not _is_test_path(path):
                    names = [self.symbols[sid].name for sid in self.by_file[path]
                             if (self.symbols[sid].owner is None and self.symbols[sid].kind in ("class", "function"))
                             or (methods and self.symbols[sid].kind == "method")]
                lines.append(f"{path}  {' '.join(names)}" if names else path)
            yield "\n".join(lines)

    def file_neighbors(self, path):
        scores = dict.fromkeys(self.file_imports[path], 2)
        linked_calls, linked_inheritance = set(), set()
        for sid in self.by_file[path]:
            linked_calls.update(self.symbols[near].path for near in self.calls[sid] | self.called_by[sid])
            linked_inheritance.update(self.symbols[near].path for near in self.bases[sid] | self.derived[sid])
        supported_twice = {p for p in set(scores) | linked_calls | linked_inheritance
                           if sum((p in scores, p in linked_calls, p in linked_inheritance)) > 1}
        for near in linked_calls | linked_inheritance:
            scores[near] = scores.get(near, 0) + (near in linked_calls) + 3 * (near in linked_inheritance)
        scores.pop(path, None)
        return sorted(scores, key=lambda near: (-(scores[near] + (near in supported_twice)), near))

    def admit(self, paths):
        top = set(paths[:T])
        admitted = []
        for path in paths[:F]:
            all_symbols = path in top or bool(self.file_imports[path] & top)
            for sid in self.by_file[path]:
                if all_symbols or any(self.symbols[near].path in top for near in self.connected(sid)):
                    admitted.append(sid)
        return admitted

    def connected(self, sid):
        owner = self.symbols[sid].owner
        inherited = self.bases[sid] | self.derived[sid]
        if owner is not None:
            inherited |= self.bases[owner] | self.derived[owner]
        return self.calls[sid] | self.called_by[sid] | self.overrides[sid] | self.overridden_by[sid] | inherited

    def degree(self, sid):
        return len(self.calls[sid] | self.called_by[sid] | self.overrides[sid] | self.overridden_by[sid])

    def graph_role(self, sid, hub_cutoff):
        calls, callers = self.calls[sid], self.called_by[sid]
        path = self.symbols[sid].path
        if self.overrides[sid]:
            return "overrider"
        if self.overridden_by[sid]:
            return "definer"
        distinct = {self.symbols[x].path for x in calls}
        classes = {self.symbols[x].owner for x in calls if self.symbols[x].owner is not None}
        if len(calls) >= 3 and len(distinct) + len(classes) >= 2:
            return "dispatcher"
        if callers and all(self.symbols[x].path != path for x in callers):
            return "entry"
        if self.degree(sid) >= hub_cutoff or self.degree(sid) >= 8:
            return "hub"
        return "leaf" if callers and not calls else "executor"

    def source_window(self, sid):
        sym = self.symbols[sid]
        lines = self.source[sym.path].splitlines()
        start = max(0, sym.start - 4)
        end = min(len(lines), sym.end + 3, start + L)
        block = "\n".join(lines[start:end])
        if sym.kind == "method":
            owner = self.symbols[sym.owner]
            first_method = min(self.symbols[x].start for x in self.methods[sym.owner])
            header_end = min(owner.start + 19, first_method - 1, start)
            if header_end >= owner.start:
                block = "\n".join(lines[owner.start - 1:header_end]) + "\n[… class context …]\n" + block
        return block + ("\n[… source truncated …]" if end < sym.end else "")


def json_object(text):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.split("\n", 1)[-1].removesuffix("```").strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidOutput("Expected one JSON object") from exc
    if not isinstance(value, dict):
        raise InvalidOutput("Expected one JSON object")
    return value


def array(value):
    return value if isinstance(value, list) else []


def probability(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.0, min(1.0, value))
    return None


def file_prompt(issue, view):
    return (
        "Find files likely to need edits for the issue. Use three independent perspectives: "
        "ownership (defines behavior), execution (runs on the affected path), and enforcement (implements the needed constraint). "
        "For each, give 6 to 10 paths from the inventory with one brief reason and consumer probability "
        "from 0 (defines shared behavior) to 1 (uses shared behavior). Return JSON only, for example "
        '{"ownership":[{"path":"pkg/file.py","consumer":0.2,"reason":"one reason"}],"execution":[],"enforcement":[]}.\n\n'
        f"Issue:\n{issue}\n\nRepository inventory:\n{view}"
    )


def grouped_paths(paths):
    directories = defaultdict(list)
    for path in paths:
        directory, _, name = path.rpartition("/")
        directories[directory].append(name)
    return (
        "Each inventory line lists a directory and its filenames. "
        "Return full paths by joining each directory and filename. '.' denotes the repository root.\n"
        + "\n".join(f"{directory or '.'}: {' '.join(names)}" for directory, names in directories.items())
    )


def ranked_files(repo, parsed):
    evidence = {}
    for perspective in PERSPECTIVES:
        seen = set()
        for vote in array(parsed.get(perspective)):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path in repo.source and path not in seen:
                seen.add(path)
                evidence.setdefault(path, []).append({"perspective": perspective,
                    "consumer": probability(vote.get("consumer")), "reason": str(vote.get("reason", ""))})
    paths = sorted(evidence, key=lambda path: -len(evidence[path]))[:15]
    if not paths:
        raise InvalidOutput("No valid repository paths in stage 1")
    expanded = 0
    for seed in list(paths):
        added = 0
        for path in repo.file_neighbors(seed):
            if len(paths) >= F or expanded >= 8 or added >= 2:
                break
            if path not in paths:
                paths.append(path)
                added += 1
                expanded += 1
    return paths, evidence


def plan_prompt(issue, repo, paths, evidence, admitted, fits=None):
    allowed = set(admitted)
    capsules = []
    for rank, path in enumerate(paths[:F], 1):
        votes = evidence.get(path, [])
        sids = [sid for sid in repo.by_file[path] if sid in allowed]
        if not sids:
            continue
        degrees = sorted(repo.degree(sid) for sid in sids)
        cutoff = degrees[int(0.9 * len(degrees))] if len(degrees) >= 5 else 8
        heading = f"File {rank} {path} ({'top' if rank <= T else 'context'}) " + dump(votes)
        signatures = []
        for sid in sids:
            sym = repo.symbols[sid]
            related = {"call": repo.calls[sid], "caller": repo.called_by[sid],
                       "inherit": repo.bases[sid] | repo.derived[sid],
                       "override": repo.overrides[sid] | repo.overridden_by[sid]}
            links = " ".join(f"{label}={ids}" for label, edges in related.items()
                             if (ids := sorted(edges & allowed)[:5]))
            signatures.append(f"{sid} {sym.kind} {sym.name}{sym.signature} "
                              f"{repo.graph_role(sid, cutoff)} d={repo.degree(sid)} {links}")
        capsules.append((heading, signatures))
    header = (
        "Plan a single batch of source inspection for the issue. Prefer symbols responsible for the behavior "
        "or contract that needs to change rather than the symptom. Give relevant assessments with a score from 0 to 1, "
        "a short reason and a role from " + ", ".join(ROLES) + ". Give 5 to 8 ordered starting symbol IDs and "
        "one investigation direction per ID: follow_calls (callees), follow_called_by (callers), "
        "expand_local (same-class methods), check_override (base/overriding implementations). "
        "Give 2 to 4 causal hypotheses. Select only available IDs. Return JSON only in this shape: "
        '{"assessments":[{"sid":42,"score":0.9,"role":"behavior_definer","reason":"..."}],'
        '"starts":[{"sid":42,"action":"follow_calls","hypothesis":"..."}],"hypotheses":["..."]}.\n\n'
        f"Issue:\n{issue}\n\nSymbol inventory:\n"
    )
    prompt = header + "\n".join("\n".join([heading, *signatures]) for heading, signatures in capsules)
    if fits is None or fits(prompt):
        return prompt

    # Retain a prefix of each file's signatures and distribute space across files.
    lo, hi = 0, max(len(signatures) for _, signatures in capsules)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = header + "\n".join("\n".join([heading, *signatures[:mid]])
                                      for heading, signatures in capsules)
        if fits(candidate):
            lo = mid
            prompt = candidate
        else:
            hi = mid - 1
    return prompt


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def evidence_order(repo, route, admitted):
    allowed = set(admitted)
    assessments = {}
    for row in array(route.get("assessments")):
        if isinstance(row, dict) and type(row.get("sid")) is int and row["sid"] in allowed:
            role = row.get("role")
            assessments[row["sid"]] = {"score": probability(row.get("score")) or 0.0,
                "role": role if role in ROLES else "", "reason": str(row.get("reason", ""))}
    starts = {}
    for row in array(route.get("starts")):
        if (isinstance(row, dict) and type(row.get("sid")) is int and row["sid"] in allowed
                and row.get("action") in ACTIONS):
            starts.setdefault(row["sid"], (row["action"], str(row.get("hypothesis", ""))))
    if not starts:
        raise InvalidOutput("No valid starting symbols in stage 2")

    groups = []
    for sid, (action, _) in starts.items():
        if action == "expand_local":
            repo_sym = repo.symbols[sid]
            connected = repo.connected(sid)
            choices = set(repo.methods.get(repo_sym.owner, [])) & allowed - {sid}
            neighbors = sorted(choices, key=lambda x: (x not in assessments,
                -assessments.get(x, {}).get("score", 0), x not in connected, repo.symbols[x].start, x))
        else:
            choices = {"follow_calls": repo.calls[sid], "follow_called_by": repo.called_by[sid],
                       "check_override": repo.overrides[sid] | repo.overridden_by[sid]}[action]
            neighbors = sorted(choices & allowed - {sid})
        groups.append(iter(neighbors))
    queue = deque(groups)
    ordered = dict.fromkeys(starts)
    while queue:
        group = queue.popleft()
        neighbor = next(group, None)
        if neighbor is not None:
            ordered[neighbor] = None
            queue.append(group)
    return list(ordered), starts, assessments


def final_prompt(issue, repo, route, evidence, starts, assessments, fits):
    hypotheses = [value for value in array(route.get("hypotheses")) if isinstance(value, str)]
    header = (
        "Rank up to ten source symbols likely to need edits to resolve the issue. Weigh the code evidence "
        "against the hypotheses. Return one JSON object with an ordered list of distinct symbol IDs, "
        'for example {"ranking":[42,17]}. Use only IDs with source blocks below.\n\n'
        f"Issue:\n{issue}\n\nHypotheses:\n" + dump(hypotheses) + "\n\nSource evidence:"
    )
    shown = []
    for sid in evidence:
        sym = repo.symbols[sid]
        notes = {**assessments.get(sid, {})}
        if sid in starts:
            notes["starting_hypothesis"] = starts[sid][1]
        block = (f"\n\nSID {sid} {sym.path}:{sym.name} at line {sym.start} "
                 f"({'assessed' if notes else 'adjacent'}) {dump(notes)}\n{repo.source_window(sid)}")
        if not fits(header + block):
            break
        header += block
        shown.append(sid)
    if not shown:
        raise InvalidOutput("No complete evidence block fits the runtime context")
    return header, shown


def rank_results(parsed, shown):
    allowed = set(shown)
    ranking = list(dict.fromkeys(x for x in array(parsed.get("ranking"))
                                 if type(x) is int and x in allowed))[:10]
    if not ranking:
        raise InvalidOutput("No valid evidence IDs in stage 3")
    return ranking
