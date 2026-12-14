"""Post-hoc checks: all possible single targets; any-file branch reachability."""
from pathlib import Path
import json,hashlib,collections,run
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase in ['discovery','audit']:
    X,Y,R=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','results')]
    for b,key in [(2,'D'),(3,'T14')]:
        c=collections.Counter()
        for x,(n,m) in zip(X,Y):
            q,base,local,size=run.pair(x,b,'full')
            for j in range(len(x[0])):
                selected=run.choose(q,base,local,size,j in q,'full')
                assert (j in base)==(j in selected)
                c['single_states']+=1
            truth={j for j in range(len(x[0])) if m>>j&1}
            active=local if set(q)&truth else base
            c['hits']+=len(truth&set(active))
            if n<2 or len(truth)<n or truth<=set(base):continue
            c['possible_extra_completions']+=1
            c['all_targets_same_file']+=len({x[0][j] for j in truth})==1
            for f in dict.fromkeys(x[0][j] for j in base):
                reordered=x.copy()
                reordered[b]=sorted(base,key=lambda j:x[0][j]!=f)
                ask,_,alt,_=run.pair(reordered,b,'full')
                if truth&set(ask) and truth<=set(alt):
                    c['some_file_reaches']+=1;break
        assert c['hits']==R['results'][key]['stats']['full']['hits']
        print(phase,key,dict(c))

