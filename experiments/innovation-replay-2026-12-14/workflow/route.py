#!/usr/bin/env python3
"""Freeze W1 decisions using evidence support only. Does not use labels, selected IDs, terminal outcomes or new models."""
from pathlib import Path
from collections import Counter,defaultdict
import json,random
from resolve import ROOT,CACHE,OUT,save,emit,digest,by_id,ensure

# Previously named cases are not eligible as independent evidence. Others remain explored.
DISCOVERY={'django-11001','django-12470','django-11910','django-16041','django-11630','django-13230','django-13315',
           'django-13265','django-11583','django-12284','pytest-5221','pytest-5692','matplotlib-22711',
           'matplotlib-25442','pylint-6506','pylint-7080','pylint-7114','scikit-learn-11040',
           'scikit-learn-10508','scikit-learn-25747','scikit-learn-25570','requests-2148','sphinx-8801',
           'sphinx-10451','astropy-12907','sympy-22840','sympy-18621','flask-5063'}
DOMAIN={'django','matplotlib','pytest','pylint'}
H=set(range(10))
def order_keys(iid,display):
    idx=list(range(len(display)));random.Random('198-source-final-'+iid).shuffle(idx)
    return [v for _,v in sorted(zip(idx,display))]
def rule(iid,r,checks,endpoints,display):
    # 219 stores the keys in the displayed (shuffled) order, unlike 214's internal table.
    keys=order_keys(iid,display)
    assert len(keys) in (25,26) and len({tuple(k) for k in keys})==len(keys)
    pos={tuple(k):j for j,k in enumerate(keys)}
    d=r['arms']['D']
    assert len(d['table'])==len(keys)
    I={j for j,k in enumerate(d['table']) if any(u['lines'] for u in r['facts'].get(str(k),[]))}
    P=set(); A=set(); L=set(); assert len(checks)==len(endpoints)==3
    for n,(c,ep) in enumerate(zip(checks,endpoints)):
        assert ep['plan_no']==n+1
        t=(c['path'],c['symbol']); j=pos.get(t)
        bound={pos[tuple(a['key'])] for key in ['when','effect'] for a in ep[key] if tuple(a['key']) in pos}
        A |= bound
        if j is not None:
            P.add(j)
            # An operation witness has to come from the specific plan which named the candidate.
            if j in bound or j in I: L.add(j)
    E=I|A
    tie=digest(('W1-fixed:'+iid).encode())
    fam=iid.split('__')[1].rsplit('-',1)[0]; design=iid.split('__')[1] in DISCOVERY
    core=bool(L&H) and not (P-H)
    full=core and not (E-H)
    counts=Counter(k[0] for k in keys[:10]); psorted=sorted(P&H)
    scores={'minus_veto':[-len(L&H),-len(P&H),-len(E&H),min(psorted,default=99)],
            'plan':[-len(P&H),len(P-H),sum(psorted)],'concentration':[-max(counts.values()),len(counts)],'hash':[]}
    return dict(iid=iid,repo=iid.rsplit('-',1)[0],design=design,transfer=fam not in DOMAIN and not design,
                plan=sorted(P),issue=sorted(I),ast=sorted(A),linked=sorted(L),tail=sorted(E-H),
                prompts=d['estimate'],input_hash=d['sha256'],keys=keys,tie=tie,scores=scores,
                skip=dict(full=full,all_terminal=False,no_terminal=True,unrestricted_no_veto=core))
def freeze():
    ensure()
    plans=by_id('200_plan.jsonl'); endpoints=by_id('216_rows.jsonl'); cards=by_id('214.rows')
    # Explicit keys-only projection. No 219 pick/score is supplied to the gate.
    display={i:r['keys'] for i,r in by_id('219.rows').items()}
    assert display.keys()==plans.keys()==endpoints.keys()==cards.keys()
    rows=[rule(i,cards[i],plans[i]['checks'],endpoints[i]['checks'],display[i]) for i in sorted(cards)]
    groups=defaultdict(list)
    for r in rows:groups[r['repo'],r['design']].append(r)
    for batch in groups.values():
        bylen=defaultdict(list)
        for j,r in enumerate(sorted(batch,key=lambda r:(r['prompts'],r['tie']))):bylen[j*4//len(batch)].append(r)
        for group,extra in [(batch,'')]+[(a,'_len') for a in bylen.values()]:
            k=sum(r['skip']['full'] for r in group)
            for arm in ('minus_veto','plan','concentration','hash'):
                pool=[r for r in group if arm!='minus_veto' or r['skip']['unrestricted_no_veto']]
                skipped={r['iid'] for r in sorted(pool,key=lambda r:(r['scores'][arm],r['tie']))[:k]}
                assert len(skipped)==k
                for r in group:r['skip'][arm+extra]=r['iid'] in skipped
    emit(OUT/'frozen.jsonl',rows)
    files=['DESIGN.md','inputs.json','resolve.py','route.py','out/frozen.jsonl']
    save(OUT/'lock.json',{p:digest((ROOT/p).read_bytes()) for p in files})
    print('Frozen gates; total and distinct-from-full skip counts:',{a:(sum(r['skip'][a] for r in rows),sum(r['skip'][a]!=r['skip']['full'] for r in rows)) for a in rows[0]['skip']})
    print('Excluded examples:',sum(r['design'] for r in rows),'Transfer slice:',sum(r['transfer'] for r in rows))
if __name__=='__main__':freeze()
