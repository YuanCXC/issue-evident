"""055 efficiency control: first three frozen actions, one final Qwen choice.

Prepare source without labels. Reuse only identical same-task final prompts from
the frozen two-arm experiment; matching failed outcomes are never retransmitted.
"""
from __future__ import annotations
import argparse
from contextlib import closing
from datetime import datetime, timezone
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import time
import warnings

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('relation055_mechanical',ROOT/'scripts/2026-11-19-relation-jump.py')
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
m=r.m
OUT=r.BASE/'20261119-mechanical36'
PRIMARY=r.BASE/'20261119-qwen36'
OFFLINE=r.BASE/'20261119-offline299'


def summary(records, groups):
    actual=m.rows(OUT/'requests.jsonl')
    result={'tasks':len(records),'logical_model_calls':len(records),'actual_new_requests':len(actual),
            'reused_outcomes':sum(x['reply_source']['kind']=='shared' for x in records),
            'actual_new_known_tokens':sum((e.get('prompt_tokens') or 0)+(e.get('completion_tokens') or 0) for e in actual),
            'actual_new_usage_not_returned':sum(e.get('prompt_tokens') is None for e in actual),
            'groups':{}}
    for name,ids in groups.items():
        rs=[x for x in records if x['iid'] in ids]
        result['groups'][name]={'tasks':len(rs),
            'at':{str(k):{key:sum(x['metrics'][str(k)][key] for x in rs) for key in ('files','functions','added')} for k in m.KS},
            'known_method_tokens':sum((x['event'].get('prompt_tokens') or 0)+(x['event'].get('completion_tokens') or 0) for x in rs),
            'method_usage_not_returned':sum(x['event'].get('prompt_tokens') is None for x in rs),
            'source_api_latency_s':round(sum(x['event']['latency_s'] for x in rs),3),
            'failures':sum(bool(x['error']) for x in rs),
            'sets':{key:sum(len(x['sets'][key]) for x in rs) for key in
                    ('base_hits','read_hits','reachable_hits','shown_hits','selected_hits_at5','outside_base_shown','outside_base_selected_at5')}}
    m.save(OUT/'summary.json',result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('prepare','model'))
    args=p.parse_args()
    m.coverage.memguard.watch(2400)
    warnings.filterwarnings('ignore',category=SyntaxWarning)
    originals,issues,snapshots,_=m.corpus()
    groups=r.cohorts(originals)
    OUT.mkdir(exist_ok=True)
    (OUT/'inputs').mkdir(exist_ok=True)
    manifest={'experiment':'055-relation-jump','arm':'mechanical','model':m.MODEL,
        'iids':groups['union'],'groups':groups,'policy':'First 3 frozen actions; same read/expand/select; one logical model call',
        'source_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
        'relation_sha256':sha256((ROOT/'scripts/2026-11-19-relation-jump.py').read_bytes()).hexdigest(),
        'transport_sha256':sha256((ROOT/'scripts/2026-11-19-cross-file-search.py').read_bytes()).hexdigest(),
        'primary_manifest_sha256':sha256((PRIMARY/'manifest.json').read_bytes()).hexdigest(),
        'settings':{'temperature':0.3,'thinking':False,'max_output':1536,'input_cap':22000},
        'reuse_rule':'Same iid and exact prompt hash, same source/settings. Reuse failed matching outcomes without retransmitting.'}
    r.persist(OUT/'manifest.json',manifest)
    for name,source in [('run-source.py',Path(__file__)),
                        ('relation-source.py',ROOT/'scripts/2026-11-19-relation-jump.py'),
                        ('transport-source.py',ROOT/'scripts/2026-11-19-cross-file-search.py')]:
        dest=OUT/name
        if dest.exists():
            assert dest.read_bytes()==source.read_bytes()
        else:
            dest.write_bytes(source.read_bytes())
    if args.mode=='prepare':
        cache_path=OUT/'derived-cache.sqlite3'
        cache_spec=json.loads((OUT/'control-spec.json').read_text(encoding='utf-8'))
        with cache_path.open('rb') as handle:
            import hashlib
            assert hashlib.file_digest(handle,'sha256').hexdigest()==cache_spec['cache_sha256']
        done={x['iid']:x for x in m.rows(OUT/'preparation-rows.jsonl')}
        started=time.monotonic()
        with closing(sqlite3.connect(m.coverage.PATHS.db,uri=True)) as db, \
                closing(sqlite3.connect(cache_path.resolve().as_uri()+'?mode=ro',uri=True)) as cache:
            for n,iid in enumerate(groups['union'],1):
                if iid in done:
                    continue
                saved=json.loads((OFFLINE/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))
                online=saved['online']
                assert online['issue']==issues[iid]['problem_statement']
                identity=db.execute('SELECT repo,base_commit FROM snapshots WHERE snapshot_id=?',(snapshots[iid],)).fetchone()
                assert identity==(issues[iid]['repo'],issues[iid]['base_commit'])
                index=r.RelationIndex(db,cache,snapshots[iid],True)
                try:
                    reads=[a['path'] for a in saved['actions'][:3]]
                    cards,inspected,reachable=index.expansion(online,reads)
                    prompt,stripped=r.final_prompt(online,inspected,cards)
                    r.persist(OUT/'inputs'/(iid+'.json'),{'online':online,'reads':reads,'cards':cards,
                        'inspected':inspected,'reachable':sorted(reachable),'prompt':prompt,
                        'prompt_sha256':sha256(prompt.encode()).hexdigest(),'stripped_lines':stripped})
                    row={'iid':iid,'reads':reads,'estimate':m.estimate(prompt)}
                    m.append(OUT/'preparation-rows.jsonl',row);done[iid]=row
                finally:
                    index.close();del index;gc.collect()
                m.coverage.memguard.check(2400,iid)
                if n==1 or n%6==0 or n==len(groups['union']):
                    print(f"prepare {n}/{len(groups['union'])} rss={m.coverage.memguard.rss_mb():.0f}MiB "
                          f"Pool._cache={len(m.coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s",flush=True)
        assert cache_path.resolve().parent==OUT.resolve() and OUT.resolve().is_relative_to(r.BASE.resolve())
        cache_path.unlink()
        m.save(OUT/'preparation-summary.json',{'tasks':len(done),'model_calls':0,
            'max_estimate':max(x['estimate'] for x in done.values()),'elapsed_s':round(time.monotonic()-started,3)})
        return
    assert json.loads((PRIMARY/'summary.json').read_text(encoding='utf-8'))['tasks']==len(groups['union'])
    assert len(m.rows(PRIMARY/'rows.jsonl'))==len(groups['union']), 'Primary comparison must finish first'
    prior=m.rows(PRIMARY/'requests.jsonl')
    done={x['iid']:x for x in m.rows(OUT/'rows.jsonl')}
    client=m.Client(OUT)
    started=time.monotonic()
    for number,iid in enumerate(groups['union'],1):
        if iid in done:
            continue
        prepared=json.loads((OUT/'inputs'/(iid+'.json')).read_text(encoding='utf-8'))
        digest=sha256(prepared['prompt'].encode()).hexdigest()
        assert digest==prepared['prompt_sha256']
        matches=[e for e in prior if e['iid']==iid and e['stage'].endswith('_select') and e['prompt_sha256']==digest]
        ranking=[];invalid=0;error=None
        if matches:
            # An already observed realization of exactly the same model input.
            event=next((e for e in matches if e['status']=='ok'),matches[0])
            source={'kind':'shared','run':PRIMARY.name,'request_id':event['request_id']}
            if event['status']=='ok':
                try:
                    ranking,invalid=m.selection(m.json_object(event['text']),prepared['cards'])
                except ValueError as exc:
                    error=str(exc)
            else:
                error='Shared terminal failure: '+event['status']
        else:
            source={'kind':'new','run':OUT.name}
            try:
                parsed=client.request(iid,'mechanical_select',prepared['prompt'])
                ranking,invalid=m.selection(parsed,prepared['cards'])
            except (RuntimeError,ValueError) as exc:
                error=str(exc)
                if client.events and client.events[-1].get('http') in (401,402,403,404):
                    raise
            events=[e for e in client.events if e['iid']==iid and e['stage']=='mechanical_select']
            event=events[-1]
            source['request_id']=event['request_id']
        assert event['prompt_sha256']==digest
        # Labels enter only after the final choice and are never put in inputs.
        row={'iid':iid,'reads':prepared['reads'],'ranking':ranking,'invalid_ids':invalid,'error':error,
            'metrics':m.score(ranking,originals[iid]),'reply_source':source,'event':event,
            'sets':r.outcome_sets(originals[iid],prepared['online'],prepared['reads'],set(prepared['reachable']),prepared['cards'],ranking)}
        m.append(OUT/'rows.jsonl',row);done[iid]=row
        gc.collect();m.coverage.memguard.check(2400,iid)
        print(f"{number}/{len(groups['union'])} {iid} source={source['kind']} "
              f"rss={m.coverage.memguard.rss_mb():.0f}MiB Pool._cache={len(m.coverage.Pool._cache)} "
              f"elapsed={time.monotonic()-started:.1f}s",flush=True)
        summary(list(done.values()),groups)
    client.close()
    result=summary([done[i] for i in groups['union']],groups)
    result['actual_followup_wall_s']=round(time.monotonic()-started,3)
    m.save(OUT/'summary.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='groups'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
