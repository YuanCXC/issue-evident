"""Self-contained replay. Uses only names/indices; no source snippets, issue text or network."""
from pathlib import Path
import collections, json, sys, hashlib
import run

R = Path(__file__).resolve().parent

def make_projection():
    hashes = run.load('inputs.json')
    for f,v in hashes.items():
        assert run.sha(R/'data'/f)==v['sha256']
    R0=run.lookup('rows',run.from219)
    V=run.lookup('cards',lambda r:[tuple(x[0]) for x in r['visible']])
    P=run.lookup('plan',run.plan)
    U=run.lookup('pre',run.prerank)
    O=run.lookup('term',lambda r:list(map(tuple,r['selected'])))
    assert R0.keys()==V.keys()==P.keys()==U.keys()==O.keys()
    with (R/'slates.jsonl').open('w',encoding='utf8',newline='\n') as dst:
        for i in sorted(V):
            T=V[i];paths={k[0] for k in T};old,locked=R0[i]
            assert O[i]==old
            A,B=U[i]
            # Preserve identity of files in T for vote leaders not themselves in T.
            # Outside files cannot contribute votes or alter guards, but their
            # distinct count matters for the global_equal comparator. Use local IDs.
            external={}
            def encode(x):
                if x in T:return T.index(x)
                f=x[0]
                if f in paths:return f
                return str(external.setdefault(f,len(external)))
            print(run.dump(dict(iid=i,keys=T,selected=[T.index(k) for k in old],
                locked=[T.index(k) for k in T if k in locked],
                a=list(map(encode,A)),b=list(map(encode,B)),p=list(map(encode,P[i])))),file=dst)

def replay():
    forecasts=[]
    for r in run.rows(R/'slates.jsonl'):
        T=list(map(tuple,r['keys']))
        def decode(a):
            return [T[x] if type(x)==int else ('#'+x if x.isdigit() else x,'#') for x in a]
        O,locked,A,B,P=[decode(r[k]) for k in ('selected','locked','a','b','p')]
        arms,d=run.decision(T,O,set(locked),A,B,P)
        i=r['iid']
        forecasts.append(dict(iid=i,split=run.bucket(i),keys=T,picks=arms,details=d))
    digest=hashlib.sha256(''.join(run.dump(r)+'\n' for r in forecasts).encode()).hexdigest()
    assert digest==run.load('freeze.json')['predictions.jsonl']==run.sha(R/'predictions.jsonl')
    print('Predictions match:',digest)
    truth={r['iid']:r['truth'] for r in run.rows(R/'scores.jsonl')}
    assert len(truth)==len(forecasts)==299
    S=run.load('summary.json')
    for part in ('all','development','transfer','other_repos'):
        records=[r for r in forecasts if part=='all' or r['split']==part or (part=='other_repos' and r['split']!='development')]
        print(part,len(records))
        for arm in run.ARMS:
            hist=collections.Counter()
            for r in records:
                G=set(map(tuple,truth[r['iid']]))
                f=lambda a:{j for j in r['picks'][a] if r['keys'][j] in G}
                h,b=f(arm),f('original')
                hist['hits']+=len(h);hist['single']+=len(h)*(len(G)==1)
                hist['multi_complete']+=int(len(h)==len(G)>1)
                hist['macro']+=len(h)/len(G) if G else 0
                hist['labelled']+=bool(G)
                hist['add']+=len(h-b);hist['lost']+=len(b-h)
                hist['membership_diff']+=set(r['picks'][arm])!=set(r['picks']['original'])
            z=S[part][arm]
            assert all(hist[k]==z[k] for k in ('single','hits','multi_complete'))
            assert all(hist[k]==z['vs214'][k] for k in ('add','lost','membership_diff'))
            assert abs(hist['macro']/hist['labelled']-z['macro'])<1e-10
            print(arm, hist['hits'], hist['single'], hist['multi_complete'], '+',hist['add'],'-',hist['lost'])
    print('CHECKED: 299 cases x 13 arms, four strata. No new model calls.')

if __name__=='__main__':
    if sys.argv[1:]==['--project']:
        make_projection()
    elif sys.argv[1:]:
        raise SystemExit('python offline.py [--project]')
    replay()

