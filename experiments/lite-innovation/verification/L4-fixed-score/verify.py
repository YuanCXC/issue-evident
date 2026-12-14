"""L4. Public numeric projections only; Python 3.10+. No target/source-code imports."""
import sys
from pathlib import Path
from hashlib import sha256
from collections import Counter,defaultdict
from itertools import combinations,product
from graphlib import TopologicalSorter,CycleError
from functools import lru_cache
import base64,zlib,json

assert __debug__
HERE=Path(__file__).resolve().parent
P=HERE.parent.parent
T=P/'terminal/T31-interference'
S=P/'sourceview/SV5-metrics'
if len(sys.argv)==3:
    T,S=map(Path,sys.argv[1:3])
else:
    assert len(sys.argv)==1, "usage: python -I -B verify.py [T31_directory SV5_directory]"
def loadval(p,d):
    x=p.read_bytes()
    assert sha256(x).hexdigest()==d
    if p.suffix=='.b64': x=zlib.decompress(base64.b64decode(x))
    return json.loads(x)
dev=[r for r in loadval(T/'candidate.b64','b474b8fd9ebcddd7ca4ec18f10f385d2bb763410a7ffdba7f17c170a6969b0f4') if r['dev']==1]
masks=loadval(T/'truth.b64','227a719ce81613df7c5da617ffead09757f32f69154edd1cb9072052cd3d2425')
sv=loadval(S/'masked.json','04d8a7ccde703267f8435906f8e1b04482848a4a109db3d7f80706e04ccea368')['rows']
assert len(dev)==len(sv)==177
ar=['200','205','208','214D']
def tsig(r):
    alias=tuple(r['alias'])
    assert len(alias)==4 and set(alias)==set(range(len(r['tables'])))
    n=len(r['disp'])
    records=masks[r['id']]
    assert len(records)==len(r['tables']) and sorted(r['disp'])==list(range(n))
    assert len(set(k[0] for k in r['tables']))==len(records)
    for (h,c,u),(b,_,cost,_) in zip(r['tables'],records):
        assert len(h)==64 and b.bit_count()==10 and b>>n==0 and n==len(u) and c==cost
    return n,alias,tuple(k[0] for k in records)
def ssig(s):
    ph=[];bits=[];aa=[]
    for a in ar:
        e=s['arms'][a]
        c=e['candidates'];v=e['ten'];p=e['prompt']
        assert len(c)==len(set(c)) and len(v)==len(set(v))==10 and set(v)<=set(c)
        w=sum(1<<c.index(j) for j in v)
        if p not in ph:ph.append(p);bits.append(w)
        else:assert all(s["arms"][o]["candidates"]==c and s["arms"][o]["ten"]==v for o in ar if s["arms"][o]["prompt"]==p)
        ind=ph.index(p)
        assert bits[ind]==w
        aa.append(ind)
    return len(c),tuple(aa),tuple(bits)
tgroup=defaultdict(list);sgroup=defaultdict(list)
for r in dev:tgroup[tsig(r)].append(r)
for x in sv:sgroup[ssig(x)].append(x)
assert {k:len(v) for k,v in tgroup.items()}=={k:len(v) for k,v in sgroup.items()}

assert len({t[0] for r in dev for t in r['tables']})==sum(len(r['tables']) for r in dev)==297
assert len(tgroup)==172 and sum(len(l) for l in tgroup.values() if len(l)>1)==7
def matches():
    for r in dev:
        if not r['pairs']:continue
        sig=tsig(r)
        assert len(sgroup[sig])==1
        s=sgroup[sig][0]
        W=len(r['disp'])
        tables=[]; responses=[]
        for t,(h,_,features) in enumerate(r['tables']):
            e=s['arms'][ar[r['alias'].index(t)]]
            z=e['candidates'];v=e['ten']
            assert len(z)==W and len(v)==10 and len(set(v))==10 and len(set(z))==W
            tables.append(z);responses.append(v)
        pairs=[]
        for a,b,u,_,rel in r['pairs']:
            assert len(rel)==W-1 and tables[a][u]!=tables[b][u]
            assert all(tables[a][j]==tables[b][j] for j in range(W) if j!=u)
            assert all(r['tables'][a][2][j]==r['tables'][b][2][j] for j in range(W) if j!=u)
            assert a!=b and r['tables'][a][0]!=r['tables'][b][0]
            pairs.append((a,b,u))
        # Independent check: one-key differences in the same ordered anonymous candidate slots.
        keydiff=[(a,b,z[0]) for a,b in combinations(range(len(tables)),2)
                 if len(z:=[j for j in range(W) if tables[a][j]!=tables[b][j]])==1]
        assert set(pairs)<=set(keydiff)
        yield r,s,tables,responses,pairs

# Exhaustively assign exceptional cards. A topological witness constrains the
# interleaving with the common ranks. Common identities then fill rank tiers by DP.
def solve(menus,observed,locked_gold=None):
    C=set.intersection(*menus);U=set.union(*menus)
    X=U-C
    exc=[m-C for m in menus]
    n=len(menus)
    assert n in (2,3) and len(C)==26-(n-1) and len(X)==2*(n-1)
    assert all(isinstance(i,int) and i>=0 for i in U)
    options=[list(y for k in range(len(z)+1)for y in map(set,combinations(sorted(z),k)))for z in exc]
    protected=set() if locked_gold==None else set(locked_gold)
    @lru_cache(maxsize=None)
    def common(q):
        hi=sorted(set(q));caps=tuple(b-a for a,b in zip([0]+hi,hi))
        zero=tuple(0 for _ in hi)
        dp={zero:(0,())}
        for j in sorted(C):
            options=[(w,sum(j in y for i,y in enumerate(observed) if q[i]>=lim)) for w,lim in enumerate(hi) if j not in protected or all((j in y)==(q[i]>=lim) for i,y in enumerate(observed))]
            nxt={} if j in protected and any(j in y for y in observed) else dict(dp)
            for state,(score,chosen) in dp.items():
                for w,val in options:
                    if state[w]==caps[w]:continue
                    ns=state[:w]+(state[w]+1,)+state[w+1:]
                    if ns not in nxt or nxt[ns][0]<score+val:nxt[ns]=(score+val,chosen+((w,j),))
            dp=nxt
        if caps not in dp:return None
        val,chosen=dp[caps];rank=[j for w,j in sorted(chosen)]
        return val,rank+sorted(C-set(rank))
    P=[-i-1 for i in range(len(C))]
    best=-1;ranking=None
    for picked in product(*options):
        if any((v^b)&z&protected for z,b,v in zip(exc,observed,picked)):continue
        q=tuple(10-len(t) for t in picked)
        gr=TopologicalSorter()
        for j in X:gr.add(j)
        for i,p in enumerate(P):gr.add(p,*P[max(0,i-1):i])
        for i,e in enumerate(exc):
            # Each selected exception precedes the next unselected common card and every excluded exception.
            gr.add(P[q[i]],*picked[i])
            for l in e-picked[i]:gr.add(l,P[q[i]-1],*picked[i])
        try:abstract=list(gr.static_order())
        except CycleError:continue
        got=common(q)
        if got is None:continue
        total=got[0]+sum(len(t&b) for t,b in zip(picked,observed))
        if total>best:
            best=total
            ranking=[got[1][-v-1]if v<0 else v for v in abstract]
    if ranking is None:return None
    recon=[set([j for j in ranking if j in m][:10])for m in menus]
    assert best==sum(len(v&b) for v,b in zip(recon,observed))
    assert not any((v^b)&protected for v,b in zip(recon,observed))
    return 10*n-best

def outcomes():
    recurrent=[];pairRows=[]
    for r,s,t,v,p in matches():
        idx=sorted({j for i,l,u in p for j in [i,l]})
        menus=[set(t[j]) for j in idx]
        obs=[set(v[j]) for j in idx]
        locations={j:set() for j in set.union(*menus)}
        for i in idx:
            for h,item in enumerate(t[i]):locations[item].add(h)
        # Distinguish any same nominal item reappearing at another slot.
        code={(j,h):q for q,(j,h)in enumerate((j,h)for j in sorted(locations)for h in sorted(locations[j]))}
        pos_menus=[set(code[j,h]for h,j in enumerate(t[i]))for i in idx]
        pos_obs=[set(code[j,t[i].index(j)]for j in v[i])for i in idx]
        required=solve(pos_menus,pos_obs)
        # After the fixed diagnosis only: ask whether selected hits can all be retained when fitting a new ranking.
        gold=set(s['gold']); protected=solve(pos_menus,pos_obs,set(q for (j,h),q in code.items() if j in gold))
        lower=[]
        for a,b,u in p:
            ca,cb=map(set,(t[a],t[b]));common=ca&cb
            selA,selB=map(set,(v[a],v[b]))
            L=(selA-selB)&common; G=(selB-selA)&common
            assert len(common)==25 and abs(len(L)-len(G))<=1
            lo=min(len(L),len(G))
            assert lo==solve([ca,cb],[selA,selB])
            lower.append(lo)
            front={t[a][j]for j in range(len(t[a])) if r['disp'][j]<r['disp'][u]}
            old=r['alias'][3]
            pairRows.append(dict(a=a,b=b,u=u,left=len(L),right=len(G),i=r['id'],D=old in (a,b),within=old in (a,b) and r['tables'][a+b-old][1]<=r['tables'][old][1],toksame=r['tables'][a][1]==r['tables'][b][1],repo=r['repo'],cards=len(common),flip=len(L)+len(G),required=lo,contr=bool(lo),witness=len(L)*len(G),front= min(len(L&front),len(G&front)),prefix_exposed=len(front),neither= not ((selA|selB)-common),both=bool(selA-common)and bool(selB-common),excluding12=bool(r['strict']),golddiff=len((L|G)&gold),nmenu=len(menus)))
        # Empirical cross-check, not a general upper bound for arbitrary menu graphs.
        assert max(lower)<=required<=sum(lower)
        recurrent.append(dict(i=r['id'],repo=r['repo'],n=len(p),nmenu=len(menus),single=max(lower),repeated=sum(lower),required=required,contr=bool(required),protected=protected,impossible=protected is None))
    return recurrent,pairRows
rows,ps=outcomes()


def subset(ps):
    ans={k:sum(p[k] for p in ps)for k in ('cards','flip','required','contr','witness','front','toksame','golddiff')}
    ans.update(pairs=len(ps),issues=len({p['i'] for p in ps}),prefixContr=sum(p['front']>0 for p in ps),
               histogram=sorted(Counter(p['required'] for p in ps).items()))
    return ans

def cutoff(sv):
    arms=['125B','199',*ar]
    scores={};pairs={}
    for k in [1,5,10]:
        for a in arms:
            for r in sv:
                v=r['arms'][a]['ten'];assert len(set(v))==len(v)==10
                assert set(v)<=set(r['arms'][a]['candidates'])
                assert len(set(r['gold']))==len(r['gold'])
            scores[k,a]=[(int((h:=len(set(r['arms'][a]['ten'][:k])&set(r['gold'])))==len(r['gold'])),
                           int(h==min(k,len(r['gold'])))) for r in sv if r['gold']]
        for a,b in combinations(arms,2):
            pairs[f'{k} {a}/{b}']=[
                [sum(x[i]>y[i] for x,y in zip(scores[k,a],scores[k,b])),
                 sum(x[i]<y[i] for x,y in zip(scores[k,a],scores[k,b]))]
                for i in range(2)]
    return dict(n=sorted(Counter(len(x['gold']) for x in sv).items()),
                scores={f'{k} {a}':[sum(i)for i in zip(*res)] for (k,a),res in scores.items()},pairs=pairs)

def report():
    psets={'all':ps,'prefixOpportunities':[p for p in ps if p['prefix_exposed']>=2]}
    for k in ['neither','both','D','within','excluding12']:
        psets[k]=[p for p in ps if p[k]]
    pstats={k:subset(v)for k,v in psets.items()}
    total={k:sum(x[k] for x in rows) for k in ['n','nmenu','single','repeated','required','contr','impossible','protected']}
    assert len(rows)==76 and total['n']==89 and total['nmenu']==165
    assert pstats['all']['cards']==2225 and pstats['all']['flip']==431
    assert all(x['required']==x['protected'] for x in rows)
    perrepo={}
    for repo in sorted({x['repo'] for x in rows}):
        rs=[x for x in rows if x['repo']==repo]
        perrepo[repo]=[len(rs),sum(x['contr'] for x in rs),sum(x['required'] for x in rs)]
    return dict(development=len(dev),unique_prompts=297,pairSummary=pstats,issueSummary=total,
                byRepository=perrepo,issues=rows,edges=ps,historicalCutoffs=cutoff(sv))

result=json.dumps(report(),ensure_ascii=True,sort_keys=True,indent=2)+'\n'
dest=HERE/'results.json'
if dest.exists():
    assert dest.read_bytes()==result.encode()
    print('L4 validated; 177 development tasks, 76 matched, 89 paired menus.')
else:
    print(result,end='')

