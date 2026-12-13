"""218. Run --smoke or launch without arguments for resumable full factorial."""
import gc, hashlib, json, random, runpy, sqlite3, sys, time
from collections import Counter
from pathlib import Path
import psutil

here = Path(__file__).resolve()
root = here.parents[1]
m = runpy.run_path(str(here.with_name('2026-11-23-dir-import-downstream.py')))
s = runpy.run_path(str(here.with_name('2026-11-26-s3-multiquery-rerank.py')))
P, W, C = (m[k] for k in ('P0','P1','coverage'))
import memguard
memguard.watch(1600)
runs = root/'runs/s3-function-locator'
out = runs/'218-cross-stage-hypotheses/20261213-full'
out.mkdir(parents=True,exist_ok=True)
smoke = '--smoke' in sys.argv
def load(p):
    if not p.exists():
        return []
    with p.open(encoding='utf8') as f:
        return [json.loads(l) for l in f if l.strip()]
def encode(x):
    return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def append(name,row):
    with (out/name).open('a',encoding='utf8') as f:
        f.write(encode(row)+'\n')
def arr(obj,key):
    a=obj.get(key)
    if key=='files' and key not in obj:
        a=obj.get('ranked_files')
    return a if isinstance(a,list) else []
def unique(seq):
    return list(dict.fromkeys(seq))
ids=sorted(x['iid'] for x in load(next(runs.glob('217-*/*/rows.jsonl'))))
assert len(ids)==299 and s['MODEL']=='Qwen/Qwen3-8B'
instruction=json.loads(next(runs.glob('168-*/*/interface.json')).read_text(encoding='utf8'))['instruction']
cache={e['hash']:e for e in load(out/'requests.jsonl')}
api=None if smoke else s['Client'](out/'unused').client
def ask(stage,text,data):
    prompt=text+'\n'+encode(data)
    assert s['m'].estimate(prompt)<=s['INPUT_CAP'], (iid,stage,len(prompt))
    h=hashlib.sha256((iid+prompt).encode()).hexdigest()
    if smoke:
        return {},h
    if h not in cache:
        append('prompts.jsonl',dict(iid=iid,stage=stage,hash=h,prompt=prompt))
        for attempt in range(4):
            try:
                r=api.chat.completions.create(model='Qwen/Qwen3-8B',temperature=.3,
                    messages=[dict(role='system',content=s['SYSTEM']),dict(role='user',content=prompt)],
                    response_format={'type':'json_object'},max_tokens=1024,extra_body={'enable_thinking':False})
                break
            except s['openai'].APIError as exc:
                code=getattr(exc,'status_code',None)
                append('errors.jsonl',dict(iid=iid,stage=stage,code=code,hash=h))
                if code not in (429,500,502,503,504) or attempt==3:
                    raise
                time.sleep(350 if code==429 else 30)
        e=dict(iid=iid,stage=stage,hash=h,text=r.choices[0].message.content or '',
               finish=r.choices[0].finish_reason,tokens=r.usage.total_tokens)
        append('requests.jsonl',e)
        cache[h]=e
    try:
        obj=json.loads(cache[h]['text'])
    except ValueError:
        obj={}
    return obj if isinstance(obj,dict) else {},h

def material(iid):
    terms,issue=P.issue_terms(iid)
    w=W.P1World(iid,query_mode='single')
    try:
        w.build(terms,q_text=issue)
        snap=w.snapshot_id
        four=C.four_routes(*C.file_statistics(db,stats,snap),terms)
        files=C.analysis.rrf(four)[:300]
        repo=m['Repository'](db,snap,*m['identity'](db,snap))
        graph=m['forward_imports'](repo,{p for p in repo.source if not C._is_test_path(p)})
        cards={}
        names={p:[] for p in files[:30]}
        lines={}
        for f in m['order_global'](w.all_functions(),files):
            p,q=f['path'],f['qname']
            if (p,q) in cards:
                continue
            if p in names and len(names[p])<4:
                names[p].append(q[:100])
            if p not in lines:
                lines[p]=repo.source.get(p,'').splitlines()
            cards[p,q]='\n'.join(lines[p][f['start']-1:min(f['end'],f['start']+10)])[:360]
        return issue[:9000],four,files,names,graph,cards
    finally:
        w.close()
        del w
        gc.collect()

def one(iid):
    issue,four,files,names,graph,cards=material(iid)
    lookup={f'P{i}':p for i,p in enumerate(names)}
    data=dict(issue=issue,files=[[k,p,names[p]] for k,p in lookup.items()])
    direct='Rank likely files requiring changes. Return JSON files array of ten distinct file IDs.'
    hyp=' Also return hypotheses array of up to three objects with primary and alternative (different file IDs), quote (exact issue excerpt), mechanism (brief predicted fault), test (source observation that would favor the alternative).'
    arms={}
    for tag in random.Random(iid).sample(['plain','hyp'],2):
        obj,h=ask(tag,direct+(hyp if tag=='hyp' else ''),data)
        picks=unique(lookup[x] for x in arr(obj,'files') if isinstance(x,str) and x in lookup)[:10]
        rank=C.analysis.rrf(four+[picks])[:300]
        arms[tag]=dict(top=rank[:10],valid=len(picks),request=h)
        if tag=='hyp':
            order=rank
            plans=[]
            for a in arr(obj,'hypotheses')[:3]:
                if not isinstance(a,dict):
                    continue
                x,y=(lookup.get(str(a.get(k))) for k in ('primary','alternative'))
                z={k:str(a.get(k) or '')[:240] for k in ('quote','mechanism','test')}
                if x and y and x!=y and all(z.values()) and z['quote'] in issue:
                    plans.append(dict(primary=x,alternative=y,**z))
    top=order[:10]
    frontier=set().union(*(graph.get(p,[]) for p in top))
    seq=sorted(order[10:],key=lambda p:p not in frontier)
    alt=[a['alternative'] for a in plans if a['primary'] in top and a['alternative'] in seq]
    for label,extra in [('I',seq[:5]),('H',unique(alt+seq)[:5])]:
        window=top+extra
        keys=[k for k in cards if k[0] in window][:40]
        menu={f'F{i}':k for i,k in enumerate(keys)}
        sk=[[k,*v,cards[v][:170]] for k,v in menu.items()]
        for mode in ('independent','inherit','revise'):
            context=dict(issue=issue,functions=sk)
            task='Plan source inspection. Return JSON inspect array of up to six distinct function IDs beyond the first 20 that could require changes.'
            if mode!='independent':
                context['hypotheses']=plans
                task+=' Use supplied hypotheses as provisional guides.'
            if mode=='revise':
                task+=' First give revisions array with hypothesis (1-based integer), id (function ID), evidence (exact source excerpt), reason (why it contradicts the prediction). Include the replacement in inspect.'
            plan,ph=ask(label+mode,task,context)
            revised=[]
            for a in arr(plan,'revisions') if mode=='revise' else []:
                if isinstance(a,dict) and str(a.get('id')) in menu and str(a.get('hypothesis')) in map(str,range(1,len(plans)+1)):
                    k=str(a['id'])
                    ev=str(a.get('evidence') or '').strip()
                    if len(ev)>=5 and ev in cards[menu[k]][:170] and a.get('reason') and menu[k][0] == plans[int(a['hypothesis'])-1]['alternative']:
                        revised.append(k)
            picks=unique(k for k in revised+arr(plan,'inspect') if isinstance(k,str) and k in menu and menu[k] not in keys[:20])
            table=unique(keys[:20]+[menu[k] for k in picks]+keys)[:26]
            allowed={'LOC_'+chr(65+i):k for i,k in enumerate(table)}
            items=[dict(id=k,path=v[0],qname=v[1],source=cards[v]) for k,v in allowed.items()]
            random.Random(iid).shuffle(items)
            ans,fh=ask('terminal',instruction,dict(issue=issue,candidates=items))
            selected=unique(allowed[k] for k in arr(ans,'locations')[:10] if isinstance(k,str) and k in allowed)
            arms[label+'_'+mode]=dict(window=window,menu=keys,table=table,selected=selected,
                revisions=revised,requests=[arms['hyp']['request'],ph,fh])
    return dict(iid=iid,plans=plans,arms=arms)

def score():
    d=runpy.run_path(str(here.with_name('2026-12-08-s3-issue-fact-terminal.py')))
    gold={r['iid']:set(map(tuple,r['targets'])) for r in load(d['R'].SOURCES['gold'])}
    total=Counter()
    for row in load(out/'rows.jsonl'):
        g=gold[row['iid']]
        total.update(tasks=1,gold=len(g),hypotheses=len(row['plans']))
        hits={}
        for k,a in row['arms'].items():
            if 'top' in a:
                total[k+'_10']+=sum(p in a['top'] for p,q in g)
                total[k+'_tokens']+=cache[a['request']]['tokens']
                continue
            total[k+'_15']+=sum(p in a['window'] for p,q in g)
            total[k+'_full']+=len(a['selected'])==10
            total[k+'_revisions']+=len(a['revisions'])
            total[k+'_tokens']+=sum(cache[h]['tokens'] for h in a['requests'])
            for field in ('menu','table','selected'):
                hit=g & set(map(tuple,a[field]))
                total[k+'_'+field]+=len(hit)
            hits[k]=hit
        for k,h in hits.items():
            for j,v in hits.items():
                if k!=j:
                    total[k+'_only_vs_'+j]+=len(h-v)
    assert total['tasks']==299 and total['gold']==321
    total['unique_requests']=len(cache)
    total['api_tokens']=sum(e['tokens'] for e in cache.values())
    (out/'summary.json').write_text(json.dumps(total,indent=2),encoding='utf8')

db=sqlite3.connect(C.PATHS.db,uri=True)
db.execute('PRAGMA query_only=ON')
stats=sqlite3.connect(':memory:')
stats.execute('CREATE TABLE files (version TEXT PRIMARY KEY, statistics TEXT)')
done={x['iid'] for x in load(out/'rows.jsonl')}
for n,iid in enumerate(ids,1):
    if iid in done:
        continue
    print('start',n,iid,flush=True)
    row=one(iid)
    if smoke:
        print('smoke',len(row['arms']),len(row['arms']['I_revise']['table']))
        break
    append('rows.jsonl',row)
    stats.execute('DELETE FROM files')
    gc.collect()
    print(n,psutil.Process().memory_info().rss//2**20,len(P.Pool._cache),len(cache),flush=True)
db.close()
stats.close()
if not smoke:
    score()
