"""055 prompt preflight and post-decision loss/cost analysis; never calls an API."""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import gc
import importlib.util
import json
from math import comb
import re
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("relation055_analysis", ROOT / "scripts/2026-11-19-relation-jump.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
m = r.m


def preflight(offline):
    originals, _, snapshots, _ = m.corpus()
    groups = r.cohorts(originals)
    out = r.BASE / "20261119-preflight"
    out.mkdir(exist_ok=True)
    cache_path = (r.BASE / offline / "derived-cache.sqlite3").resolve()
    done = {x["iid"]: x for x in m.rows(out / "rows.jsonl")}
    begin = time.monotonic()
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db, \
            closing(sqlite3.connect(cache_path.as_uri()+"?mode=ro", uri=True)) as cache:
        for n, iid in enumerate(groups["union"], 1):
            if iid in done:
                continue
            saved = json.loads((r.BASE / offline / "inputs" / (iid+".json")).read_text(encoding="utf-8"))
            online = saved["online"]
            index = r.RelationIndex(db, cache, snapshots[iid], readonly_cache=True)
            try:
                actions = saved["actions"]
                # Fixed zero-call reference: first three offered actions.
                mechanical = [a["path"] for a in actions[:3]]
                cards, inspected, reach = index.expansion(online, mechanical)
                prompt, stripped = r.final_prompt(online, inspected, cards)
                sets = r.outcome_sets(originals[iid], online, mechanical, reach, cards, [])
                # Stress a different legitimate read set: longest offered source windows.
                terms = m.coverage.tokenize_text(online["issue"])
                lengths = {a["path"]: len(m.ENCODING.encode_ordinary(index.evidence(a["path"], terms, 2))) for a in actions}
                longest = sorted(lengths, key=lambda p: (-lengths[p], p))[:3]
                cs, ins, _ = index.expansion(online, longest)
                stressed, stressed_strip = r.final_prompt(online, ins, cs)
                # Independently verify existing S0 graph in one repository from each family.
                graph_parity = None
                if iid in (groups["fresh24"][0], "django__django-15213", "sympy__sympy-19007"):
                    repo, commit = db.execute("SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?", (snapshots[iid],)).fetchone()
                    original = m.Repository(db, snapshots[iid], repo, commit)
                    allowed = set(index.paths)
                    assert all(index.links[p] == original.file_imports[p] & allowed for p in allowed)
                    del original
                    graph_parity = True
                row = {"iid": iid, "mechanical_reads": mechanical, "mechanical_sets": sets,
                       "final_estimate": m.estimate(prompt), "stripped": stripped,
                       "stress_estimate": m.estimate(stressed), "stress_stripped": stressed_strip,
                       "s0_full_graph_parity": graph_parity}
                m.append(out / "rows.jsonl", row)
                done[iid] = row
            finally:
                index.close()
                del index
                gc.collect()
            m.coverage.memguard.check(2400, iid)
            if n == 1 or n % 6 == 0 or n == len(groups["union"]):
                print(f"preflight {n}/{len(groups['union'])} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-begin:.1f}s", flush=True)
    result = {"tasks": len(done), "model_calls": 0,
              "max_final_estimate": max(x["final_estimate"] for x in done.values()),
              "max_stress_estimate": max(x["stress_estimate"] for x in done.values()),
              "s0_full_graph_parity_cases": [x["iid"] for x in done.values() if x["s0_full_graph_parity"]],
              "groups": {name: {"tasks": len(ids),
                  "mechanical_reachable_targets": sum(len(done[i]["mechanical_sets"]["reachable_hits"]) for i in ids),
                  "mechanical_shown_targets": sum(len(done[i]["mechanical_sets"]["shown_hits"]) for i in ids)}
                         for name, ids in groups.items()}}
    m.save(out / "summary.json", result)
    print(json.dumps(result), flush=True)


def analyze(offline, model):
    off = m.rows(r.BASE / offline / "rows.jsonl")
    rows = m.rows(r.BASE / model / "rows.jsonl")
    events = m.rows(r.BASE / model / "requests.jsonl")
    originals, _, _, _ = m.corpus()
    groups = r.cohorts(originals)
    old = {x["iid"]: x for x in m.rows(r.FROZEN / "rows.jsonl")}
    result = {"offline_tasks": len(off), "model_tasks": len(rows), "offline": {}, "groups": {}, "per_case": []}
    for key, directory in (("bridge_reference", "20261119-bridge-reference"),
                           ("view_size_only", "20261119-view-size")):
        reference=r.BASE/directory/'summary.json'
        if reference.exists():
            result[key]=json.loads(reference.read_text(encoding='utf-8'))
    if events:
        result["request_accounting"] = {"requests": len(events),
            "known_prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in events),
            "known_completion_tokens": sum(e.get("completion_tokens") or 0 for e in events),
            "usage_not_returned": sum(e.get("prompt_tokens") is None for e in events),
            "request_span_s": round((max(datetime.fromisoformat(e["finished_at"]) for e in events)-
                                     min(datetime.fromisoformat(e["sent_at"]) for e in events)).total_seconds(),3)}
    for key in ("full_graph_hits", "offered_action_hits", "offered_action_reachable_hits", "base_hits"):
        result["offline"][key] = sum(len(x[key]) for x in off)
    result["offline"].update(missed_files=sum(x["missed_files"] for x in off),
        median_neighbors=__import__('statistics').median(x["neighbor_count"] for x in off),
        median_action_estimate=__import__('statistics').median(x["action_estimate"] for x in off),
        max_action_estimate=max(x["action_estimate"] for x in off))
    for row in rows:
        record = {"iid": row["iid"], "missed_files": row["missed_files"], "arms": {}}
        offered = set(row["offered_action_reachable_hits"])
        for arm, output in row["arms"].items():
            sets = output["sets"]
            loss = {}
            for target in sets["missed_files"]:
                if target in sets["selected_hits_at5"]:
                    where = "selected"
                elif target in sets["shown_hits"]:
                    where = "final_selection"
                elif target in sets["reachable_hits"]:
                    where = "expansion_truncation"
                elif arm == "relation":
                    where = "action_selection" if target in offered else "action_proposal"
                else:
                    where = "probe_or_search_not_reached"
                loss[target] = where
            record["arms"][arm] = {"reads": output["reads"], "sets": sets, "loss": loss,
                                   "errors": output["errors"], "at5": output["metrics"]["5"]}
        result["per_case"].append(record)
    for name, ids in groups.items():
        chosen = [x for x in rows if x["iid"] in ids]
        paired = {"wins": 0, "losses": 0, "ties": 0, "differences": []}
        for x in chosen:
            d=x["arms"]["relation"]["metrics"]["5"]["files"]-x["arms"]["free"]["metrics"]["5"]["files"]
            paired["wins" if d>0 else "losses" if d<0 else "ties"] += 1
            if d:
                paired["differences"].append({"iid": x["iid"], "relation_minus_free": d})
        g = {"tasks": len(chosen), "missed_files": sum(x["missed_files"] for x in chosen),
             "paired_at5": paired, "function_first_at5": sum(old[x["iid"]]["metrics"]["function_first"]["5"]["files"] for x in chosen),
             "fusion_at5": sum(old[x["iid"]]["metrics"]["fusion"]["5"]["files"] for x in chosen), "arms": {}}
        for arm in r.ARMS:
            outputs = [x["arms"][arm] for x in chosen]
            es = [e for e in events if e["iid"] in ids and e["stage"].startswith(arm+"_")]
            counts = {}
            for case in result["per_case"]:
                if case["iid"] in ids:
                    for where in case["arms"][arm]["loss"].values():
                        counts[where] = counts.get(where,0)+1
            hit_ids = {x["iid"] for x in chosen if not x["missed_files"]}
            hit_cost = sum((e.get("prompt_tokens") or 0)+(e.get("completion_tokens") or 0) for e in es if e["iid"] in hit_ids)
            g["arms"][arm] = {"recovered_files_at5": sum(x["metrics"]["5"]["files"] for x in outputs),
                "covered_functions_at5": sum(x["metrics"]["5"]["functions"] for x in outputs),
                "requests": len(es), "known_tokens": sum((e.get("prompt_tokens") or 0)+(e.get("completion_tokens") or 0) for e in es),
                "usage_not_returned": sum(e.get("prompt_tokens") is None for e in es),
                "api_latency_s": round(sum(e["latency_s"] for e in es),3),
                "read_files": sum(len(x["reads"]) for x in outputs), "loss_counts": counts,
                "direct_read_targets": sum(len(x["sets"]["read_hits"]) for x in outputs),
                "read_frontier_targets": sum(len(x["sets"]["reachable_hits"]) for x in outputs),
                "shown_targets": sum(len(x["sets"]["shown_hits"]) for x in outputs),
                "before_extra_cap_targets": sum(len(set(x['sets']['base_hits'])|set(x['sets']['reachable_hits'])) for x in outputs),
                "outside_base_shown": sum(len(x["sets"]["outside_base_shown"]) for x in outputs),
                "initial_hit_tasks": len(hit_ids), "initial_hit_known_tokens": hit_cost,
                "outside_base_selected_at5": sum(len(x["sets"]["outside_base_selected_at5"]) for x in outputs)}
        result["groups"][name] = g
    mechanical_folder=r.BASE/'20261119-mechanical36'
    mechanical_rows=m.rows(mechanical_folder/'rows.jsonl')
    if len(mechanical_rows)==len(groups['union']):
        mechanical_events=m.rows(mechanical_folder/'requests.jsonl')
        result['mechanical_control']=json.loads((mechanical_folder/'summary.json').read_text(encoding='utf-8'))
        by_id={x['iid']:x for x in rows}
        for name,ids in groups.items():
            selected=[x for x in mechanical_rows if x['iid'] in ids]
            hit_ids={x['iid'] for x in selected if not (set(originals[x['iid']]['gold_files'])-set(originals[x['iid']]['files'][:10]))}
            arm={'recovered_files_at5':sum(x['metrics']['5']['files'] for x in selected),
                'covered_functions_at5':sum(x['metrics']['5']['functions'] for x in selected),
                'logical_calls':len(selected),
                'actual_new_requests':sum(e['iid'] in ids for e in mechanical_events),
                'known_tokens':sum((x['event'].get('prompt_tokens') or 0)+(x['event'].get('completion_tokens') or 0) for x in selected),
                'usage_not_returned':sum(x['event'].get('prompt_tokens') is None for x in selected),
                'read_files':sum(len(x['reads']) for x in selected),'initial_hit_tasks':len(hit_ids),
                'initial_hit_known_tokens':sum((x['event'].get('prompt_tokens') or 0)+(x['event'].get('completion_tokens') or 0) for x in selected if x['iid'] in hit_ids),
                'direct_read_targets':sum(len(x['sets']['read_hits']) for x in selected),
                'read_frontier_targets':sum(len(x['sets']['reachable_hits']) for x in selected),
                'shown_targets':sum(len(x['sets']['shown_hits']) for x in selected),
                'before_extra_cap_targets':sum(len(set(x['sets']['base_hits'])|set(x['sets']['reachable_hits'])) for x in selected),
                'outside_base_shown':sum(len(x['sets']['outside_base_shown']) for x in selected),
                'outside_base_selected_at5':sum(len(x['sets']['outside_base_selected_at5']) for x in selected)}
            result['groups'][name]['arms']['mechanical']=arm
            for reference in r.ARMS:
                diffs=[]
                for x in selected:
                    before=json.loads((r.BASE/model/'inputs'/(x['iid']+'-'+reference+'_select.json')).read_text(encoding='utf-8'))
                    diffs.append({'iid':x['iid'],
                        'delta':x['metrics']['5']['files']-by_id[x['iid']]['arms'][reference]['metrics']['5']['files'],
                        'same_final_prompt':__import__('hashlib').sha256(before['prompt'].encode()).hexdigest()==x['event']['prompt_sha256']})
                result['groups'][name]['mechanical_vs_'+reference]={'wins':sum(x['delta']>0 for x in diffs),
                    'losses':sum(x['delta']<0 for x in diffs),'ties':sum(x['delta']==0 for x in diffs),
                    'differences':[x for x in diffs if x['delta']]}
        all_events=events+mechanical_events
        result['actual_total_accounting']={'requests':len(all_events),
            'known_prompt_tokens':sum(e.get('prompt_tokens') or 0 for e in all_events),
            'known_completion_tokens':sum(e.get('completion_tokens') or 0 for e in all_events),
            'usage_not_returned':sum(e.get('prompt_tokens') is None for e in all_events),
            'request_span_s':round((max(datetime.fromisoformat(e['finished_at']) for e in all_events)-
                                    min(datetime.fromisoformat(e['sent_at']) for e in all_events)).total_seconds(),3)}
    m.save(r.BASE / model / "comparison.json", result)
    # Per-arm checkpoints contain post-decision scores, not online inputs. Move
    # them to the output layer at closeout; inference never reads these files.
    folder = (r.BASE / model).resolve()
    decisions = folder / "decisions"
    decisions.mkdir(exist_ok=True)
    for source in (folder / "inputs").glob("*-decision.json"):
        destination = decisions / source.name
        assert source.resolve().parent == folder / "inputs"
        assert destination.resolve().parent == decisions
        if destination.exists():
            assert destination.read_bytes() == source.read_bytes()
            source.unlink()
        else:
            source.rename(destination)
    print(json.dumps({k:v for k,v in result.items() if k!='per_case'},ensure_ascii=False,indent=2))


def boundary(offline):
    folder=r.BASE/ offline
    cases=[x for x in m.rows(folder/'rows.jsonl') if x['full_graph_hits']!=x['offered_action_reachable_hits']]
    _,_,snapshots,_=m.corpus()
    results=[]
    with closing(sqlite3.connect(m.coverage.PATHS.db,uri=True)) as db, \
            closing(sqlite3.connect((folder/'derived-cache.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as cache:
        for row in cases:
            iid=row['iid']
            online=json.loads((folder/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))['online']
            index=r.RelationIndex(db,cache,snapshots[iid],True)
            try:
                neighbors=set().union(*(index.links[p] for p in online['seeds']))-set(online['seeds'])
                ordered=index.rank(m.coverage.tokenize_text(online['issue']),online['seeds'],neighbors)
                ranks={p:i for i,p in enumerate(ordered,1)}
                for target in set(row['full_graph_hits'])-set(row['offered_action_reachable_hits']):
                    bridges=(index.links[target]&neighbors)|({target} if target in neighbors else set())
                    best=sorted(bridges,key=lambda p:ranks[p])
                    results.append({'iid':iid,'target':target,'action_cap':64,
                        'minimum_bridge_rank':min(ranks[p] for p in bridges),'possible_bridges':len(bridges),
                        'best_bridges':[{'path':p,'rank':ranks[p]} for p in best[:5]]})
            finally:
                index.close()
                del index
                gc.collect()
            m.coverage.memguard.check(2400,iid)
            print(f"boundary {iid} rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)}")
    m.save(folder/'action-boundary-audit.json',results)
    print(json.dumps(results,ensure_ascii=False))


def compact(offline):
    """Zero-call size audit of removing two reconstructible endpoint fields."""
    out = r.BASE / "20261119-view-size"
    out.mkdir(exist_ok=True)
    records = []
    for row in m.rows(r.BASE / offline / "rows.jsonl"):
        prepared = json.loads((r.BASE / offline / "inputs" / (row["iid"]+".json")).read_text(encoding="utf-8"))
        actions = []
        for original in prepared["actions"]:
            action = {k:v for k,v in original.items() if k not in ("importer", "imported")}
            importer, imported = (action["from"],action["path"]) if action["direction"]=="imports" else (action["path"],action["from"])
            assert importer==original["importer"] and imported==original["imported"]
            actions.append(action)
        prompt, offered = r.action_prompt(prepared["online"], actions)
        assert len(offered)==len(actions)
        records.append({"iid":row["iid"],"original":prepared["action_estimate"],
                        "compact":m.estimate(prompt),"reconstructible_fields_verified":True})
    m.save(out / "rows.json", records)
    result = {"tasks":len(records),"model_calls":0,
        "original_total_estimate":sum(x["original"] for x in records),
        "compact_total_estimate":sum(x["compact"] for x in records),
        "saved_estimate":sum(x["original"]-x["compact"] for x in records),
        "limitation":"Size only; not used in the frozen model comparison. Model behavior after field removal remains untested."}
    result["saved_fraction"]=result["saved_estimate"]/result["original_total_estimate"]
    m.save(out / "summary.json",result)
    print(json.dumps(result))


def bridge_reference(offline):
    """Posthoc reachability references; no final-selector or random-model calls."""
    originals,_,snapshots,_=m.corpus()
    groups=r.cohorts(originals)
    folder=r.BASE/ offline
    out=r.BASE/'20261119-bridge-reference'
    out.mkdir(exist_ok=True)
    done={x['iid']:x for x in m.rows(out/'rows.jsonl')}
    cases=[i for i in groups['union'] if set(originals[i]['gold_files'])-set(originals[i]['files'][:10])]
    with closing(sqlite3.connect(m.coverage.PATHS.db,uri=True)) as db, \
            closing(sqlite3.connect((folder/'derived-cache.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as cache:
        for number,iid in enumerate(cases,1):
            if iid in done:
                continue
            saved=json.loads((folder/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))
            online,actions=saved['online'],saved['actions']
            index=r.RelationIndex(db,cache,snapshots[iid],True)
            try:
                targets=set(originals[iid]['gold_files'])-set(online['seeds'])
                base={c['path'] for c in online['cards']}
                n=len(actions);k=min(3,n);details=[]
                for target in sorted(targets):
                    good=[a for a in actions if a['path']==target or target in index.links[a['path']]]
                    b=len(good)
                    probability=(1-(comb(n-b,k) if n-b>=k else 0)/comb(n,k)) if k else 0.0
                    details.append({'target':target,'outside_base':target not in base,
                        'offered_actions':n,'good_actions':b,'minimum_action_id':min((a['id'] for a in good),default=None),
                        'mechanical_top3_reaches':any(a['id']<=3 for a in good),
                        'uniform_random3_expected_reach':probability})
                row={'iid':iid,'targets':details}
                m.append(out/'rows.jsonl',row);done[iid]=row
            finally:
                index.close();del index;gc.collect()
            m.coverage.memguard.check(2400,iid)
            print(f"bridge-reference {number}/{len(cases)} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                  f"Pool._cache={len(m.coverage.Pool._cache)}",flush=True)
    result={'model_calls':0,'scope':'Exploratory probe reachability only; random reference is analytic, not final file selection.',
        'groups':{name:{'missed_files':sum(len(done[i]['targets']) for i in ids if i in done),
            'mechanical_top3_reaches':sum(t['mechanical_top3_reaches'] for i in ids if i in done for t in done[i]['targets']),
            'random3_expected_reaches':sum(t['uniform_random3_expected_reach'] for i in ids if i in done for t in done[i]['targets']),
            'outside_base_random3_expected_reaches':sum(t['uniform_random3_expected_reach'] for i in ids if i in done for t in done[i]['targets'] if t['outside_base'])}
                  for name,ids in groups.items()}}
    m.save(out/'summary.json',result)
    print(json.dumps(result),flush=True)


def binding_audit(model):
    """Numeric validity and explicit path mentions are separate observations."""
    folder=r.BASE/model
    records=[]
    for event in m.rows(folder/'requests.jsonl'):
        if event['stage']!='relation_probe' or event['status']!='ok':
            continue
        saved=json.loads((folder/'inputs'/(event['iid']+'.json')).read_text(encoding='utf-8'))
        actions=saved['actions'];by_id={a['id']:a for a in actions};targets={a['path']:a['id'] for a in actions}
        values=m.json_object(event['text']).get('actions',[])
        schema_error=not isinstance(values,list)
        if schema_error:
            values=[]
        ids=[a.get('id') if isinstance(a,dict) else a for a in values[:3]]
        flags=[]
        for value in values[:3]:
            cid=value.get('id') if isinstance(value,dict) else None
            if not isinstance(cid,int) or isinstance(cid,bool) or cid not in by_id:
                continue
            selected=by_id[value['id']]
            reason=str(value.get('reason',''))
            mentioned=set(re.findall(r'(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.py',reason))
            other=(mentioned & targets.keys())-{selected['path'],selected['from']}
            if other:
                flags.append({'id':value['id'],'bound_target':selected['path'],'bound_from':selected['from'],
                              'other_offered_targets_mentioned':[{'path':p,'id':targets[p]} for p in sorted(other)],
                              'reason':reason})
        records.append({'iid':event['iid'],'returned_ids':ids,
            'schema_error':schema_error,
            'sequential_1_to_n':bool(ids) and ids==list(range(1,len(ids)+1)),
            'potential_path_alignment_flags':flags})
    result={'responses':len(records),'sequential_1_to_n':sum(x['sequential_1_to_n'] for x in records),
        'responses_with_potential_alignment_flags':sum(bool(x['potential_path_alignment_flags']) for x in records),
        'limitation':'Sequential IDs can be legitimate top-ranked choices. Mentioning another path can be contextual. Flags require manual reading and do not establish hidden intent.',
        'rows':records}
    m.save(folder/'binding-audit.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=False))


def query_audit(model):
    """Replay free retrieval without any graph cache; distinguish discovery/read caps."""
    originals,_,snapshots,_=m.corpus()
    out=r.BASE/'20261119-query-audit'
    out.mkdir(exist_ok=True)
    done={x['iid']:x for x in m.rows(out/'rows.jsonl')}
    cases=[x for x in m.rows(r.BASE/model/'rows.jsonl') if x['missed_files']]
    with closing(sqlite3.connect(m.coverage.PATHS.db,uri=True)) as db:
        for n,row in enumerate(cases,1):
            iid=row['iid']
            if iid in done:
                continue
            online=json.loads((r.BASE/model/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))['online']
            index=SimpleNamespace(source={},paths=[],positions={})
            counts=[];lengths=[]
            try:
                for path,raw in db.execute('SELECT m.path,f.payload_json FROM snapshot_file_memberships m '
                    'JOIN file_versions f USING(file_version_id) WHERE m.snapshot_id=? '
                    "AND f.status='materialized_searchable' AND m.path LIKE '%.py' ORDER BY m.path",(snapshots[iid],)):
                    if m.coverage._is_test_path(path):
                        continue
                    text=json.loads(raw).get('content')
                    if isinstance(text,str):
                        index.source[path]=text;index.paths.append(path)
                        terms=m.coverage.tokenize_text(text);counts.append(Counter(terms));lengths.append(max(1,len(terms)))
                index.positions={p:i for i,p in enumerate(index.paths)}
                index.bm25=m.coverage.BM25(counts,lengths)
                ranking=m.Index.execute_queries(index,row['arms']['free']['queries'],online['seeds'])
                assert ranking[:3]==row['arms']['free']['reads'], 'Free execution diverged on replay'
                targets=set(originals[iid]['gold_files'])-set(online['seeds'])
                details=[{'target':p,'query_rank':ranking.index(p)+1 if p in ranking else None,
                    'read_directly':p in row['arms']['free']['sets']['read_hits'],
                    'read_frontier_reached':p in row['arms']['free']['sets']['reachable_hits'],
                    'finally_shown':p in row['arms']['free']['sets']['shown_hits'],
                    'selected_at5':p in row['arms']['free']['sets']['selected_hits_at5']} for p in sorted(targets)]
                result={'iid':iid,'top80':ranking,'targets':details}
                m.append(out/'rows.jsonl',result);done[iid]=result
            finally:
                index.source.clear();index.paths.clear();index.positions.clear();index.bm25=None
                counts.clear();lengths.clear();del index;gc.collect()
            m.coverage.memguard.check(2400,iid)
            print(f"query-audit {n}/{len(cases)} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                  f"Pool._cache={len(m.coverage.Pool._cache)}",flush=True)
    result={'tasks':len(done),'model_calls':0,'top3_replay_exact':True,
        'target_instances':sum(len(x['targets']) for x in done.values()),
        'targets_in_top80':sum(t['query_rank'] is not None for x in done.values() for t in x['targets']),
        'targets_directly_read':sum(t['read_directly'] for x in done.values() for t in x['targets']),
        'retrieved_but_not_read_or_shown':[{'iid':x['iid'],**t} for x in done.values() for t in x['targets']
                                        if t['query_rank'] is not None and not t['read_directly'] and not t['finally_shown']]}
    m.save(out/'summary.json',result)
    print(json.dumps(result),flush=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("preflight","analyze","boundary","compact","bridge-reference","binding","query-audit"))
    p.add_argument("--offline-id",default="20261119-offline299")
    p.add_argument("--model-id",default="20261119-qwen36")
    args=p.parse_args()
    m.coverage.memguard.watch(2400)
    if args.mode=='preflight':
        preflight(args.offline_id)
    elif args.mode=='boundary':
        boundary(args.offline_id)
    elif args.mode=='compact':
        compact(args.offline_id)
    elif args.mode=='bridge-reference':
        bridge_reference(args.offline_id)
    elif args.mode=='binding':
        binding_audit(args.model_id)
    elif args.mode=='query-audit':
        query_audit(args.model_id)
    else:
        analyze(args.offline_id,args.model_id)
