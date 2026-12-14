"""One disjunctive feedback bit for two overlapping plans, ten items in total."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
MODES=['full','repeat_file','unprotected','no_distance','anchors_only','one','base','always','reverse','W27','W27_one']+['nearest%d'%j for j in range(1,6)]

def pair(x,b,m):
    f,l=x[:2];B=x[b];outside=[k for k in range(len(f)) if k not in B]
    if m in ('W27','W27_one'):
        q=[j for j in B if f[j]==f[B[0]]]
        near=sorted([j for j in outside if f[j]==f[B[0]]],key=lambda j:min(abs(l[j]-l[k])for k in q))
        return (q if m=='W27' else q[:1]),B,(q+near+[j for j in B if j not in q])[:10]
    edges=sorted(((0 if m=='no_distance' else abs(l[j]-l[k])),r,k) for r,j in enumerate(B) for k in outside if f[j]==f[k])
    anchors=[];neighbors=[];files=set()
    for d,r,k in edges:
        j=B[r]
        unrestricted=m.startswith('nearest')
        if k in neighbors or ((not unrestricted) and j in anchors):continue
        if not unrestricted and m!='repeat_file' and f[j] in files:continue
        neighbors.append(k);anchors.append(j);files.add(f[j])
        if len(neighbors)==(int(m[-1]) if unrestricted else 5):break
    keep=[] if m=='unprotected' or m.startswith('nearest') else anchors
    original=(keep+[j for j in B if j not in keep])[:10-len(neighbors)]
    intersection=[j for j in B if j in original]
    A=intersection+neighbors
    assert len(set(A))==len(A)==10 and set(A)&set(B)==set(intersection)
    q=intersection
    if m=='anchors_only':q=[j for j in B if j in anchors]
    if m=='one':q=intersection[:1]
    if m in ('base','always'):q=[]
    return q,B,A
def choose(q,B,A,answer,m):
    assert type(answer)==bool and set(q)<=set(B)&set(A)
    take={'base':False,'always':True,'reverse':not answer}.get(m,answer)
    return q+[j for j in (A if take else B) if j not in q]
def run(phase):
    X,Y=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    output={}
    for b,name in [(3,'T14'),(2,'D')]:
        slates={};stats={};sets={}
        for m in MODES:
            qs=[];answers=[];selected=[]
            for x,(n,mask) in zip(X,Y):
                q,p,l=pair(x,b,m);answer=bool(mask&sum(1<<j for j in q))
                choice=choose(q,p,l,answer,m)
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
        risk=sum(n==1 and bool(B) and not A for B,A,(n,mask) in zip(sets['base'],sets['always'],Y))
        rescue=sum(n>=2 and len(B)<n==len(A) for B,A,(n,mask) in zip(sets['base'],sets['full'],Y))
        loss=sum(n>=2 and len(A)<n==len(B) for B,A,(n,mask) in zip(sets['base'],sets['full'],Y))
        good=stats['full']['multi']>max(v['multi'] for k,v in stats.items() if k!='full') and stats['full']['hits']>=stats['base']['hits']
        output[name]=dict(stats=stats,single_at_risk_if_false_positive=risk,rescue=rescue,loss=loss,strict=good,
                          digest=hashlib.sha256(json.dumps(slates,sort_keys=True).encode()).hexdigest())
        print('risk',risk,'rescue',rescue,'loss',loss,'strict',good)
    data=dict(n=len(X),targets=sum(k for k,v in Y),multi=sum(n>=2 for n,m in Y),budget=len(X)*10,results=output)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    return output
if __name__=='__main__':
    for line in (H/'lock.txt').read_text().splitlines():
        a,name=line.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==a
    aa=[run(s) for s in ['discovery','audit']]
    assert sum(x['T14']['stats']['base']['hits'] for x in aa)==193
    assert sum(x['D']['stats']['base']['hits'] for x in aa)==184

