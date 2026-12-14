"""Choose file packages from static views only. One bit, ten inspections per case."""
from pathlib import Path
import json,hashlib,math,itertools
H=Path(__file__).resolve().parent
MODES=['full','keep','group_nearest','pool_order','global_nearest','first_file','flat_rank','flat_gap','one_per_file','partial','always']

def plan(x,b,mode):
    f,line=x[:2];B=x[b];absent=[j for j in range(len(f)) if j not in B]
    grp={v:[j for j in B if f[j]==v] for v in dict.fromkeys(f[j] for j in B)}
    def dist(k):return min((abs(line[k]-line[j]) for j in grp.get(f[k],[])),default=10**12)
    candidates={v:sorted((j for j in absent if f[j]==v),key=dist) for v in grp}
    if mode=='first_file':
        v=f[B[0]];q=grp[v];a=candidates[v][:10-len(q)]
        return q,B,(q+a+[j for j in B if j not in q])[:10]
    # For each capacity keep the best objective and allocation tuple; the larger
    # lexicographic allocation prefers files encountered earlier in B.
    dp={0:(0.,())}
    for v,g in grp.items():
        w=1 if mode=='flat_rank' else sum(1/(1+B.index(j)) for j in g)
        cap=min(len(candidates[v]),10-len(g),1 if mode=='one_per_file' else 10)
        gain=[0.]
        for j,k in enumerate(candidates[v][:cap],1):
            gain.append(gain[-1]+w/(j*(1+(0 if mode=='flat_gap' else math.log1p(dist(k))))))
        nd={}
        for used,(value,weights) in dp.items():
            for count,inc in enumerate(gain):
                budget=used+(len(g)+count if count else 0)
                if budget<=10:
                    candidate=(value+inc,weights+(count,))
                    nd[budget]=max(nd.get(budget,(-1.,())),candidate)
        dp=nd
    _,weights=max(dp.values());spend=dict(zip(grp,weights))
    query=[j for j in B if spend[f[j]]]
    new=[j for v in grp for j in candidates[v][:spend[v]]]
    k=len(new)
    if mode=='keep':new=[]
    if mode=='group_nearest':new=sorted([j for j in absent if spend.get(f[j],0)],key=dist)[:k]
    if mode=='pool_order':new=absent[:k]
    if mode=='global_nearest':new=sorted(absent,key=dist)[:k]
    if mode=='partial':
        anchors={min(grp[f[j]],key=lambda i:abs(line[i]-line[j])) for j in new}
        query=[j for j in B if j in anchors]
    extra=[j for j in B if j not in query]
    alt=(query+new+extra)[:10]
    assert len(alt)==len(set(alt))==10 and set(query)<=set(alt)&set(B)
    if mode=='always':query=[]
    return query,B,alt

def answer(q,B,A,bit,mode):
    assert type(bit)==bool
    target=A if mode=='always' or bit else B
    order=q+[j for j in target if j not in q]
    assert len(order)==len(set(order))==10
    return order
def run(phase):
    X,Y=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    output={}
    for b,name in [(3,'T14'),(2,'D')]:
        slates={};stats={};sets={};questions={}
        for m in MODES:
            qs=[];bits=[];selected=[]
            for x,(_,mask) in zip(X,Y):
                q,B,A=plan(x,b,m)
                bit=bool(mask&sum(1<<j for j in q))
                qs.append(q);bits.append(bit)
                selected.append(answer(q,B,A,bit,m))
            if m in ('keep','group_nearest','pool_order','global_nearest'):
                assert questions['full']==(qs,bits)
            questions[m]=(qs,bits)
            slates[m]=selected
            stats[m]=dict(calls=sum(bool(q) for q in qs),before=sum(map(len,qs)),positive=sum(bits),
                          after=10*len(Y)-sum(map(len,qs)),changed=sum(set(p)!=set(x[b]) for p,x in zip(selected,X)))
        for m,plans in slates.items():
            sets[m]=[{j for j in row if mask>>j&1} for row,(n,mask) in zip(plans,Y)]
        for m,h in sets.items():
            res=stats[m]
            res.update(hits=sum(map(len,h)),single=sum(n==len(s)==1 for s,(n,mask) in zip(h,Y)),
                       multi=sum(n==len(s)>=2 for s,(n,mask) in zip(h,Y)),
                       full_different=sum(set(a)!=set(v) for a,v in zip(slates['full'],slates[m])),
                       full_gain=sum(len(a-v) for a,v in zip(sets['full'],h)),
                       full_loss=sum(len(v-a) for a,v in zip(sets['full'],h)))
            print(phase,name,m,res['hits'],res['single'],res['multi'],res['changed'],res['full_different'])
        harmed=sum(len(v-a) for a,v in zip(sets['full'],sets['keep']))
        good=not harmed and all(stats['full'][k]>max(v[k] for m,v in stats.items() if m!='full') for k in ['hits','multi'])
        output[name]=dict(stats=stats,original_targets_lost=harmed,strict=good,digest=hashlib.sha256(json.dumps(slates,sort_keys=True).encode()).hexdigest())
        print('original targets lost',harmed,'strict',good)
    data=dict(n=len(X),targets=sum(k for k,v in Y),multi=sum(n>=2 for n,m in Y),budget=len(X)*10,results=output)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    return output
if __name__=='__main__':
    for r in (H/'lock.txt').read_text().splitlines():
        h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
    aa=[run(s) for s in ['discovery','audit']]
    assert sum(x['T14']['stats']['keep']['hits'] for x in aa)==193
    assert sum(x['D']['stats']['keep']['hits'] for x in aa)==184

