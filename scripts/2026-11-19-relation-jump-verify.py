"""No-API tests and independent replay audit for experiment 055."""
from __future__ import annotations
import argparse
import ast
from contextlib import closing
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("relation055_verify", ROOT / "scripts/2026-11-19-relation-jump.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
m = r.m


def synthetic():
    sources = {
        "pkg/start.py": "from pkg.bridge import relay\ndef entry():\n    return relay()\n",
        "pkg/bridge.py": "from pkg.target import validate\ndef relay():\n    return validate()\n",
        "pkg/target.py": "def validate():\n    raise ValueError('models.E028')\n",
        "pkg/reverse.py": "from pkg.start import entry\ndef wrapped():\n    return entry()\n",
        "pkg/other.py": "def other():\n    return 0\n",
        "pkg/test_only.py": "from pkg.start import entry\nfrom pkg.other import other\n",
    }
    with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as cache:
        db.executescript("CREATE TABLE snapshot_file_memberships(snapshot_id TEXT,path TEXT,file_version_id TEXT);"
                         "CREATE TABLE file_versions(file_version_id TEXT,payload_json TEXT,status TEXT);")
        cache.execute("CREATE TABLE stats(version TEXT,path TEXT,payload TEXT,PRIMARY KEY(version,path))")
        for i, (path, text) in enumerate(sources.items()):
            db.execute("INSERT INTO snapshot_file_memberships VALUES(?,?,?)", ("fixture", path, str(i)))
            db.execute("INSERT INTO file_versions VALUES(?,?,?)", (str(i), json.dumps({"content": text}), "materialized_searchable"))
        index = r.RelationIndex(db, cache, "fixture")
        try:
            online = {"issue": "validation models.E028", "seeds": ["pkg/start.py"],
                      "seed_evidence": [{"path": "pkg/start.py", "source": sources["pkg/start.py"]}],
                      "cards": [index.card("pkg/other.py", ["validation"], {}, {})]}
            actions, count = index.actions(online)
            assert count == 2 and {a["path"] for a in actions} == {"pkg/bridge.py", "pkg/reverse.py"}
            assert {a["direction"] for a in actions} == {"imports", "imported_by"}
            for a in actions:
                assert a["source"] == sources[a["importer"]].splitlines()[a["line"]-1][:180]
            cid = next(a["id"] for a in actions if a["path"] == "pkg/bridge.py")
            reads, invalid = r.choose_actions({"actions": [{"id": cid}, {"id": True}, {"id": 99}]}, actions)
            assert reads == ["pkg/bridge.py"] and invalid == 2
            cards, inspected, reach = index.expansion(online, reads)
            assert cards[0] == online["cards"][0]
            assert set(c["path"] for c in cards) == {"pkg/other.py", "pkg/bridge.py", "pkg/target.py"}
            assert reach == {"pkg/bridge.py", "pkg/target.py"}
            assert "pkg/test_only.py" not in index.paths
            prompt, offered = r.action_prompt(online, actions)
            assert len(offered) == len(actions) and m.estimate(prompt) < 22000
            prompt, _ = r.final_prompt(online, inspected, cards)
            assert "Inspected files remain eligible" in prompt
            assert json.loads(prompt.split("\n", 1)[1])["inspected_code"] == inspected
            chosen, bad = m.selection({"files": [{"id": 2}, {"id": 3}]}, cards)
            assert chosen == ["pkg/bridge.py", "pkg/target.py"] and bad == 0
            target = {"files": ["pkg/start.py"], "gold_files": ["pkg/target.py"],
                      "gold_keys": [["pkg/target.py", "validate"]]}
            sets = r.outcome_sets(target, online, reads, reach, cards, chosen)
            assert sets["outside_base_selected_at5"] == ["pkg/target.py"]
            found = index.execute_queries([{"terms": "validation", "identifiers": ["models.E028"]}], online["seeds"])
            assert found[0] == "pkg/target.py"
            # Cache-only reconstruction must produce identical actions and graph.
            second = r.RelationIndex(db, cache, "fixture", readonly_cache=True)
            try:
                assert second.actions(online) == index.actions(online)
                assert second.links == index.links
            finally:
                second.close()
                del second
        finally:
            index.close()
            del index
    gc.collect()
    print("PASS real forward/reverse imports, second hop, test exclusion, source binding, strict IDs, common expansion, cache parity")


def artifacts(run_id):
    folder = r.BASE / run_id
    records = m.rows(folder / "rows.jsonl")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert sha256((folder / "run-source.py").read_bytes()).hexdigest() == manifest["source_sha256"]
    assert sha256((folder / "transport-source.py").read_bytes()).hexdigest() == manifest["transport_sha256"]
    originals, _, snapshots, _ = m.corpus()
    proof_count = final_count = 0
    events = m.rows(folder / "requests.jsonl")
    expected_requests = {e["request_id"] for e in events}
    assert len(expected_requests) == len(events)
    starts = m.rows(folder / "started.jsonl")
    assert {e["request_id"] for e in starts} == expected_requests
    event_lookup = {(e["iid"], e["stage"]): e for e in events}
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db:
        for number, row in enumerate(records, 1):
            iid = row["iid"]
            prepared = json.loads((folder / "inputs" / (iid+".json")).read_text(encoding="utf-8"))
            online = prepared["online"]
            assert not ({"gold_files", "gold_keys", "missed_files"} & online.keys())
            seeds = set(online["seeds"])
            assert seeds == set(originals[iid]["files"][:10])
            assert not seeds.intersection(a["path"] for a in prepared["actions"])
            source_cache, references = {}, {}
            def source_for(path):
                if path not in source_cache:
                    raw = db.execute("SELECT f.payload_json FROM snapshot_file_memberships m JOIN file_versions f "
                                     "USING(file_version_id) WHERE m.snapshot_id=? AND m.path=?",
                                     (snapshots[iid], path)).fetchone()[0]
                    source_cache[path] = json.loads(raw)["content"]
                return source_cache[path]
            for a in prepared["actions"]:
                path = a["importer"]
                if path not in references:
                    source_for(path)
                    package = m.Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
                    if path.endswith("/__init__.py"):
                        package = m.Repository.module(path)
                    references[path] = {}
                    for node in ast.walk(ast.parse(source_cache[path])):
                        for name in m.Repository.import_names(node, package):
                            references[path].setdefault(node.lineno, set()).add(name)
                text = source_cache[path]
                assert text.splitlines()[a["line"]-1][:180] == a["source"]
                assert a["name"] in references[path][a["line"]]
                assert {a["imported"], a["importer"]} == {a["from"], a["path"]}
                assert (a["importer"] == a["from"]) == (a["direction"] == "imports")
                proof_count += 1
            for arm, output in row.get("arms", {}).items():
                first = event_lookup[iid, arm+"_probe"]
                saved = json.loads((folder / "inputs" / (iid+"-"+arm+"_probe.json")).read_text(encoding="utf-8"))
                assert sha256(saved["prompt"].encode()).hexdigest() == first["prompt_sha256"]
                if first["status"] == "ok":
                    if arm == "relation":
                        reads, _ = r.choose_actions(m.json_object(first["text"]), prepared["actions"])
                        assert reads == output["reads"]
                saved = json.loads((folder / "inputs" / (iid+"-"+arm+"_select.json")).read_text(encoding="utf-8"))
                second = event_lookup[iid, arm+"_select"]
                assert sha256(saved["prompt"].encode()).hexdigest() == second["prompt_sha256"]
                cards = saved["cards"]
                assert cards[:len(online["cards"])] == online["cards"]
                assert len(cards) <= 96 and len({c["path"] for c in cards}) == len(cards)
                assert not seeds.intersection(c["path"] for c in cards)
                for inspected in saved["inspected"]:
                    lines = source_for(inspected["path"]).splitlines()
                    for numbered in inspected["source"].splitlines():
                        number_text, code = numbered.split(": ", 1)
                        assert code == lines[int(number_text)-1][:160]
                for card in cards:
                    if "new_edge" in card:
                        edge = card["new_edge"]
                        assert source_for(edge["importer"]).splitlines()[edge["line"]-1][:180] == edge["source"]
                if second["status"] == "ok":
                    chosen, invalid = m.selection(m.json_object(second["text"]), cards)
                    assert chosen == output["ranking"] and invalid == output["invalid_final_ids"]
                assert m.score(output["ranking"], originals[iid]) == output["metrics"]
                assert r.outcome_sets(originals[iid], online, output["reads"], set(saved["reachable"]),
                                      cards, output["ranking"]) == output["sets"]
                assert output["read_source_lines"] <= 42
                final_count += 1
            if number == 1 or number % 25 == 0 or number == len(records):
                gc.collect()
                m.coverage.memguard.check(2400, iid)
                print(f"audit {number}/{len(records)} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)}", flush=True)
    result = {"tasks": len(records), "source_witnesses_verified": proof_count,
              "final_decisions_replayed": final_count, "requests": len(events), "passed": True}
    m.save(folder / "verification.json", result)
    print(json.dumps(result))


def mechanical():
    folder=r.BASE/'20261119-mechanical36'
    primary=r.BASE/'20261119-qwen36'
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    for key,name in [('source_sha256','run-source.py'),('relation_sha256','relation-source.py'),('transport_sha256','transport-source.py')]:
        assert sha256((folder/name).read_bytes()).hexdigest()==manifest[key]
    pm=json.loads((primary/'manifest.json').read_text(encoding='utf-8'))
    assert pm['source_sha256']==manifest['relation_sha256'] and pm['transport_sha256']==manifest['transport_sha256']
    originals,_,snapshots,_=m.corpus()
    hashes={}
    prior_check=folder/'preparation-verification.json'
    if prior_check.exists():
        check=json.loads(prior_check.read_text(encoding='utf-8'))
        hashes=check['input_sha256']
        assert set(hashes)==set(manifest['iids'])
        for iid in manifest['iids']:
            assert sha256((folder/'inputs'/(iid+'.json')).read_bytes()).hexdigest()==hashes[iid]
    else:
        with closing(sqlite3.connect(m.coverage.PATHS.db,uri=True)) as db:
            for n,iid in enumerate(manifest['iids'],1):
                path=folder/'inputs'/(iid+'.json')
                saved=json.loads(path.read_text(encoding='utf-8'))
                original=json.loads((r.BASE/'20261119-offline299/inputs'/(iid+'.json')).read_text(encoding='utf-8'))
                assert saved['online']==original['online']
                assert saved['reads']==[a['path'] for a in original['actions'][:3]]
                assert saved['cards'][:len(original['online']['cards'])]==original['online']['cards']
                assert len(saved['cards'])<=96
                assert len({c['path'] for c in saved['cards']})==len(saved['cards'])
                assert not set(saved['reads']) & set(saved['online']['seeds'])
                assert not {'gold_files','gold_keys','missed_files'} & saved.keys()
                rendered,stripped=r.final_prompt(saved['online'],saved['inspected'],saved['cards'])
                assert rendered==saved['prompt'] and stripped==saved['stripped_lines']
                assert sha256(rendered.encode()).hexdigest()==saved['prompt_sha256']
                source_cache={}
                def source_for(path):
                    if path not in source_cache:
                        raw=db.execute('SELECT f.payload_json FROM snapshot_file_memberships m JOIN file_versions f '
                                       'USING(file_version_id) WHERE m.snapshot_id=? AND m.path=?',(snapshots[iid],path)).fetchone()[0]
                        source_cache[path]=json.loads(raw)['content']
                    return source_cache[path]
                assert sum(len(x['source'].splitlines()) for x in saved['inspected'])<=42
                for inspected in saved['inspected']:
                    lines=source_for(inspected['path']).splitlines()
                    for line in inspected['source'].splitlines():
                        number_text,text=line.split(': ',1)
                        assert text==lines[int(number_text)-1][:160]
                for card in saved['cards']:
                    if 'new_edge' in card:
                        edge=card['new_edge']
                        assert source_for(edge['importer']).splitlines()[edge['line']-1][:180]==edge['source']
                hashes[iid]=sha256(path.read_bytes()).hexdigest()
                gc.collect();m.coverage.memguard.check(2400,iid)
                if n==1 or n%12==0 or n==len(manifest['iids']):
                    print(f"mechanical-preparation {n}/{len(manifest['iids'])} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                          f"Pool._cache={len(m.coverage.Pool._cache)}",flush=True)
        m.save(prior_check,{'tasks':len(hashes),'passed':True,'input_sha256':hashes})
    records=m.rows(folder/'rows.jsonl')
    if not records:
        print(f"PASS {len(hashes)} mechanical inputs, source lines, policy, prompt identities, source hashes")
        return
    assert {x['iid'] for x in records}==set(manifest['iids'])
    own=m.rows(folder/'requests.jsonl');shared=m.rows(primary/'requests.jsonl')
    assert {e['request_id'] for e in own}=={e['request_id'] for e in m.rows(folder/'started.jsonl')}
    for row in records:
        iid=row['iid'];saved=json.loads((folder/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))
        event=row['event'];source=row['reply_source']
        candidates=shared if source['kind']=='shared' else own
        assert event in candidates and event['request_id']==source['request_id']
        assert event['iid']==iid and event['prompt_sha256']==saved['prompt_sha256']
        if source['kind']=='shared':
            before=json.loads((primary/'inputs'/(iid+'-'+event['stage']+'.json')).read_text(encoding='utf-8'))
            assert before['prompt']==saved['prompt']
        if event['status']=='ok':
            ranking,invalid=m.selection(m.json_object(event['text']),saved['cards'])
            assert ranking==row['ranking'] and invalid==row['invalid_ids']
        seeds=set(originals[iid]['files'][:10]);targets=set(originals[iid]['gold_files'])-seeds
        for k in m.KS:
            prefix=row['ranking'][:k]
            assert row['metrics'][str(k)]=={'files':len(targets&set(prefix)),
                'functions':sum(key[0] not in seeds and key[0] in prefix for key in originals[iid]['gold_keys']),
                'added':len(prefix)}
        assert row['sets']==r.outcome_sets(originals[iid],saved['online'],saved['reads'],set(saved['reachable']),saved['cards'],row['ranking'])
    result={'tasks':len(records),'actual_new_requests':len(own),
            'shared_replies':sum(x['reply_source']['kind']=='shared' for x in records),'passed':True}
    m.save(folder/'verification.json',result)
    print(json.dumps(result))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-id")
    p.add_argument("--mechanical",action="store_true")
    args = p.parse_args()
    m.coverage.memguard.watch(2400)
    synthetic()
    if args.run_id:
        artifacts(args.run_id)
    if args.mechanical:
        mechanical()
