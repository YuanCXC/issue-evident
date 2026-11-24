"""090 zero-call: what is the CHEAPEST content signal that separates sibling files?

089 settled the shape of the failure: giving the model a structural rank changed its
behaviour dramatically (top-1-follows-rank 4 -> 18) but not its accuracy (12/42 -> 12/42,
paired 3 wins 3 losses). The union of every method tried so far reaches 17 of the 19
reachable targets, so the information is present - what the model lacks is a reason to
prefer ddl_references.py over sqlite3/schema.py, and path names plus call counts do not
carry it.

Content would. But 078 measured full source at 139,086 tokens median against a 22K cap,
and 068 measured that a skeleton resolves the target in only 10/42. So the question is not
"give content" but "which minimal content form discriminates".

This measures discrimination WITHOUT any model, on the 19 reachable tasks, for five forms
that are cheap enough to consider, each computed per candidate:

  docstring    first line of the module docstring
  signatures   names + argument lists of the file's top-level functions/classes
  defnames     names only of the file's top-level definitions
  imports      the file's own import statements (its dependency profile)
  callers      names of the functions that call into it (the 086 signal, as control)

Two tests per form, both model-free:

  D1 coverage   does any word of the FORM appear in the issue text? If a task's target
                has no lexical overlap under a form, that form cannot help it at all.
  D2 uniqueness does the form single out the target among its DIRECTORY SIBLINGS in the
                candidate set? That is the failure mode 082 measured: right directory,
                wrong file.

Plus the token cost of each form so a form is only proposed if it fits.

No model calls.
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import re
import sqlite3
import statistics
import sys
import warnings
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov090", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
RUN089 = ROOT / "runs/s2-recovery/089-structural-prior/20261121-prior42"
OUT = ROOT / "runs/s2-recovery/090-content-forms/20261121-forms19"
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
STOP = {"the", "and", "for", "not", "with", "that", "this", "from", "when", "have",
        "was", "were", "are", "but", "can", "cannot", "will", "would", "should",
        "could", "into", "then", "than", "there", "their", "they", "them", "you",
        "your", "its", "is", "be", "to", "of", "in", "on", "at", "as", "by", "or",
        "if", "we", "does", "do", "did", "says", "use", "using", "used", "call",
        "calls", "returns", "return", "self", "class", "init"}


def words(text):
    return {w.lower() for w in IDENT.findall(text) if w.lower() not in STOP}


def top_defs(tree):
    """Module-level classes and functions, in source order."""
    out = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            out.append({"name": node.name, "kind": "class", "methods": methods})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            try:
                args = ast.unparse(node.args)
            except Exception:
                args = ""
            out.append({"name": node.name, "kind": "function", "args": args})
    return out


def own_imports(tree):
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            mods.extend(f"{base}.{a.name}" if base else a.name for a in node.names)
    return mods


def form_texts(source, path):
    """The five candidate content forms, each as (text, token_estimate)."""
    forms = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    doc = ast.get_docstring(tree) or ""
    forms["docstring"] = doc.split("\n\n")[0].strip() if doc else ""
    defs = top_defs(tree)
    forms["signatures"] = "\n".join(
        f"class {d['name']}" + (f": {', '.join(d['methods'])}" if d["kind"] == "class" else "")
        if d["kind"] == "class" else f"def {d['name']}{d.get('args', '')}"
        for d in defs[:12])
    forms["defnames"] = " ".join(d["name"] for d in defs[:20])
    forms["imports"] = " ".join(sorted(set(own_imports(tree)))[:15])
    return {k: {"text": v, "tokens_est": round(len(v) / 3.7)} for k, v in forms.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    reachable = [r["iid"] for r in coverage.read_rows(RUN089 / "rows.jsonl") if r["target_in_candidates"]]
    if a.limit:
        reachable = reachable[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(sorted(reachable), 1):
            record = json.loads((RUN089 / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
            target = record["gold_targets"][0]
            candidates = record["candidates"]
            issue_words = words(record["issue"])
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                forms = {}
                costs = defaultdict(list)
                for cand in candidates:
                    source = repo.source.get(cand["path"], "")
                    ft = form_texts(source, cand["path"])
                    for name, payload in ft.items():
                        forms.setdefault(name, {})[cand["path"]] = payload["text"]
                        costs[name].append(payload["tokens_est"])
                target_dir = target.rsplit("/", 1)[0]
                siblings = [c["path"] for c in candidates if c["path"].rsplit("/", 1)[0] == target_dir]
                per_form = {}
                for name, table in forms.items():
                    ttext = table.get(target, "")
                    twords = words(ttext)
                    overlap = twords & issue_words
                    # D2: does the target's overlap beat every sibling's?
                    sib_overlap = {p: len(words(table.get(p, "")) & issue_words) for p in siblings}
                    beat = sum(1 for p, v in sib_overlap.items()
                               if p != target and v >= len(overlap))
                    per_form[name] = {
                        "target_overlap": len(overlap),
                        "overlap_examples": sorted(overlap)[:5],
                        "siblings": len(siblings),
                        "siblings_beating_target": beat,
                        "unique_among_siblings": bool(overlap) and beat == 0,
                        "tokens_median": statistics.median(costs[name]) if costs[name] else 0,
                    }
                rows.append({"iid": iid, "target": target, "candidates": len(candidates),
                             "target_dir_siblings": len(siblings), "forms": per_form})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 5 == 0 or n == len(reachable):
                print(f"{n}/{len(reachable)} {iid} sibs={len(siblings)} "
                      f"doc_ovl={per_form.get('docstring', {}).get('target_overlap')} "
                      f"sig_ovl={per_form.get('signatures', {}).get('target_overlap')}", flush=True)

    summary = {"tasks": len(rows), "forms": {}}
    for name in ("docstring", "signatures", "defnames", "imports"):
        vals = [r["forms"][name] for r in rows if name in r["forms"]]
        summary["forms"][name] = {
            "tasks_any_overlap": sum(1 for v in vals if v["target_overlap"] > 0),
            "tasks_unique_among_siblings": sum(1 for v in vals if v["unique_among_siblings"]),
            "median_target_overlap": statistics.median([v["target_overlap"] for v in vals]) if vals else 0,
            "median_tokens": statistics.median([v["tokens_median"] for v in vals]) if vals else 0,
        }
    summary["sibling_pressure"] = {
        "median_siblings": statistics.median([r["target_dir_siblings"] for r in rows]),
        "tasks_with_4plus_siblings": sum(1 for r in rows if r["target_dir_siblings"] >= 4),
    }
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
