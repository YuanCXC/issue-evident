"""EXF1 pretest, no labels, pure Python. Only frequency projection is used."""
import hashlib, itertools, json, math, random, sys
from collections import Counter, defaultdict
from functools import lru_cache
from fractions import Fraction
from pathlib import Path
PIN='c7fb557007f0381b40648be5120db43bc8e701870e4e98dc0d2530989184ada1'
GROUPS=('F','D','C','E','L','R','P','O','H','J','H_gate','J_gate')
ORD=('D','C','E','L','R','P','O','H','J','H_gate','J_gate')

def optimum(rows):
    # Exact min-cost rectangular assignment, with one zero dummy per row.
    n=len(rows)
    if not n:return 0
    cols=sorted({t for r in rows for t,x in r.items() if x})
    if not cols:return 0
    m=len(cols)+n
    cost=[None]+[[0]+[-r.get(t,0) for t in cols]+[0]*n for r in rows]
    u=[0]*(n+1);v=[0]*(m+1);p=[0]*(m+1);way=[0]*(m+1)
    for i in range(1,n+1):
        p[0]=i;j0=0;low=[10**30]*(m+1);seen=[False]*(m+1)
        while True:
            seen[j0]=True;i0=p[j0];delta=10**30;j1=0
            for j in range(1,m+1):
                if not seen[j]:
                    cur=cost[i0][j]-u[i0]-v[j]
                    if cur<low[j]:low[j]=cur;way[j]=j0
                    if low[j]<delta:delta=low[j];j1=j
            for j in range(m+1):
                if seen[j]:u[p[j]]+=delta;v[j]-=delta
                else:low[j]-=delta
            j0=j1
            if not p[j0]:break
        while True:
            j1=way[j0];p[j0]=p[j1];j0=j1
            if not j0:break
    assert v[0]==-sum(cost[p[j]][j] for j in range(1,m+1) if p[j])
    return v[0]

def charges(base,Q):
    """Compute exact p, D, H, J prices; integer even for tied optima."""
    @lru_cache(None)
    def val(mask=0,ban=0):
        return optimum([{t:x for t,x in row.items() if not ban>>t&1}
                        for i,row in enumerate(base) if not mask>>i&1])
    @lru_cache(None)
    def owners(mask,ban,t):
        v=val(mask,ban);m=ban|1<<t;x=v-val(mask,m)
        assert x>=0
        if not x:return x,()
        support=tuple((i,r[t]) for i,r in enumerate(base)
                      if not mask>>i&1 and r.get(t,0)>0 and
                      r[t]+val(mask|1<<i,m)==v)
        assert support and x<=min(a for i,a in support)
        return x,support
    rates={k:{} for k in ('F','D','H','J')}
    for t in range(Q):
        p,own=owners(0,0,t)
        d=h=j=min((x for i,x in own),default=0)
        for i,x in own:
            for z,y in base[i].items():
                if z==t or y<=0:continue
                _,occ=owners(1<<i,1<<t,z)
                drop=min((a for _,a in occ),default=0)
                if drop==0:j=min(j,x-y)
                h=min(h,x-y+drop)
        assert 0<=p<=h<=j<=d
        for k,x in (('F',p),('D',d),('H',h),('J',j)):rates[k][t]=x
    v=val(0,0)
    cnt=val.cache_info().misses
    val.cache_clear();owners.cache_clear()
    return v,rates,cnt

def gain(r,prices):return max([0]+[x-prices[t] for t,x in r.items()])

def bmat(files,Q):
    n=len(files);df=Counter();length=[]
    for L,cs in files:
        assert isinstance(L,int) and L>=0 and len(cs)==len(dict(cs))
        assert sum(x for t,x in cs)<=L
        assert all(0<=t<Q and x>0 for t,x in cs)
        length.append(L);df.update(t for t,x in cs)
    avg=sum(length)/n or 1
    return [{t:round(10**6*math.log((n+1)/(df[t]+.5))*2.2*x/(x+1.2*(.25+.75*L/avg))) for t,x in cs} for L,cs in files]

def label(maxscore,sz,start):
    if sz==start:return 9
    a=max(range(start,sz),key=lambda u:maxscore[u])
    return a if maxscore[a]>0 else 9

def run(files,Q):
    rows=bmat(files,Q);n=len(rows)
    assert 10<=n<=50 and 0<=Q<=80
    base=rows[:9]
    v,loss,calls=charges(base,Q)
    pressure={t:max(r.get(t,0) for r in base) for t in range(Q)}
    weights={k:[gain(r,prices) for r in rows] for k,prices in loss.items()}
    weights['C']=[max(r.values(),default=0)for r in rows]
    weights['E']=[sum(max(0,x-pressure[t])for t,x in r.items()) for r in rows]
    weights['L']=[sum(r.values())for r in rows]
    lr=sorted(range(n),key=lambda z:(-weights['L'][z],z))
    weights['R']=[Fraction(1,61+j)+Fraction(1,61+lr.index(j)) if weights['L'][j] else 0 for j in range(n)]
    weights['P']=[int(x>0) for x in weights['L']]
    for a in range(9,n):
        assert v+weights['F'][a]==optimum(base+[rows[a]])
        assert 0<=weights['D'][a]<=weights['J'][a]<=weights['H'][a]<=weights['F'][a]
    def gate(k,a):
        return a if weights[k][a]>weights['D'][a] else 9
    free={k:label(x,n,9+(k=='P')) for k,x in weights.items()}
    free['U']=free['F'];free['F']=gate('F',free['F']);free['O']=9
    for k in ('H','J'):free[k+'_gate']=gate(k,free[k])
    matched={k:label(x,n,10) if free['F']!=9 else 9 for k,x in weights.items()}
    matched['O']=9
    for k in ('H','J'):matched[k+'_gate']=gate(k,matched[k])
    assert free['F']==matched['F']
    assert set(matched)==set(GROUPS) and set(free)==set(GROUPS)|{'U'}
    out=range(10,n);u=free['U'];f=free['F']
    hops={tag:sum(weights[k][a]>weights[b][a] for a in out) for tag,k,b in
         (('outside_reroute','F','D'),('outside_beats_one','F','H'),('outside_beats_freeword_one','F','J'))}
    totals=dict(files=n,nonempty=sum(L>0 for L,_ in files),
                q=Q,edges=sum(len(r) for r in rows),outsiders=n-10,
                outsider_overlap=sum(weights['L'][a]>0 for a in out),positive_prices=sum(x>0 for x in loss['F'].values()),
                paid_prices_renegotiable=sum(loss['F'][t]<loss['D'][t] for t in range(Q)),
                assignment_calls=calls,identity_checks=n-9,**hops)
    facts=dict(positive_old=v>0,any_price=totals['positive_prices']>0,any_negotiation=totals['paid_prices_renegotiable']>0,
               outside_supported=totals['outsider_overlap']>0,any_reroute=hops['outside_reroute']>0,beats_one=hops['outside_beats_one']>0,
               beats_freeword_one=hops['outside_beats_freeword_one']>0,ungated_change=u!=9,
               rejected=u!=f,accepted=f!=9,
               selected_stronger_than_one=weights['F'][f]>weights['H'][f] and f!=9,
               selected_stronger_than_freeword_one=weights['F'][f]>weights['J'][f] and f!=9)
    return matched,free,facts,totals

def aggregate(data):
    summary=defaultdict(Counter);n=0;totals=Counter();guard=0
    def inc(key,g):summary[key][g]+=1
    def count(key):return [sum(summary[key].values()),len(summary[key])]
    keys=[];rows=[]
    kinds=('both_different','both_same','F_only','other_only','neither')
    for src in data.splitlines():
        # Feed only the permitted unary term counters and anonymous group, no DIS1 evidence or decisions.
        item=json.loads(src)
        if item['guard']:guard+=1;continue
        g=item['group'];q=item['qsize'];files=[(f[0],f[1]) for f in item['files']]
        del item
        n+=1;inc('eligible',g)
        matched,opened,facts,stats=run(files,q)
        totals.update(stats)
        if not keys:keys=sorted(facts)
        for tag,w in facts.items():
            if w:inc(tag,g)
        for modes,choices in [('matched',matched),('open',opened)]:
            f=choices['F']
            for k,x in choices.items():
                kind=('both_same' if f==x else 'both_different') if f!=9 and x!=9 else 'F_only' if f!=9 else 'other_only' if x!=9 else 'neither'
                inc((modes,k,kind),g)
                if x!=9:inc((modes,k,'change'),g)
                if f!=x:inc((modes,k,'different'),g)
                if f!=9:assert modes!='matched' or k!='P' or x!=9
        rows.append(dict(group=g,matched=matched,open=opened))
    assert (n,guard)==(171,6)
    table={m:{k:{e:count((m,k,e)) for e in kinds+('change','different')} for k in sorted(GROUPS+(('U',)if m=='open'else()))} for m in ('open','matched')}
    for m in table.values():
        for c in m.values():
            assert sum(c[k][0]for k in kinds)==n
            assert c['different'][0]==sum(c[k][0]for k in ('both_different','F_only','other_only'))
    def enough(v,p=6,k=2):return v[0]>=p and v[1]>=k
    rules={'F':enough(count('accepted'),8),
           **{k:enough(table['matched'][k]['both_different'])for k in ('D','C','E')},
           **{k:enough(table['matched'][k]['both_different'],1,1)for k in ('L','R','P')},
           'U':enough(table['open']['U']['different'])}
    chain={k:enough(table['matched'][k]['both_different']) for k in ('H','J')}
    result=dict(discovery=n+guard,guarded=guard,eligible=count('eligible'),totals=dict(totals),facts={k:count(k)for k in keys},
        comparison=table,primary=rules,primary_gate=all(rules.values()),single_step=chain,single_step_gate=all(chain.values()),
        labels=False,model_calls=0)
    return result,rows

def selftest():
    rng=random.Random(1215)
    for _ in range(360):
        n=rng.randint(1,4);Q=rng.randint(0,5)
        b=[{t:a for t in range(Q) if (a:=rng.randrange(5))} for i in range(n)]
        feasible=[]
        for tuple0 in itertools.product(*[[None]+list(r) for r in b]):
            seen=[x for x in tuple0 if x!=None]
            if len(seen)==len(set(seen)):
                feasible.append((sum(r.get(t,0)for r,t in zip(b,tuple0)),tuple0))
        v=max(w for w,y in feasible)
        got,rates,_=charges(b,Q);assert got==v
        for t in range(Q):
            d=j=h=10**12
            for w,seq in feasible:
                if w!=v:continue
                if t not in seq:d=j=h=0;break
                i=seq.index(t);x=b[i][t]
                d=min(d,x);j=min(j,x);h=min(h,x)
                for u,y in b[i].items():
                    if u==t:continue
                    if u not in seq:j=min(j,x-y);h=min(h,x-y)
                    else:h=min(h,x-y+b[seq.index(u)][u])
            p=v-max(w for w,seq in feasible if t not in seq)
            assert (rates['F'][t],rates['D'][t],rates['J'][t],rates['H'][t])==(p,d,j,h)
    # Alternating chain with two required reassignments.
    v,z,_=charges([{0:9,1:8},{1:9,2:8}],3)
    assert v==18 and (z['F'][0],z['D'][0],z['J'][0],z['H'][0])==(2,9,9,9)
    v,z,_=charges([{0:3,1:3}],2);assert not any(z['D'].values())
    v,z,_=charges([{0:10,1:9},{1:5}],2)
    assert (z['F'][0],z['D'][0],z['J'][0],z['H'][0])==(6,10,10,6)
    print('360 exhaustive tiny instances and three fixtures passed; no benchmark records used.')

if __name__=='__main__':
    assert sys.version_info[:2]==(3,12) and __debug__
    if sys.argv[1:] == ['--test']:selftest()
    else:
        raw=Path(sys.argv[1]).read_bytes()
        assert hashlib.sha256(raw).hexdigest()==PIN
        result,rows=aggregate(raw)
        if len(sys.argv)==3:
            target=Path(sys.argv[2])
            with target.open('x')as f:
                for r in rows:print(json.dumps(r,sort_keys=True,separators=(',',':')),file=f)
        print(json.dumps(result,indent=2,sort_keys=True))
