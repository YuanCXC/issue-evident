#!/usr/bin/env python3
"""Selective repair of 214-D by provenance and file-conditioned ordering.
Independent from the upstream project. Python 3.10+, stdlib only.
Usage: python run.py ; python run.py --score ; python run.py --verify.
"""
import hashlib, json, math, collections,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data'
ARMS=['original','full','no_context','global_equal','broad_top10','rrf','plan_only','rank1','no_planner_vote','no_single_vote','no_multi_vote','no_guard','solo_context']
def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def sha(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def load(f):return json.loads((ROOT/f).read_bytes())
def rows(p):
    with open(p,encoding='utf-8') as stream:
        for line in stream:
            yield json.loads(line)
def lookup(fn,project):
    d={r['iid']:project(r) for r in rows(DATA/f'{fn}.jsonl')}
    assert len(d)==299
    return d
def bucket(i):
    s=load('split.json')
    return 'development' if i.split('__')[0] in s['dev_owners'] else ('other_seen' if i in s['other_examples_in_prior_discussion'] else 'transfer')
def prerank(r):
    return [[(c['path'],c['qname']) for c in r['cand'][a]] for a in ('A','B')]
def plan(r):return [(x['path'],x['symbol']) for x in r['checks']]
def from219(r):
    K=list(map(tuple,r['keys']))
    return [K[j] for j in r['picks']['original']],{K[j] for j in r['locked']}
def decision(T,O,locked,A,B,L):
    assert len(set(O))==len(O)==10 and len(set(T))==len(T) in (25,26)
    assert set(O)<=set(T)
    def votes(X):
        out={}
        for k in X:out.setdefault(k[0],k)
        return set(out.values())
    WA,WB=votes(A),votes(B)
    def rank(X,k):return 1+X.index(k) if k in X else 21
    # Protect the first 5 model outputs, unique diagnostic/stack trace anchors,
    # exact planner nominees and the two original retrieval leaders.
    # Prefer sacrificing a seat outside all planner-named files, then model tail.
    drop=[k for k in reversed(O[5:]) if k not in locked and k not in L and k not in (A[0],B[0])]
    pl_paths={k[0] for k in L}; selected_paths={k[0] for k in O}
    drop.sort(key=lambda k:(k[0] in pl_paths,-O.index(k)))
    Aidx={k:rank(A,k) for k in T};Bidx={k:rank(B,k) for k in T}
    def priority(k,arm):
        ra,rb=Aidx[k],Bidx[k]
        a,b,p=k in WA,k in WB,k in L
        if arm=='global_equal': a,b=ra<=len(WA),rb<=len(WB)
        if arm=='broad_top10': a,b=ra<=10,rb<=10
        if arm=='no_single_vote': a=False
        if arm=='no_multi_vote': b=False
        if arm=='no_planner_vote': p=False
        if arm=='rrf':
            return (k in A or k in B or k in L,
                    sum((1/(60+rank(x,k)) if k in x else 0) for x in (A,B,L)))
        if arm=='plan_only':return p,-rank(L,k)
        if arm=='rank1':return rb==1,
        if arm=='solo_context': return p and k[0] in selected_paths, -rb, -ra
        local=p and (a or b) and k[0] in selected_paths and arm!='no_context'
        return a+b+p>=2, local, a+b+p, p, -rb,-ra
    out={}
    for arm in ARMS:
        if arm=='original':
            out[arm]=[T.index(k) for k in O];continue
        ranked=[k for k in T if k not in O and priority(k,arm)[0]]
        ranked.sort(key=lambda k:priority(k,arm),reverse=True)
        eligible=drop if arm!='no_guard' else O[-1:]
        S=O.copy()
        if eligible and ranked:S[O.index(eligible[0])]=ranked[0]
        assert len(S)==len(set(S))==10 and len(set(S)-set(O))<=1
        out[arm]=[T.index(k) for k in S]
    assert set(out['full'])==set(out['original']) or not (set(out['full'])-set(out['original']))==set()
    assert len(set(out['full'])-set(out['original']))==len(set(out['no_context'])-set(out['original']))
    if out['full']!=out['original']:
        assert set(out['original'])-set(out['full'])==set(out['original'])-set(out['no_context'])
    details={'A_leaders':[T.index(k) for k in T if k in WA],
             'B_leaders':[T.index(k) for k in T if k in WB],
             'named':[T.index(k) for k in T if k in L], 'locked':[T.index(k) for k in T if k in locked],
             'drop_order':[T.index(k) for k in drop]}
    return out,details
def predict():
    # Projection drops fields such as 125 n_gold, changed labels and other arms.
    meta=load('inputs.json')
    for name in ['rows','cards','plan','pre']:
        key=name+'.jsonl'
        assert sha(DATA/key)==meta[key]['sha256']
    R=lookup('rows',from219);V=lookup('cards',lambda r:[tuple(x[0]) for x in r['visible']])
    P=lookup('plan',plan);U=lookup('pre',prerank)
    assert R.keys()==V.keys()==P.keys()==U.keys()
    with open(ROOT/'predictions.jsonl','w',encoding='utf-8',newline='\n') as dst:
        for iid in sorted(R):
            O,locked=R[iid];A,B=U[iid];T=V[iid];L=P[iid]
            choices,details=decision(T,O,locked,A,B,L)
            print(dump(dict(iid=iid,split=bucket(iid),keys=T,picks=choices,details=details)),file=dst)
    manifest={fn:sha(ROOT/fn) for fn in ('run.py','protocol.md','split.json','inputs.json','predictions.jsonl')}
    (ROOT/'freeze.json').write_text(dump(manifest)+'\n',encoding='utf-8')
    print('frozen:',dump(manifest))
def exact_two_sided(w,l):
    n=w+l
    return min(1,2*sum(math.comb(n,j) for j in range(1+min(w,l)))/(2**n)) if n else None
def score():
    manifest=load('freeze.json')
    for k,dig in manifest.items():assert sha(ROOT/k)==dig
    meta=load('inputs.json')
    for name in ['gold.jsonl','term.jsonl']:assert sha(DATA/name)==meta[name]['sha256']
    G=lookup('gold',lambda r:set(map(tuple,r['targets'])))
    Q=lookup('term',lambda r:list(map(tuple,r['selected'])))
    out=[]
    for r in rows(ROOT/'predictions.jsonl'):
        i=r['iid'];K=list(map(tuple,r['keys']));g=G[i]
        A={a:[K[j] for j in p] for a,p in r['picks'].items()}; assert A['original']==Q[i]
        H={a:set(s)&g for a,s in A.items()}
        out.append(dict(iid=i,split=r['split'],n=len(g),covered=len(g&set(K)),
                        truth=sorted(g),hits={a:sorted(x) for a,x in H.items()},
                        slots=r['picks']))
    assert len(out)==299 and sum(x['n'] for x in out)==321
    assert sum(x['covered'] for x in out)==236
    assert sum(len(x['hits']['original']) for x in out)==208
    def stats(rs):
        labels=[r for r in rs if r['n']>0]; N=len(labels); target=sum(r['n'] for r in rs)
        result={'issues':len(rs),'labelled':N,'targets':target,'with_one':sum(r['n']==1 for r in rs),'with_many':sum(r['n']>1 for r in rs),'in_candidates':sum(r['covered'] for r in rs)}
        def compare(a,b):
            add=loss=win=lose=diff=0; cases=[]
            for r in rs:
                ka,kb=(set(r['slots'][m]) for m in [a,b])
                u,v=(set(map(tuple,r['hits'][m])) for m in [a,b])
                diff+=ka!=kb;add+=len(u-v);loss+=len(v-u)
                win+=len(u)>len(v);lose+=len(u)<len(v)
                if u!=v:cases.append([r['iid'],sorted(u-v), sorted(v-u)])
            return dict(membership_diff=diff,add=add,lost=loss,net=add-loss,
                        won=win,lost_issues=lose,sign_p=exact_two_sided(win,lose),case_changes=cases)
        for a in ARMS:
            hit=sum(len(r['hits'][a]) for r in rs)
            result[a]=dict(hits=hit,micro=hit/target if target else None,
                macro=sum(len(r['hits'][a])/r['n'] for r in labels)/N if N else None,
                single=sum(len(r['hits'][a]) for r in rs if r['n']==1),
                multi_complete=sum(len(r['hits'][a])==r['n'] for r in rs if r['n']>1),
                vs214=compare(a,'original'),full_vs_arm=compare('full',a))
        return result
    S={'all':stats(out),'development':stats([r for r in out if r['split']=='development']),
       'other_repos':stats([r for r in out if r['split']!='development']),
       'transfer':stats([r for r in out if r['split']=='transfer']),
       'seen_elsewhere':stats([r for r in out if r['split']=='other_seen'])}
    S['per_repo']={repo:stats([r for r in out if r['iid'].split('__')[0]==repo]) for repo in sorted({r['iid'].split('__')[0] for r in out})}
    (ROOT/'scores.jsonl').write_text(''.join(dump(r)+'\n' for r in out),encoding='utf-8')
    (ROOT/'summary.json').write_text(json.dumps(S,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    for part in ['all','development','other_repos','transfer']:
        z=S[part];print('\n',part,'issues',z['issues'],'gold',z['targets'],'labelled',z['labelled'],'single',z['with_one'],'multi',z['with_many'])
        print('arm | hits | single | multi_complete | macro% | changed/add/lost vs 214 | divergences/net vs full (full minus arm)')
        for a in ARMS:
            m=z[a];c=m['vs214'];d=m['full_vs_arm'];print(a,m['hits'],m['single'],m['multi_complete'],round(100*m['macro'],4),c['membership_diff'],c['add'],c['lost'],'|',d['membership_diff'],d['net'])
        print('full vs baseline',z['full']['vs214'])
        print('full vs no context',z['no_context']['full_vs_arm'])
if __name__=='__main__':
    if sys.argv[1:]==['--score']:score()
    elif sys.argv[1:]==['--verify']:
        before={f:sha(ROOT/f) for f in ['predictions.jsonl','scores.jsonl','summary.json','freeze.json']};predict();score()
        assert before=={f:sha(ROOT/f) for f in before};print('MATCH:',before)
    elif not sys.argv[1:]:predict()
    else:raise SystemExit('Usage: python run.py [--score|--verify]')

