"""One Boolean answer, exact ten per issue, no hidden cross-issue budget."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
MODES=['full','base','always','reverse','one','three','two_or_more','majority','no_file','no_distance']
def pair(x,b,m):
    f,line=x[:2];baseline=x[b]
    group=[j for j in baseline if f[j]==f[baseline[0]]]
    add=[j for j in range(len(f)) if j not in baseline and f[j]==f[baseline[0]]]
    if m!='no_distance':add.sort(key=lambda j:min(abs(line[j]-line[k]) for k in group))
    add=add[:10-len(group)]
    if m=='no_file':add=[j for j in range(len(f)) if j not in baseline][:len(add)]
    local=(group+add+[j for j in baseline if j not in group])[:10]
    q=group
    if m=='one':q=group[:1]
    if m=='three':q=group[:3]
    if m in ['base','always','two_or_more','majority']:q=[]
    return q,baseline,local,len(group)
def choose(q,base,local,size,answer,m):
    assert type(answer)==bool
    take={'base':False,'always':True,'reverse':not answer,'two_or_more':size>=2,'majority':size>5}.get(m,answer)
    plan=local if take else base
    assert set(q)<=set(plan)
    return q+[j for j in plan if j not in q]
def run(phase):
    X,Y=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    output={}
    for b,name in [(3,'T14'),(2,'D')]:
        slates={};stats={};sets={}
        for m in MODES:
            qs=[];answers=[];selected=[]
            for x,(n,mask) in zip(X,Y):
                q,p,l,t=pair(x,b,m)
                answer=bool(mask&sum(1<<j for j in q))
                choice=choose(q,p,l,t,answer,m)
                assert len(set(choice))==len(choice)==10 and choice[:len(q)]==q
                qs.append(q);answers.append(answer);selected.append(choice)
            slates[m]=selected
            stats[m]=dict(calls=sum(bool(q) for q in qs),before=sum(map(len,qs)),positive=sum(answers),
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
        assert all(s==v for s,v,(n,y) in zip(sets['full'],sets['base'],Y) if n==1)
        rescued=sum(len(a)<n==len(c) for a,c,(n,y) in zip(sets['base'],sets['always'],Y) if n>=2)
        losses=sum(len(a)==n>len(c) for a,c,(n,y) in zip(sets['base'],sets['full'],Y) if n>=2)
        upper=sum(m.bit_count()==n>=2 for n,m in Y)
        good=stats['full']['multi']>max(v['multi'] for k,v in stats.items() if k!='full') and stats['full']['hits']>=stats['base']['hits']
        output[name]=dict(stats=stats,eligible_completion_gains=rescued,actual_completion_losses=losses,
                          pool_completion_ceiling=upper,strict=good,digest=hashlib.sha256(json.dumps(slates,sort_keys=True).encode()).hexdigest())
        print('opportunity',rescued,'loss',losses,'upper',upper,'strict',good)
    data=dict(n=len(X),targets=sum(k for k,v in Y),multi=sum(n>=2 for n,m in Y),budget=len(X)*10,results=output)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    return output
if __name__=='__main__':
    for line in (H/'lock.txt').read_text().splitlines():
        a,name=line.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==a
    aa=[run(s) for s in ['discovery','audit']]
    assert sum(x['T14']['stats']['base']['hits'] for x in aa)==193
    assert sum(x['D']['stats']['base']['hits'] for x in aa)==184

