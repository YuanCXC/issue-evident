#!/usr/bin/env python3
"""After freezing, evaluate full and controls against the original pinned requests and 159 outcomes."""
from resolve import ROOT, OUT, CACHE, PIN, ensure, by_id, read, save, emit, digest
from math import comb
import json
from collections import Counter

def observed():
    manifest=ensure()
    lock=json.loads((OUT/'lock.json').read_bytes())
    for file,expected in lock.items():
        assert digest((ROOT/file).read_bytes())==expected,file
    inputs=[json.loads(l) for l in (OUT/'frozen.jsonl').read_bytes().splitlines()]
    gold=by_id('gold.rows'); plans=by_id('200_plan.jsonl'); terminal=by_id('terminal.rows')
    requests={}
    for f in manifest['records']:
        if not f.endswith('_requests.jsonl'):continue
        for n,x in enumerate(read(f),1):
            if x['stage']=='final' and x['status']=='ok':
                key=(x['iid'],x['prompt_sha256'])
                if key in requests:assert requests[key][2]['text']==x['text']
                requests[key]=(f,n,x)
    rows=[];counts=Counter()
    for x in inputs:
        iid=x['iid']; f,n,req=requests[(iid,x['input_hash'])]
        counts[f]+=1
        pred=[ord(t[-1])-ord('A') for t in json.loads(req['text'])['locations']]
        assert len(set(pred))==len(pred)==10 and min(pred)>=0 and max(pred)<len(x['keys'])
        assert [x['keys'][p] for p in pred]==terminal[iid]['selected']
        assert req['prompt_tokens']==x['prompts'] and req['completion_tokens']==59
        T=set(map(tuple,gold[iid]['targets']))
        head=x['keys'][:10]; last=[x['keys'][j] for j in pred]
        headhits=sorted(T&set(map(tuple,head)));lasthits=sorted(T&set(map(tuple,last)))
        assert lasthits==sorted(map(tuple,terminal[iid]['hits']))
        rows.append(dict(iid=iid,repo=x['repo'],design=x['design'],transfer=x['transfer'],
                         keys=x['keys'], terminal_ids=pred,head_ids=list(range(10)),
                         skip=x['skip'],gold=sorted(T),head_hits=headhits,terminal_hits=lasthits,
                         historical_terminal_tokens=req['prompt_tokens']+req['completion_tokens'],
                         plan_tokens=plans[iid]['tokens'],request_file=f,request_line=n,prompt_sha256=x['input_hash']))
    assert len(rows)==299 and len({r['iid'] for r in rows})==299
    assert sum(len(r['gold']) for r in rows)==321
    assert sum(r['plan_tokens'] for r in rows)==898297
    assert sum(r['historical_terminal_tokens'] for r in rows)==1410647
    assert sum(len(r['terminal_hits']) for r in rows)==208
    return rows,counts

def hit(r,arm):return set(map(tuple,r['head_hits'] if r['skip'][arm] else r['terminal_hits']))
def result(r,arm):return set(r['head_ids'] if r['skip'][arm] else r['terminal_ids'])
def sign_p(w,l):
    n=w+l
    return min(1,2*sum(comb(n,k) for k in range(min(w,l)+1))/(2**n)) if n else None
def scores(rows,arm):
    counts=Counter();macro=[];hits=0;single=0;multi=0;miss=0
    for r in rows:
        n=len(r['gold']);h=len(hit(r,arm));hits+=h
        if n:
            macro.append(h/n)
            if n==1:single+=h
            else:multi+=int(h==n)
    cost=sum(r['historical_terminal_tokens'] for r in rows if not r['skip'][arm])
    skip=sum(r['skip'][arm] for r in rows)
    plan=sum(r['plan_tokens'] for r in rows)
    budget=sum(r['historical_terminal_tokens'] for r in rows)
    return dict(skipped=skip,terminal_calls=len(rows)-skip,logical_calls_including_S1=3*len(rows)-skip,
                terminal_tokens=cost,S3_tokens=cost+plan,avoided_terminal_tokens=budget-cost,
                hits=hits,recall=hits/sum(len(r['gold']) for r in rows),
                macro=sum(macro)/len(macro),single=single,multi_complete=multi,complete=single+multi)
def pairs(rows,a,b):
    added=lost=win=loss=fork=changed=0
    details=[]
    for r in rows:
        x,y=hit(r,a),hit(r,b)
        added+=len(x-y); lost+=len(y-x)
        win+=int(len(x)>len(y));loss+=int(len(x)<len(y))
        fork+=int(r['skip'][a]!=r['skip'][b])
        changed+=int(result(r,a)!=result(r,b))
        if x!=y:details.append(dict(iid=r['iid'],gain=sorted(x-y),loss=sorted(y-x)))
    return dict(added=added,lost=lost,net=added-lost,win=win,loss=loss,
                fork=fork,changed_top10=changed,changed_hits=details,sign_two_sided=sign_p(win,loss))
def describe(rows):
    arms=sorted(rows[0]['skip'])
    totals=dict(issues=len(rows),targets=sum(len(r['gold']) for r in rows),
                labeled=sum(bool(r['gold']) for r in rows),singleton=sum(len(r['gold'])==1 for r in rows),
                multi=sum(len(r['gold'])>=2 for r in rows))
    return {'totals':totals,'scores':{a:scores(rows,a) for a in arms},
            'full_minus':{b:pairs(rows,'full',b) for b in arms if b!='full'}}
def main():
    rows,c=observed()
    emit(OUT/'rows.jsonl',rows)
    summary={'pin':PIN,'history_counts':c,'new_model_requests':0,'issue_code_runs':0,
             'all':describe(rows),'not_named':describe([r for r in rows if not r['design']]),
             'other_repos_not_named':describe([r for r in rows if r['transfer']])}
    s=summary['not_named']['scores']
    summary['screen_pass']=s['full']['hits']>=s['all_terminal']['hits'] and s['full']['macro']>=s['all_terminal']['macro'] and s['full']['multi_complete']>=s['all_terminal']['multi_complete'] and all(s['full']['hits']>s[b]['hits'] for b in ('minus_veto','plan','concentration'))
    for k in ['all','not_named','other_repos_not_named']:
        print(k,summary[k]['totals'])
        for a,r in summary[k]['scores'].items():
            d=summary[k]['full_minus'].get(a,{})
            print(f"{a:24} skip={r['skipped']:3} hits={r['hits']} macro={r['macro']:.5f} single={r['single']} multi={r['multi_complete']} S3={r['S3_tokens']} fork={d.get('fork')} gain/loss={d.get('added')}/{d.get('lost')}")
    print('vs all_terminal:',summary['all']['full_minus']['all_terminal'])
    print('counts:',c)
    print('screen_pass:',summary['screen_pass'])
    save(OUT/'summary.json',summary)
if __name__=='__main__':main()
