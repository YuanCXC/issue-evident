"""Post hoc attribution of the frozen solo_context comparator. No tuning on transfer."""
import run, json, collections, math
from fractions import Fraction
R=run.ROOT
def filedata(path):return {r['iid']:r for r in run.rows(path)}
def freeze():
    plans=run.lookup('plan',run.plan)
    pre=run.lookup('pre',run.prerank)
    preds=filedata(R/'predictions.jsonl')
    manifest=run.load('freeze.json');assert run.sha(R/'predictions.jsonl')==manifest['predictions.jsonl']
    forecasts=[]
    for iid,r in preds.items():
        T=list(map(tuple,r['keys']))
        P=plans[iid];A,B=pre[iid]; O=r['picks']['original']
        def rank(L,k):return L.index(k)+1 if k in L else 21
        models={'original':O,'restricted':r['picks']['solo_context']}
        opts=[n for n,x in enumerate(T) if n not in O and x in P]
        opts.sort(key=lambda n:(rank(B,T[n]),rank(A,T[n])))
        removal=r['details']['drop_order']
        def sample(candidates):
            S=O.copy()
            if removal and candidates:S[O.index(removal[0])]=candidates[0]
            return S
        active={T[n][0] for n in O}
        assert sample([n for n in opts if T[n][0] in active])==models['restricted']
        models['no_file']=sample(opts)
        models['same_trigger']=models['no_file'] if models['restricted']!=O else O
        assert (models['same_trigger']!=O)==(models['restricted']!=O)
        forecasts.append(dict(iid=iid,split=r['split'],picks=models))
    (R/'attribution_predictions.jsonl').write_text(''.join(run.dump(x)+'\n' for x in forecasts),encoding='utf8')
    F={x:run.sha(R/x) for x in ['attribution.py','attribution_predictions.jsonl','predictions.jsonl']}
    (R/'attribution_freeze.json').write_text(run.dump(F)+'\n')
    print(F)
def score():
    M=run.load('attribution_freeze.json')
    assert all(run.sha(R/k)==v for k,v in M.items())
    G=run.lookup('gold',lambda x:set(map(tuple,x['targets'])))
    P=filedata(R/'predictions.jsonl')
    rows=[]
    for r in run.rows(R/'attribution_predictions.jsonl'):
        i=r['iid'];g=G[i]
        keys=list(map(tuple,P[i]['keys']))
        r['n']=len(g)
        r['hits']={m:{keys[k] for k in S}&g for m,S in r['picks'].items()}
        rows.append(r)
    def inspect(rows):
        out={'n':len(rows),'golds':sum(r['n'] for r in rows),'single':sum(r['n']==1 for r in rows),'multi':sum(r['n']>1 for r in rows)}
        for mode in ('original','restricted','no_file','same_trigger'):
            change=[r for r in rows if r['picks'][mode]!=r['picks']['original']]
            differ=[r for r in rows if r['picks'][mode]!=r['picks']['restricted']]
            agg=lambda r,m:len(r['hits'][m])
            effects=[(r['iid'],agg(r,'restricted')-agg(r,mode)) for r in differ if r['hits'][mode]!=r['hits']['restricted']]
            out[mode]=dict(changed=len(change),hits=sum(agg(r,mode) for r in rows),diff=len(differ),effects=effects,
                single=sum(agg(r,mode) for r in rows if r['n']==1),
                multi=sum(agg(r,mode)==r['n'] for r in rows if r['n']>1),
                macro=sum(agg(r,mode)/r['n'] for r in rows if r['n'])/sum(r['n']>0 for r in rows),
                gains=sum(len(r['hits'][mode]-r['hits']['original']) for r in rows),
                losses=sum(len(r['hits']['original']-r['hits'][mode]) for r in rows))
        # Uniformly choose exactly k_s edits out of N_s ungated decisions, stratified by repo.
        # Counts have support {-1,0,1}; convolve multivariate hypergeometric PMFs analytically.
        dist={0:Fraction(1)}
        strata={}
        for repo in sorted({r['iid'].split('__')[0] for r in rows}):
            pool=[r for r in rows if r['iid'].split('__')[0]==repo and r['picks']['no_file']!=r['picks']['original']]
            n=len(pool);k=sum(r['picks']['restricted']!=r['picks']['original'] for r in pool)
            count=collections.Counter(agg(r,'no_file')-agg(r,'original') for r in pool)
            assert set(count)<={-1,0,1}
            den=math.comb(n,k)
            delta=collections.defaultdict(Fraction)
            for a in range(count[1]+1):
                for b in range(count[-1]+1):
                    if 0<=k-a-b<=count[0]:
                        delta[a-b]+=Fraction(math.comb(count[1],a)*math.comb(count[-1],b)*math.comb(count[0],k-a-b),den)
            assert sum(delta.values())==1
            tmp=collections.defaultdict(Fraction)
            for x,px in dist.items():
                for y,py in delta.items():tmp[x+y]+=px*py
            dist=tmp
            strata[repo]=dict(n=n,k=k,wins=count[1],losses=count[-1])
        observed=out['restricted']['hits']-out['original']['hits']
        assert sum(z['k'] for z in strata.values())==out['restricted']['changed']
        out['matched_random']=dict(obs=observed,p_ge=float(sum(p for d,p in dist.items() if d>=observed)),
            expectation=float(sum(x*p for x,p in dist.items())),pmf={str(d):float(p) for d,p in sorted(dist.items())},strata=strata)
        return out
    results={'all':inspect(rows),'development':inspect([r for r in rows if r['split']=='development']),
             'other_repos':inspect([r for r in rows if r['split']!='development']),
             'transfer':inspect([r for r in rows if r['split']=='transfer'])}
    (R/'attribution.json').write_text(json.dumps(results,indent=2)+'\n')
    for split,v in results.items():
        print(split,v['golds'])
        for m in ['original','restricted','no_file','same_trigger']:print(m,v[m])
        print('matched-random null', {k:x for k,x in v['matched_random'].items() if k!='strata'})
if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--score']:score()
    else:freeze()

