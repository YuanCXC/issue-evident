"""Contrasting confirmed identifiers against feedback on unrelated candidates."""
from pathlib import Path
import json,hashlib,math
from collections import Counter
H=Path(__file__).resolve().parent
METHODS=['full','minus_contrast','minus_idf','plain_shared','w13','file_first','original']
def review(signal,opened,mode):
    files,line,word=signal
    pos=[j for j,y in opened if y];seen={j for j,y in opened}
    if not pos or mode=='original':return len(opened)
    neg=[j for j,y in opened if not y];freq=Counter(x for w in word for x in w)
    drop={w for j in neg for w in word[j]} if mode in ('full','minus_idf') else set()
    keep=[set(s)-drop for s in word]
    wt={w:(1 if mode=='minus_idf' else math.log((len(word)+1)/(df+1))) for w,df in freq.items()}
    def mass(items):return math.fsum(wt[w] for w in sorted(items))
    def pair(j,q):
        same=files[j]==files[q]
        lo,hi=sorted((line[j],line[q]))
        barrier=any(files[j]==files[t] and lo<line[t]<hi for t in neg) if same else 0
        if mode=='file_first':return (not same,0,0,0,j)
        both=keep[j]&keep[q];total=mass(keep[j])+mass(keep[q])
        sc=2*mass(both)/total if total else 0.
        if mode=='w13':sc=0.
        if mode=='plain_shared':sc=len(both)
        return (not same,-round(sc,12),barrier,hi-lo if same else 0,j)
    return min((j for j in range(len(word)) if j not in seen),key=lambda j:min(pair(j,q) for q in pos))
def play(signal,ask,mode):
    steps=[]
    for _ in range(10):
        j=review(signal,steps,mode)
        assert j not in [a for a,y in steps]
        flag=ask(j)
        assert type(flag)==bool
        steps.append((j,flag))
    for n,(i,v) in enumerate(steps):
        if n and not any(z for _,z in steps[:n]):assert i==n
    return steps
def calculate(part):
    X=json.loads((H/(part+'-signal.json')).read_bytes())
    Y=json.loads((H/(part+'-evaluation.json')).read_bytes())
    assert len(X)==len(Y)==(177 if part=='discovery' else 86)
    stats={}
    for m in METHODS:
        cum=[0]*10;total=changed=single=0;detail=[]
        for i,(x,(count,mask)) in enumerate(zip(X,Y)):
            seq=play(x,lambda j:bool(mask&(1<<j)),m)
            h=0;area=0
            for r,(j,v) in enumerate(seq):
                h+=v;cum[r]+=int(count>=2 and h==count)
                area+=int(count>=2 and h==count)
            single+=int(count==h==1);total+=h
            changed+=int([j for j,v in seq]!=list(range(10)))
            detail.append([area,h])
        stats[m]=dict(steps_area=sum(cum),complete_at_10=cum[-1],curve=cum,total_hits=total,single_hits=single,changed_order=changed)
        if m=='full':a=detail
        stats[m]['full_area_wins']=sum(z[0]>y[0] for z,y in zip(a,detail))
        stats[m]['full_area_losses']=sum(z[0]<y[0] for z,y in zip(a,detail))
    f,b=stats['full'],stats['original']
    ok=f['steps_area']>max(s['steps_area'] for k,s in stats.items() if k!='full') and f['complete_at_10']>=b['complete_at_10'] and f['total_hits']>=b['total_hits']
    return dict(phase=part,issues=len(X),targets=sum(g for g,mask in Y),multi=sum(g>1 for g,mask in Y),single=sum(g==1 for g,mask in Y),results=stats,advance=ok)
if __name__=='__main__':
    for line in (H/'lock.txt').read_text().splitlines():
        h,k=line.split();assert hashlib.sha256((H/k).read_bytes()).hexdigest()==h
    for phase in ('discovery','audit'):
        out=calculate(phase)
        (H/(phase+'-results.json')).write_text(json.dumps(out,indent=1)+'\n')
        print(phase,out['targets'],out['multi'],out['single'])
        for m,y in out['results'].items():print(m,y['steps_area'],y['complete_at_10'],y['total_hits'],y['changed_order'],y['full_area_wins'],y['full_area_losses'])
        if not out['advance']:break
