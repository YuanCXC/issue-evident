"""055: compare grounded import actions with free queries, then read and select.

Indexing, prompts, actions, and expansion receive no labels. Labels enter only
cohort selection and post-decision score/audit functions. Only configured Qwen runs.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
from contextlib import closing
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("search054_for055", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
BASE = ROOT / "runs/s2-recovery/055-relation-jump"
FROZEN = m.BASE / "20261119-clean-offline299"
PREVIOUS = m.BASE / "20261119-clean-qwen-pilot"
ACTION_CAP = 64
READ_CAP = 3
EXTRA_CAP = 32
ARMS = ("free", "relation")


def persist(path, value):
    """Do not overwrite a frozen input on resume."""
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == value, str(path)
    else:
        m.save(path, value)


class RelationIndex(m.Index):
    """File-only index; no function evidence or evaluation intersections are read."""

    def __init__(self, connection, cache, snapshot, readonly_cache=False):
        self.source, self.info = {}, {}
        for path, version, payload in connection.execute(
                "SELECT m.path,f.file_version_id,f.payload_json FROM snapshot_file_memberships m "
                "JOIN file_versions f USING(file_version_id) WHERE m.snapshot_id=? "
                "AND f.status='materialized_searchable' AND m.path LIKE '%.py' ORDER BY m.path", (snapshot,)):
            content = json.loads(payload).get("content")
            if not isinstance(content, str):
                continue
            self.source[path] = content
            old = cache.execute("SELECT payload FROM stats WHERE version=? AND path=?", (version, path)).fetchone()
            if old:
                info = json.loads(old[0])
            else:
                assert not readonly_cache, (snapshot, path, "Missing frozen cache entry")
                package = m.Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
                if path.endswith("/__init__.py"):
                    package = m.Repository.module(path)
                refs = []
                try:
                    tree = ast.parse(content)
                    lines = content.splitlines()
                    for node in ast.walk(tree):
                        for name in m.Repository.import_names(node, package):
                            refs.append({"name": name, "line": node.lineno,
                                         "source": lines[node.lineno-1][:180]})
                    parsed = True
                except SyntaxError:
                    refs, parsed = [], False
                tokens = m.coverage.tokenize_text(content)
                info = {"counter": dict(Counter(tokens)), "length": max(1, len(tokens)),
                        "names": m.coverage.symbol_names(content), "refs": refs, "parsed": parsed}
                cache.execute("INSERT INTO stats VALUES(?,?,?)", (version, path, json.dumps(info)))
            self.info[path] = info
        if not readonly_cache:
            cache.commit()
        self.paths = [p for p in self.source if not m.coverage._is_test_path(p)]
        allowed = set(self.paths)
        modules = defaultdict(set)
        for path in self.source:
            module = m.Repository.module(path)
            parts = module.split(".")
            for cut in range(len(parts)-1):
                modules[".".join(parts[cut:])].add(path)
            modules[module].add(path)
        self.links = {p: set() for p in self.paths}
        self.edges = {}
        for path in self.paths:
            for ref in sorted(self.info[path]["refs"], key=lambda r: (r["line"], r["name"])):
                targets = modules.get(ref["name"], set()) - {path}
                if len(targets) == 1:
                    other = next(iter(targets))
                    if other in allowed:
                        self.links[path].add(other)
                        self.links[other].add(path)
                        self.edges.setdefault((path, other), {"importer": path, "imported": other, **ref})
        self.bm25 = m.coverage.BM25([Counter(self.info[p]["counter"]) for p in self.paths],
                                  [self.info[p]["length"] for p in self.paths])
        self.positions = {p: i for i, p in enumerate(self.paths)}

    def witness(self, start, target):
        if (start, target) in self.edges:
            return {"direction": "imports", **self.edges[start, target]}
        return {"direction": "imported_by", **self.edges[target, start]}

    def actions(self, online):
        seeds = online["seeds"]
        terms = m.coverage.tokenize_text(online["issue"])
        offers = {}
        for start in seeds:
            for target in sorted(self.links[start] - set(seeds)):
                offers.setdefault(target, {"from": start, "path": target, **self.witness(start, target)})
        ranked = self.rank(terms, seeds, set(offers))
        distances, parent = self.distances(seeds)
        result = []
        for target in ranked[:ACTION_CAP]:
            result.append({"id": len(result)+1, **offers[target],
                           "symbols": self.names(target, terms),
                           "line_hint": self.card(target, terms, distances, parent)["line"]})
        return result, len(ranked)

    def expansion(self, online, reads):
        """Same expansion/ranking/reading budget for both probe interfaces."""
        seeds = set(online["seeds"])
        assert len(reads) <= READ_CAP and not seeds.intersection(reads)
        base = [c["path"] for c in online["cards"]]
        neighbors = set().union(*(self.links[p] for p in reads)) if reads else set()
        reachable = (set(reads) | neighbors) - seeds
        terms = m.coverage.tokenize_text(online["issue"])
        extra = m.unique(reads + self.rank(terms, seeds | set(base), neighbors))
        extra = [p for p in extra if p not in base][:EXTRA_CAP]
        cards = [dict(c) for c in online["cards"]]
        distances, parent = self.distances(online["seeds"])
        for path in extra:
            card = self.card(path, terms, distances, parent)
            if path not in reads:
                via = next(p for p in reads if path in self.links[p])
                card["new_edge"] = {"from": via, **self.witness(via, path)}
            cards.append(card)
        inspected = [{"path": p, "symbols": self.names(p, terms),
                      "source": self.evidence(p, terms, 2)} for p in reads]
        return cards, inspected, reachable

    def close(self):
        self.edges.clear()
        super().close()


def action_prompt(online, actions):
    instruction = (
        "Select up to THREE distinct action IDs to READ neighboring files and investigate missing edit locations. "
        "These are real import edges, not proof that either file is faulty. imports means from imports path; "
        "imported_by means path imports from. Use the issue, source clues, symbols and direction to choose "
        "the most informative next reads. You will receive their source and neighbors before final selection. "
        "Initial S1 files cannot be selected. Stop if no useful action exists. "
        'Return {"actions":[{"id":1,"reason":"at most twelve words"}]}.\n')
    offered = [dict(a) for a in actions]
    def render():
        return instruction + json.dumps({"issue": online["issue"], "initial_code": online["seed_evidence"],
                                         "actions": offered}, ensure_ascii=False)
    if m.estimate(render()) > 22000:
        offered = [{k: v for k, v in a.items() if k not in ("symbols", "line_hint")} for a in offered]
    while m.estimate(render()) > 22000 and offered:
        offered.pop()
    assert m.estimate(render()) <= 22000
    return render(), offered


def final_prompt(online, inspected, cards):
    instruction = (
        "Find additional files likely to require edits for this issue. Only the initial S1 files are excluded. "
        "Inspected files remain eligible for edits, even though their source has just been read. "
        "Use initial and inspected code to assess missing implementations, checks or dependencies. "
        "A graph link alone does not establish responsibility. Choose only from candidate IDs. "
        "Rank at most 10 DISTINCT additional files by likelihood of requiring edits; stop early if appropriate. "
        'Give each a reason of at most 12 words. Return {"files":[{"id":1,"reason":"..."}]}.\n')
    compact = [{"id": i, **c} for i, c in enumerate(cards, 1)]
    def render():
        return instruction + json.dumps({"issue": online["issue"], "initial_code": online["seed_evidence"],
                                         "inspected_code": inspected, "candidates": compact}, ensure_ascii=False)
    stripped = False
    if m.estimate(render()) > 22000:
        compact = [{k: v for k, v in c.items() if k != "line"} for c in compact]
        stripped = True
    assert m.estimate(render()) <= 22000, "No call made with oversized final input"
    return render(), stripped


def choose_actions(parsed, offered):
    values = parsed.get("actions", [])
    if not isinstance(values, list):
        raise ValueError("actions must be a list")
    reads, invalid = [], 0
    for value in values[:READ_CAP]:
        cid = value.get("id") if isinstance(value, dict) else value
        if isinstance(cid, int) and not isinstance(cid, bool) and 1 <= cid <= len(offered):
            reads.append(offered[cid-1]["path"])
        else:
            invalid += 1
    return m.unique(reads), invalid


def cohorts(originals):
    old = json.loads((PREVIOUS / "manifest.json").read_text(encoding="utf-8"))
    used = set(old["iids"])
    fresh = sorted(set(originals)-used, key=lambda iid: sha256(("055-fresh-v1:"+iid).encode()).hexdigest())[:24]
    diagnosis = old["groups"]["miss12"]
    assert not set(fresh).intersection(diagnosis)
    return {"fresh24": fresh, "miss12": diagnosis, "union": fresh+diagnosis}


def outcome_sets(original, online, reads, reachable, cards, ranking):
    remaining = set(original["gold_files"]) - set(online["seeds"])
    base = {c["path"] for c in online["cards"]}
    shown = {c["path"] for c in cards}
    return {"missed_files": sorted(remaining), "base_hits": sorted(remaining & base),
            "read_hits": sorted(remaining & set(reads)), "reachable_hits": sorted(remaining & reachable),
            "shown_hits": sorted(remaining & shown), "selected_hits_at5": sorted(remaining & set(ranking[:5])),
            "outside_base_shown": sorted((remaining-base) & shown),
            "outside_base_selected_at5": sorted((remaining-base) & set(ranking[:5]))}


def summarize(out, records, groups):
    events = m.rows(out / "requests.jsonl")
    summary = {"tasks": len(records), "model": m.MODEL if events else None,
               "requests": len(events),
               "known_prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in events),
               "known_completion_tokens": sum(e.get("completion_tokens") or 0 for e in events),
               "unknown_usage_requests": sum(e.get("prompt_tokens") is None for e in events), "groups": {}}
    for name, iids in groups.items():
        chosen = [r for r in records if r["iid"] in iids]
        g = {"tasks": len(chosen), "missed_files": sum(r["missed_files"] for r in chosen), "arms": {}}
        for arm in ARMS:
            rs = [r["arms"][arm] for r in chosen if arm in r.get("arms", {})]
            es = [e for e in events if e["iid"] in iids and e["stage"].startswith(arm+"_")]
            g["arms"][arm] = {"tasks": len(rs),
                "at": {str(k): {key: sum(r["metrics"][str(k)][key] for r in rs)
                                for key in ("files", "functions", "added")} for k in m.KS},
                "requests": len(es), "known_tokens": sum((e.get("prompt_tokens") or 0)+(e.get("completion_tokens") or 0) for e in es),
                "unknown_usage_requests": sum(e.get("prompt_tokens") is None for e in es),
                "api_latency_s": round(sum(e["latency_s"] for e in es), 3),
                "read_files": sum(len(r["reads"]) for r in rs),
                "read_source_lines": sum(r["read_source_lines"] for r in rs),
                "failures": sum(bool(r["errors"]) for r in rs),
                "sets": {key: sum(len(r["sets"][key]) for r in rs) for key in
                         ("base_hits", "read_hits", "reachable_hits", "shown_hits", "selected_hits_at5",
                          "outside_base_shown", "outside_base_selected_at5")}}
        for key in ("full_graph_hits", "offered_action_hits", "offered_action_reachable_hits"):
            g[key] = sum(len(r[key]) for r in chosen)
        summary["groups"][name] = g
    m.save(out / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("offline", "model"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--offline-id", default="20261119-offline299")
    parser.add_argument("--limit", type=int, default=0, help="Only offline smoke; model cohort cannot be shortened")
    args = parser.parse_args()
    assert all(Path(s).name == s and s not in (".", "..") for s in (args.run_id, args.offline_id))
    m.coverage.memguard.watch(2400)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    originals, issues, snapshots, _ = m.corpus()
    groups = cohorts(originals)
    iids = sorted(originals)[:args.limit or None] if args.mode == "offline" else groups["union"]
    if args.mode == "offline":
        groups = {"all": iids}
    out = BASE / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    manifest = {"experiment": "055-relation-jump", "mode": args.mode, "model": m.MODEL,
                "iids": iids, "groups": groups, "offline_id": args.offline_id,
                "action_cap": ACTION_CAP, "read_cap": READ_CAP, "extra_cap": EXTRA_CAP,
                "input_cap": 22000, "output_cap": 1536, "timeout_s": 240,
                "source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "transport_sha256": sha256((ROOT / "scripts/2026-11-19-cross-file-search.py").read_bytes()).hexdigest(),
                "frozen_manifest_sha256": sha256((FROZEN / "manifest.json").read_bytes()).hexdigest()}
    persist(out / "manifest.json", manifest)
    for name, path in (("run-source.py", Path(__file__)),
                       ("transport-source.py", ROOT / "scripts/2026-11-19-cross-file-search.py")):
        target = out / name
        if target.exists():
            assert target.read_bytes() == path.read_bytes()
        else:
            target.write_bytes(path.read_bytes())
    done = {r["iid"]: r for r in m.rows(out / "rows.jsonl")}
    cache_path = (out if args.mode == "offline" else BASE / args.offline_id) / "derived-cache.sqlite3"
    if args.mode == "model":
        offline_manifest = json.loads((BASE / args.offline_id / "manifest.json").read_text(encoding="utf-8"))
        assert offline_manifest["source_sha256"] == manifest["source_sha256"]
        assert set(iids) <= set(offline_manifest["iids"])
        assert cache_path.exists(), "Need frozen offline cache for active model run"
    cache_uri = cache_path.resolve().as_uri() + "?mode=ro" if args.mode == "model" else str(cache_path)
    client = m.Client(out) if args.mode == "model" else None
    begin, peak = time.monotonic(), m.coverage.memguard.rss_mb()
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, closing(sqlite3.connect(cache_uri, uri=args.mode == "model")) as cache:
        if args.mode == "offline":
            cache.execute("CREATE TABLE IF NOT EXISTS stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for number, iid in enumerate(iids, 1):
            if iid in done:
                continue
            task_begin = time.monotonic()
            identity = db.execute("SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?", (snapshots[iid],)).fetchone()
            assert identity == (issues[iid]["repo"], issues[iid]["base_commit"])
            index = RelationIndex(db, cache, snapshots[iid], args.mode == "model")
            try:
                frozen = json.loads((FROZEN / "inputs" / (iid+".json")).read_text(encoding="utf-8"))
                assert frozen["issue"] == issues[iid]["problem_statement"]
                assert frozen["seeds"] == originals[iid]["files"][:10]
                # Pass only online fields to actions, prompts and execution.
                online = {k: frozen[k] for k in ("issue", "seeds", "seed_evidence", "cards")}
                actions, neighbor_count = index.actions(online)
                prompt, offered = action_prompt(online, actions)
                distances, _ = index.distances(online["seeds"])
                assert distances == frozen["distances"], "Graph reconstruction diverged from frozen S0"
                prepared = {"online": online, "actions": offered, "action_prompt": prompt,
                            "neighbors": neighbor_count, "action_estimate": m.estimate(prompt),
                            "query_estimate": m.estimate(m.query_prompt(online))}
                persist(out / "inputs" / (iid+".json"), prepared)
                if args.mode == "model":
                    expected = json.loads((BASE / args.offline_id / "inputs" / (iid+".json")).read_text(encoding="utf-8"))
                    assert prepared == expected, "Offline and online actions/prompts differ"
                reachable_offered = set(a["path"] for a in offered)
                for a in offered:
                    reachable_offered.update(index.links[a["path"]])
                arms = {}
                if client:
                    # Counterbalance first arm; same downstream executor and selector.
                    order = ARMS if int(sha256(iid.encode()).hexdigest(), 16) % 2 == 0 else ARMS[::-1]
                    for arm in order:
                        errors, reads, invalid, query_data = {}, [], 0, []
                        stage = arm+"_probe"
                        probe_prompt = prompt if arm == "relation" else m.query_prompt(online)
                        persist(out / "inputs" / (iid+"-"+stage+".json"), {"prompt": probe_prompt})
                        try:
                            parsed = client.request(iid, stage, probe_prompt)
                            if arm == "relation":
                                reads, invalid = choose_actions(parsed, offered)
                            else:
                                query_data = m.queries(parsed)
                                reads = index.execute_queries(query_data, online["seeds"])[:READ_CAP]
                        except (RuntimeError, ValueError) as exc:
                            errors[stage] = str(exc)
                            if client.events and client.events[-1].get("http") in (401, 402, 403, 404):
                                raise
                        cards, inspected, reachable = index.expansion(online, reads)
                        choice_prompt, stripped = final_prompt(online, inspected, cards)
                        stage = arm+"_select"
                        persist(out / "inputs" / (iid+"-"+stage+".json"),
                                {"prompt": choice_prompt, "cards": cards, "inspected": inspected,
                                 "reads": reads, "reachable": sorted(reachable), "stripped_lines": stripped})
                        try:
                            parsed = client.request(iid, stage, choice_prompt)
                            ranking, invalid_final = m.selection(parsed, cards)
                        except (RuntimeError, ValueError) as exc:
                            errors[stage], ranking, invalid_final = str(exc), [], 0
                            if client.events and client.events[-1].get("http") in (401, 402, 403, 404):
                                raise
                        # No labels have been passed to any previous decision.
                        arms[arm] = {"reads": reads, "queries": query_data, "ranking": ranking,
                            "metrics": m.score(ranking, originals[iid]), "invalid_probe_ids": invalid,
                            "invalid_final_ids": invalid_final, "errors": errors,
                            "candidate_count": len(cards), "stripped_lines": stripped,
                            "read_source_lines": sum(len(r["source"].splitlines()) for r in inspected),
                            "sets": outcome_sets(originals[iid], online, reads, reachable, cards, ranking)}
                        # Persist arm completion even if a later arm is interrupted.
                        m.save(out / "inputs" / (iid+"-"+arm+"-decision.json"), arms[arm])
                # Post-decision labels and reachability diagnostics only.
                remaining = set(originals[iid]["gold_files"]) - set(online["seeds"])
                row = {"iid": iid, "missed_files": len(remaining),
                       "full_graph_hits": sorted(remaining & set(distances)),
                       "offered_action_hits": sorted(remaining & {a["path"] for a in offered}),
                       "offered_action_reachable_hits": sorted(remaining & reachable_offered),
                       "base_hits": sorted(remaining & {c["path"] for c in online["cards"]}),
                       "neighbor_count": neighbor_count, "action_count": len(offered),
                       "action_estimate": prepared["action_estimate"], "query_estimate": prepared["query_estimate"],
                       "arms": arms, "elapsed_s": round(time.monotonic()-task_begin, 3)}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
                peak = max(peak, m.coverage.memguard.rss_mb())
            finally:
                index.close()
                del index
                gc.collect()
            m.coverage.memguard.check(2400, iid)
            if client or number == 1 or number % 10 == 0 or number == len(iids):
                print(f"{number}/{len(iids)} {iid} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-begin:.1f}s", flush=True)
                if client:
                    summarize(out, list(done.values()), groups)
    if client:
        client.close()
    summary = summarize(out, [done[iid] for iid in iids], groups)
    summary.update(elapsed_s=round(time.monotonic()-begin, 3), sampled_peak_rss_mb=round(peak, 1),
                   median_action_estimate=statistics.median(r["action_estimate"] for r in done.values()),
                   max_action_estimate=max(r["action_estimate"] for r in done.values()))
    m.save(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    # Cache intentionally survives offline preparation, then is deleted after model completion.
    if args.mode == "model":
        assert cache_path.resolve().parent == (BASE / args.offline_id).resolve()
        assert cache_path.resolve().is_relative_to(BASE.resolve())
        cache_path.unlink()


if __name__ == "__main__":
    main()
