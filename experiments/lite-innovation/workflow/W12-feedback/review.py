"""Interactive order. Only the answer to the most recent choice crosses the callback."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
METHODS=['full','no_rejection','no_name','file_odds','scope_first','file_first','name_first','original']
def review(signal,opened,mode):
    positive=[j for j,y in opened if y];seen={j for j,y in opened}
    if not positive or mode=='original':return len(opened)
    group={'no_name':[1],'file_odds':[0],'scope_first':[1],'file_first':[0],'name_first':[2]}.get(mode,[1,2])
    def value(j):
        best=1
        for g in group:
            t=signal[g]
            h=sum(t[x]==t[j] for x in positive)
            if mode.endswith('_first'):
                return int(bool(h))
            if not h:continue
            m=0 if mode=='no_rejection' else sum(t[x]==t[j] and not y for x,y in opened)
            best=max(best,9*(1+10*h)/(9+10*m))
        return best/(j+4)
    return max((j for j in range(len(signal[0])) if j not in seen),key=value)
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
