"""Re-run W24's full policy and compare exposure versus communication logs."""
from pathlib import Path
import json,hashlib,run
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h

def w24(x,y,o):
    seen=[]
    for i,row in enumerate(x):
        n,m=y[i];f,_,line=row[:3];h=[]
        known=lambda j: bool(m>>j&1)
        while len(h)<10:
            yes=[j for j in h if known(j)];no=[j for j in h if not known(j)]
            if not yes:next_j=len(h)
            else:
                near=[j for j in range(len(f)) if j not in h and f[j] in {f[k] for k in yes}]
                if not near:break
                def pos(j):
                    out=[]
                    for q in yes:
                        if f[j]!=f[q]:continue
                        lo,hi=sorted([line[j],line[q]])
                        out.append((any(f[z]==f[j] and lo<line[z]<hi for z in no),hi-lo,j))
                    return min(out)
                next_j=min(near,key=pos)
            h.append(next_j)
        if not any(map(known,h)):
            for k in sorted(range(10,len(f)),key=lambda j:-len(row[3][j]))[:3]:
                h.append(k)
                if known(k):break
        seen.append(h)
    pending=[i for i,h in enumerate(seen) if not any(y[i][1]>>q&1 for q in h)]
    costs=[len(h) for h in seen]
    spare=10*len(x)-sum(costs)-len(pending)
    assert 0<=spare<=len(pending)
    for i in pending[:spare]:
        j=max((a for a in range(len(x[i][0])) if a not in seen[i]),key=lambda a:len(x[i][3][a]))
        seen[i].append(j)
    for i in pending:seen[i].append(len(x[i][0])+o[i][1])
    return seen,costs
for stage in ['discovery','audit']:
    X,Y,O,F,R=[json.loads((H/(stage+'-'+u+'.json')).read_bytes()) for u in ('signal','evaluation','offers','feedback','results')]
    A=[]
    for n,m in Y:
        low=m&1023
        A.append((low&-low).bit_length())
    assert len(A)==R['replies'] and sum(v or 10 for v in A)==R['prefix']
    old,calls=w24(X,Y,O);new,kept,free=run.choose(X,O,A,'file')
    assert sum(map(len,old))==sum(map(len,new))==R['budget']
    assert sum(calls)==dict(discovery=1669,audit=820)[stage] and max(calls)==13
    def outcomes(orders):
        return {(i,j)for i,h in enumerate(orders)for j in h if (Y[i][1]>>j&1 if j<len(X[i][0]) else j-len(X[i][0]) in F[i])}
    aa=outcomes(old);bb=outcomes(new);raw=outcomes([list(range(10)) for i in X])
    assert aa==bb and len(bb)==R['results']['file']['hits'] and len(raw)==R['results']['original']['hits']
    print(stage,'raw hits',len(raw),'assisted',len(bb),'same targets',aa==bb,'different inspected sets',sum(set(h)!=set(g) for h,g in zip(old,new)))
    print('read for rank',sum(v or 10 for v in A),'all ten',sum(v in (0,10) for v in A),'no match',A.count(0),'one ordinal per issue',len(A),'W24 simulated binary calls',sum(calls))

