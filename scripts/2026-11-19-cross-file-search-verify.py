"""Synthetic graph/search checks and independent 054 artifact audit; no model calls."""
from __future__ import annotations

from contextlib import closing
import argparse
import ast
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("search054", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def synthetic():
    sources = {
        "pkg/start.py": "from pkg.bridge import relay\ndef entry():\n    return relay()\n",
        "pkg/bridge.py": "from pkg.target import validate\ndef relay():\n    return validate()\n",
        "pkg/target.py": "def validate():\n    raise ValueError('models.E028')\n",
        "pkg/unrelated.py": "def unrelated():\n    return 1\n",
        "pkg/test_only.py": "from pkg.unrelated import unrelated\nfrom pkg.start import entry\n",
    }
    with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as cache:
        db.executescript("""
            CREATE TABLE snapshots(snapshot_id TEXT,repo TEXT,base_commit TEXT);
            CREATE TABLE snapshot_file_memberships(snapshot_id TEXT,path TEXT,file_version_id TEXT);
            CREATE TABLE file_versions(file_version_id TEXT,payload_json TEXT,status TEXT);
            CREATE TABLE evidence_units(file_version_id TEXT,unit_type TEXT,payload_json TEXT);
            INSERT INTO snapshots VALUES('s','example/repo','commit');
        """)
        cache.execute("CREATE TABLE stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for number, (path, source) in enumerate(sources.items()):
            version = str(number)
            db.execute("INSERT INTO snapshot_file_memberships VALUES(?,?,?)", ("s", path, version))
            db.execute("INSERT INTO file_versions VALUES(?,?,?)",
                       (version, json.dumps({"content": source}), "materialized_searchable"))
            import ast
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.FunctionDef):
                    db.execute("INSERT INTO evidence_units VALUES(?,?,?)", (version, "function", json.dumps({
                        "qualified_name": node.name, "start_line": node.lineno, "end_line": node.end_lineno})))
        index = m.Index(db, cache, "s")
        original = m.Repository(db, "s", "example/repo", "commit")
        try:
            allowed = set(index.paths)
            assert "pkg/test_only.py" not in allowed
            assert all(index.links[p] == original.file_imports[p] & allowed for p in allowed)
            distances, parent = index.distances(["pkg/start.py"])
            assert distances["pkg/target.py"] == 2 and parent["pkg/target.py"] == "pkg/bridge.py"
            assert "pkg/unrelated.py" not in distances, "Test file must not bridge search"
            found = index.execute_queries([{"terms": "validation error", "identifiers": ["models.E028"]}],
                                          ["pkg/start.py"])
            assert found[0] == "pkg/target.py", "Exact diagnostic string must locate target"
            functions = index.function_rank(m.coverage.tokenize_text("validation error"))
            assert len(functions) == 4, "Function route must contain the full ranking, not a gold intersection"
            assert {p for p, _ in functions} == allowed
            cards = [{"path": "pkg/target.py"}, {"path": "pkg/unrelated.py"}]
            selected, invalid = m.selection({"files": [{"id": 1}, {"id": 1}, {"id": 99}, {"id": True}]}, cards)
            assert selected == ["pkg/target.py"] and invalid == 2
            label = {"files": ["pkg/start.py"], "gold_files": ["pkg/target.py"],
                     "gold_keys": [["pkg/target.py", "validate"]]}
            metric = m.score(found, label)
            assert metric["1"]["files"] == metric["1"]["functions"] == 1
        finally:
            index.close()
            del index, original
    print("PASS synthetic import parity, two-hop path, test exclusion, exact search, identity validation")
    class NoRequest:
        @property
        def chat(self):
            raise AssertionError("A recorded unknown outcome must never be resent")
    client = object.__new__(m.Client)
    client.client = NoRequest()
    prompt = "synthetic transport replay"
    client.events = [{"iid": "fixture", "stage": "select", "status": "outcome_unknown",
                      "prompt_sha256": sha256(prompt.encode()).hexdigest()}]
    try:
        client.request("fixture", "select", prompt)
        raise AssertionError("Unknown stage must remain terminal")
    except RuntimeError as exc:
        assert "outcome_unknown" in str(exc)
    print("PASS unknown API outcome stays terminal without resending")


def artifacts():
    originals, _, _, _ = m.corpus()
    offline = {r["iid"]: r for r in m.rows(m.BASE / "20261119-clean-offline299/rows.jsonl")}
    models = m.rows(m.BASE / "20261119-clean-qwen-pilot/rows.jsonl")
    for name, records in (("offline", list(offline.values())), ("model", models)):
        for row in records:
            original = originals[row["iid"]]
            for arm, ranking in row["rankings"].items():
                assert ranking == m.unique(ranking)
                assert not set(ranking) & set(original["files"][:10])
                assert row["metrics"][arm] == m.score(ranking, original)
                if arm in ("select", "query_select"):
                    assert len(ranking) <= 10
            if name == "model":
                for arm in ("content", "s1_tail", "graph_content", "function_first", "fusion"):
                    assert row["rankings"][arm] == offline[row["iid"]]["rankings"][arm]
            online = json.loads((m.BASE / ("20261119-clean-offline299" if name == "offline" else "20261119-clean-qwen-pilot") /
                                 "inputs" / (row["iid"] + ".json")).read_text(encoding="utf-8"))
            assert not ({"gold_files", "gold_keys", "missed_files", "missed_functions"} & online.keys())
            assert all(card["path"] == path for card, path in zip(online["cards"], row["rankings"]["fusion"]))
            function_keys = [tuple(key) for key in online["function_keys_top400"]]
            assert len(function_keys) > len(original["gold_keys"])
            assert set(function_keys) - {tuple(key) for key in original["gold_keys"]}, (
                row["iid"], "A full function ranking must not be a gold-only hit list")
        print(f"PASS {name}: {len(records)} rows independently rescored; seed retention and identities checked")
    if models:
        manifest = json.loads((m.BASE / "20261119-clean-qwen-pilot/manifest.json").read_text(encoding="utf-8"))
        events = m.rows(m.BASE / "20261119-clean-qwen-pilot/requests.jsonl")
        starts = m.rows(m.BASE / "20261119-clean-qwen-pilot/started.jsonl")
        assert manifest["model"] == m.MODEL == "Qwen/Qwen3-8B"
        assert all(e["estimate"] <= 22000 for e in events)
        for event in events:
            if event["status"] == "outcome_unknown":
                assert not any(s["iid"] == event["iid"] and s["stage"] == event["stage"] and
                               s["sent_at"] > event["sent_at"] for s in starts)
        source_hashes = {sha256(p.read_bytes()).hexdigest() for p in
                         (m.BASE / "20261119-clean-qwen-pilot").glob("run-source*.py")}
        assert manifest["script_sha256"] in source_hashes
        initial_tree = ast.parse((m.BASE / "20261119-clean-qwen-pilot/run-source.py").read_text(encoding="utf-8"))
        science_names = {"corpus", "Index", "selection_prompt", "query_prompt", "selection", "queries", "fuse", "score", "estimate"}
        scientific_code = {node.name: ast.dump(node, include_attributes=False)
                           for node in initial_tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in science_names}
        for revision in m.rows(m.BASE / "20261119-clean-qwen-pilot/runner-revisions.jsonl"):
            assert revision["active_sha256"] in source_hashes
            revised_path = m.BASE / "20261119-clean-qwen-pilot" / ("run-source-" + revision["active_sha256"][:12] + ".py")
            revised_tree = ast.parse(revised_path.read_text(encoding="utf-8"))
            revised_code = {node.name: ast.dump(node, include_attributes=False)
                            for node in revised_tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in science_names}
            assert scientific_code == revised_code, "Transport update changed scientific code"
        for event in events:
            saved_prompt = json.loads((m.BASE / "20261119-clean-qwen-pilot/inputs" /
                                       (event["iid"] + "-" + event["stage"] + ".json")).read_text(encoding="utf-8"))["prompt"]
            assert sha256(saved_prompt.encode()).hexdigest() == event["prompt_sha256"]
        for row in models:
            assert set(row["rankings"]["select"]) <= set(row["rankings"]["fusion"])
            assert set(row["rankings"]["query_select"]) <= set(row["rankings"]["query"])
        print(f"PASS request audit: {len(events)} outcomes; Qwen-only manifest; candidate membership")


def input_parity():
    m.coverage.memguard.watch(2400)
    originals, issues, snapshots, _ = m.corpus()
    out = m.BASE / "20261119-input-parity"
    out.mkdir(parents=True, exist_ok=True)
    cache_path = m.BASE / "20261119-clean-qwen-pilot/derived-cache.sqlite3"
    assert cache_path.exists()
    done = {r["iid"]: r for r in m.rows(out / "rows.jsonl")}
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as connection, closing(sqlite3.connect(cache_path)) as cache:
        for iid in ("pytest-dev__pytest-11148", "sympy__sympy-15308", "django__django-15213"):
            if iid in done:
                continue
            index = m.Index(connection, cache, snapshots[iid])
            try:
                rankings, online = index.prepare(issues[iid]["problem_statement"], originals[iid]["files"])
                frozen = json.loads((m.BASE / "20261119-clean-offline299/inputs" / (iid + ".json")).read_text(encoding="utf-8"))
                assert m.fingerprint(online) == m.fingerprint(frozen), (iid, "input fingerprint differs")
                row = {"iid": iid, "online_sha256": m.fingerprint(online), "frozen_sha256": m.fingerprint(frozen),
                       "equal": True, "rss_mb": round(m.coverage.memguard.rss_mb(), 1)}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
            finally:
                index.close()
                del index
                gc.collect()
            print(f"PASS input fingerprint {iid}; rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)}", flush=True)
    m.save(out / "summary.json", {"tasks": len(done), "all_equal": all(r["equal"] for r in done.values()), "model_calls": 0})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    synthetic()
    artifacts()
    if args.preflight:
        input_parity()
