"""W13 feedback search. This module receives only past observed bits."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
METHODS=['full','no_barrier','no_distance','no_scope','scope_file','near_file','file_first','w12_no_name','original']
def review(signal,opened,mode):
    files,scope,line=signal
    positive=[j for j,y in opened if y];seen={j for j,y in opened}
    if not positive or mode=='original':return len(opened)
    negative=[j for j,y in opened if not y]
    def pair(j,q):
        same=files[j]==files[q]
        if not same:return (1,0,0,0,j)
        diff=scope[j]!=scope[q] if mode not in ('no_scope','near_file','file_first') else 0
        low,high=sorted((line[j],line[q]))
        barrier=any(files[j]==files[x] and low<line[x]<high for x in negative) if mode in ('full','no_distance','no_scope') else 0
        dist=high-low if mode in ('full','no_barrier','no_scope','near_file') else 0
        return (0,diff,barrier,dist,j)
    def value(j):
        if mode=='w12_no_name':
            h=sum(scope[x]==scope[j] for x in positive);m=sum(scope[x]==scope[j] for x in negative)
            return -max(1,9*(1+10*h)/(9+10*m))/(j+4)
        return min(pair(j,q) for q in positive)
    return min((j for j in range(len(files)) if j not in seen),key=value)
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
