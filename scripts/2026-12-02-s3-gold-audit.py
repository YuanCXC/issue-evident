"""Attribute exact patch edits to functions in frozen pre-fix snapshots."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sqlite3
import time
import warnings
from collections import Counter
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s156", ROOT / "scripts/2026-12-01-s3-missing-transfer.py")
S156 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S156)
S153, S146, S140 = S156.S153, S156.S146, S156.S140
memguard = S156.memguard
EXPERIMENT = "159-s3-gold-audit"
CHECKS = {
    "django__django-11999": {("django/db/models/fields/__init__.py", "Field.contribute_to_class")},
    "django__django-13710": {("django/contrib/admin/options.py", "InlineModelAdmin.__init__")},
    "django__django-13158": {("django/db/models/sql/query.py", "Query.clone"), ("django/db/models/sql/query.py", "Query.set_empty")},
    "django__django-15213": set(),
}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def path_value(text):
    path = text.split("\t", 1)[0]
    if path == "/dev/null":
        return None
    if path.startswith('"'):
        parsed = ast.literal_eval(path)
        try:
            path = parsed.encode("latin-1").decode("utf-8")
        except UnicodeError:
            path = parsed
    return path[2:] if path.startswith(("a/", "b/")) else path


def sections(patch):
    for block in re.split(r"(?m)(?=^diff --git )", patch):
        if not block.strip():
            continue
        lines = block.split("\n")
        first_hunk = next((i for i, s in enumerate(lines) if HUNK.match(s)), len(lines))
        headers = lines[:first_hunk]
        old = [path_value(s[4:]) for s in headers if s.startswith("--- ")]
        new = [path_value(s[4:]) for s in headers if s.startswith("+++ ")]
        if not old or not new:
            match = re.fullmatch(r"diff --git a/(.*?) b/(.*)", lines[0])
            if not match:
                yield None, None, lines[0], []
                continue
            old, new = [[group] for group in match.groups()]
        yield old[0], new[0], lines[0], lines[first_hunk:]


def align(source, diff):
    """Validate hunk coordinates and old text while building the post-patch coordinate map."""
    before = source.split("\n") if source else []
    if before and before[-1] == "":
        before.pop()
    before = [line.removesuffix("\r") for line in before]
    after, same, edits, translations = [], {}, [], []
    old_cursor = index = patch_delta = 0
    while index < len(diff):
        header = HUNK.match(diff[index])
        if not header:
            if not diff[index].strip():
                index += 1
                continue
            raise ValueError(f"unexpected patch body line {index+1}")
        i, old_n, j, new_n = [int(x) if x is not None else 1 for x in header.groups()]
        nominal = i - bool(old_n)
        if nominal + patch_delta != j - bool(new_n):
            raise ValueError(f"new hunk coordinate {j} inconsistent with preceding hunks")
        patch_delta += new_n - old_n
        read = written = 0
        operations = []
        index += 1
        while read < old_n or written < new_n:
            if index >= len(diff):
                raise ValueError(f"truncated hunk {i}/{j}")
            row = diff[index]
            index += 1
            if row.startswith("\\ No newline at end of file"):
                continue
            if not row or row[0] not in " +-":
                raise ValueError(f"invalid diff prefix at hunk {i}/{j}")
            sign, text = row[0], row[1:].removesuffix("\r")
            operations.append((sign, text))
            read += sign in " -"
            written += sign in " +"
        if (read, written) != (old_n, new_n):
            raise ValueError(f"hunk line counts do not match {i}/{j}")
        expected = [text for sign, text in operations if sign in " -"]
        start = nominal
        if not old_cursor <= start <= len(before) or before[start:start+old_n] != expected:
            matches = [n for n in range(old_cursor, len(before)-len(expected)+1)
                       if expected and before[n] == expected[0] and before[n:n+len(expected)] == expected]
            if len(matches) != 1:
                raise ValueError(f"old hunk {i}/{j}: {len(matches)} exact relocated matches")
            start = matches[0]
        if start != nominal:
            translations.append({"header": [i, j], "snapshot_old_start": start + bool(old_n), "offset": start-nominal})
        while old_cursor < start:
            after.append(before[old_cursor])
            old_cursor += 1
            same[len(after)] = old_cursor
        for sign, text in operations:
            if sign in " -":
                old_cursor += 1
            if sign in " +":
                after.append(text)
            if sign == " ":
                same[len(after)] = old_cursor
            else:
                edits.append({"side": "old" if sign == "-" else "new",
                              "line": old_cursor if sign == "-" else len(after),
                              "text": text, "hunk": [i, j]})
        if index < len(diff) and diff[index].startswith("\\ No newline at end of file"):
            index += 1
    for line in before[old_cursor:]:
        after.append(line)
        old_cursor += 1
        same[len(after)] = old_cursor
    return "\n".join(after), same, edits, translations


def scopes(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        return None, f"{type(exc).__name__} at {getattr(exc, 'lineno', None)}"
    result = []

    def visit(node, context):
        if isinstance(node, SCOPES):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            context = (*context, (kind, node.name))
            start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            result.append({"kind": kind, "identity": context, "start": start,
                           "definition": node.lineno, "end": node.end_lineno})
        for child in ast.iter_child_nodes(node):
            visit(child, context)

    visit(tree, ())
    return result, None


def owner(items, line):
    if items is None:
        return None
    matches = [s for s in items if s["start"] <= line <= s["end"]]
    return max(matches, key=lambda s: (len(s["identity"]), s["start"], -s["end"])) if matches else None


def catalog_identity(scope, units):
    if scope["kind"] != "function":
        return None
    for start in dict.fromkeys((scope["definition"], scope["start"])):
        keys = {n for n, lo, hi, kind in units if kind != "class" and (lo, hi) == (start, scope["end"])}
        if len(keys) == 1:
            return keys.pop()
        if keys:
            break
    return None


def scope_info(scope):
    return {"kind": scope["kind"], "lexical_name": ".".join(n for _, n in scope["identity"]),
            "span": [scope["start"], scope["end"]], "definition_line": scope["definition"]}


def old_scope(new, old_scopes, new_scopes, coord):
    if old_scopes is None:
        return None, "old_parse_unavailable"
    mapped = coord.get(new["definition"])
    if mapped is not None:
        anchors = [s for s in old_scopes if s["kind"] == new["kind"] and s["definition"] == mapped]
        if len(anchors) == 1:
            return anchors[0], "unchanged_definition_line"
    identity = [s for s in old_scopes if s["identity"] == new["identity"]]
    siblings = [s for s in new_scopes if s["identity"] == new["identity"] and s != new]
    same_context = [s for s in old_scopes if s["kind"] == new["kind"] and s["identity"][:-1] == new["identity"][:-1]]
    anchored = []
    for line in range(new["definition"]+1, new["end"]+1):
        original_line = coord.get(line)
        if original_line is None or owner(new_scopes, line) != new:
            continue
        original = owner(old_scopes, original_line)
        if original in same_context and original not in anchored:
            anchored.append(original)
    if len(anchored) == 1:
        return anchored[0], "mapped_unchanged_body"
    if not identity:
        return None, "new_function"
    if len(identity) == 1 and not siblings:
        return identity[0], "unique_unchanged_lexical_identity"
    return None, "ambiguous_lexical_identity"


def attribute(old_path, new_path, source, patched, coord, edits, units):
    if not ((old_path or new_path).endswith(".py") and (not new_path or new_path.endswith(".py"))):
        return [{**edit, "status": "non_python"} for edit in edits]
    old_scopes, old_error = scopes(source) if old_path else ([], None)
    new_scopes, new_error = scopes(patched) if new_path else ([], None)
    result = []
    for edit in edits:
        side = edit["side"]
        if side == "new" and (not edit["text"].strip() or edit["text"].lstrip().startswith("#")):
            result.append({**edit, "status": "new_layout"})
            continue
        status, scope, proof = None, None, None
        if side == "old" and old_error:
            covers = [(name, lo, hi, kind) for name, lo, hi, kind in units if lo <= edit["line"] <= hi]
            tight = sorted(covers, key=lambda s: (s[2]-s[1], -s[1]))
            if tight and tight[0][3] != "class" and len({v[0] for v in tight if v[1:3] == tight[0][1:3]}) == 1:
                name, lo, hi, _ = tight[0]
                result.append({**edit, "status": "original_function", "target": [old_path, name],
                               "old_span": [lo, hi], "binding": "frozen_source_scope", "parse_error": old_error})
                continue
            status = "class_scope" if tight and tight[0][3] == "class" else "unknown_old_parse"
        elif side == "new" and new_error:
            status = "unknown_new_parse"
        else:
            scope = owner(old_scopes if side == "old" else new_scopes, edit["line"])
            if scope is None:
                status = "module_scope"
            elif scope["kind"] == "class":
                status = "class_scope"
        rec = dict(edit)
        if scope is not None:
            rec["scope"] = scope_info(scope)
        if status is None:
            original, proof = (scope, "deleted_or_replaced_line") if side == "old" else old_scope(scope, old_scopes, new_scopes, coord)
            if original is not None:
                key = catalog_identity(original, units)
                if key is not None:
                    rec.update(target=[old_path, key], old_span=[original["start"], original["end"]], binding=proof)
                    status = "original_function"
                else:
                    status = "unknown_original_catalog_identity"
            else:
                status = proof
        if status in {"unknown_old_parse", "unknown_new_parse", "old_parse_unavailable"}:
            rec["parse_error"] = new_error if status == "unknown_new_parse" else old_error
        rec["status"] = status
        result.append(rec)
    return result


class Snapshot:
    def __init__(self, db):
        self.db = db
        self.sids = {(repo, revision): sid for repo, revision, sid in db.execute(
            "SELECT repo, base_commit, snapshot_id FROM snapshots")}

    def patch_file(self, sid, path):
        row = self.db.execute("SELECT f.file_version_id, f.payload_json FROM snapshot_file_memberships m "
                     "JOIN file_versions f USING(file_version_id) WHERE m.snapshot_id=? AND m.path=?", (sid, path)).fetchone()
        if row is None:
            return None, []
        fv, raw = row
        source = json.loads(raw).get("content")
        units = list(self.db.execute("SELECT json_extract(payload_json,'$.qualified_name'), "
                     "json_extract(payload_json,'$.start_line'), json_extract(payload_json,'$.end_line'), unit_type "
                     "FROM evidence_units WHERE file_version_id=? "
                     "AND unit_type IN ('function','method','class')", (fv,)))
        return source, [u for u in units if all(x is not None for x in u)]

    def audit(self, row):
        iid = row["instance_id"]
        sid = self.sids[row["repo"], row["base_commit"]]
        files = []
        for old, new, header, hunks in sections(row["patch"]):
            result = {"old_path": old, "new_path": new, "diff_header": header, "status": "aligned", "edits": []}
            if not hunks:
                result["status"] = "no_text_hunks"
            else:
                source, units = self.patch_file(sid, old) if old else ("", [])
                if source is None:
                    result["status"] = "snapshot_text_unavailable"
                else:
                    try:
                        patched, coord, edits, translations = align(source, hunks)
                    except ValueError as exc:
                        result.update(status="alignment_unknown", detail=str(exc))
                    else:
                        result.update(old_sha256=S146.sha(source), reconstructed_sha256=S146.sha(patched), hunk_offsets=translations,
                                      edits=attribute(old, new, source, patched, coord, edits, units))
            files.append(result)
        targets = {tuple(edit["target"]) for f in files for edit in f["edits"] if edit["status"] == "original_function"}
        return {"iid": iid, "repo": row["repo"], "base_commit": row["base_commit"], "snapshot_id": sid,
                "patch_sha256": S146.sha(row["patch"]), "targets": sorted(targets), "files": files}


def stage(out, checks_only):
    windows = S156.S155.original_windows()
    ids = sorted(CHECKS if checks_only else windows)
    wanted = set(ids)
    inputs = {r["instance_id"]: {k: r[k] for k in ("instance_id", "repo", "base_commit", "patch")}
              for r in S153.jsonl(S153.ISSUES) if r["instance_id"] in wanted}
    assert set(inputs) == wanted and all(inputs[i]["patch"] for i in ids)
    if not checks_only:
        checked = S156.S155.read(out / "acceptance/freeze.json")
        assert checked["targets_match"] and checked["added_method_match"] and checked["runner_sha256"] == S153.text_hash(Path(__file__))
    path = out / ("acceptance" if checks_only else "gold") / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        snapshot = Snapshot(db)
        for n, iid in enumerate(ids, 1):
            if iid not in done:
                S140.append(path, snapshot.audit(inputs[iid]))
            S153.progress("patch", n, len(ids), iid, started)
    rows = S153.clean_stage(path, ids)
    assert set(rows) == wanted
    edits = Counter(edit["status"] for row in rows.values() for f in row["files"] for edit in f["edits"])
    files = Counter(f["status"] for row in rows.values() for f in row["files"])
    summary = {"tasks": len(rows), "rows_sha256": S153.text_hash(path),
               "runner_sha256": S153.text_hash(Path(__file__)), "total_old_side_targets": sum(len(r["targets"]) for r in rows.values()),
               "file_status": dict(files), "edit_status": dict(edits), "no_original_target": sum(not r["targets"] for r in rows.values()),
               "relocated_hunks": sum(len(f.get("hunk_offsets", ())) for r in rows.values() for f in r["files"]),
               "issue_executions": 0, "model_calls": 0}
    if checks_only:
        targets = {iid: {tuple(k) for k in r["targets"]} for iid, r in rows.items()}
        names = {item["scope"]["lexical_name"] for f in rows["django__django-15213"]["files"] for item in f["edits"]
                 if item["status"] == "new_function"}
        summary.update(targets_match=targets == CHECKS, added_method_match=names == {"BooleanField.select_format"},
                       acceptance_targets={iid: sorted(t) for iid, t in targets.items()}, added_functions=sorted(names))
    S153.freeze_file(path.with_name("freeze.json"), summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if checks_only and not (summary["targets_match"] and summary["added_method_match"]):
        raise RuntimeError("The four patch-ownership acceptance cases did not match")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("acceptance", "gold"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    stage(args.outdir, args.phase == "acceptance")


if __name__ == "__main__":
    main()
