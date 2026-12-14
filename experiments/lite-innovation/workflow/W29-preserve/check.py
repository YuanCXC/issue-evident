"""Counterexample check independent of any actual target information."""
from pathlib import Path
import json,itertools,collections,hashlib,run
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
data={}
for phase in ('discovery','audit'):
    X=json.loads((H/(phase+'-signal.json')).read_bytes())
    for b,name in [(2,'D'),(3,'T14')]:
        for mode in ('full','partial'):
            c=collections.Counter({'same_harm':0,'cross_harm':0})
            for x in X:
                q,B,A=run.plan(x,b,mode);f=x[0]
                if mode=='full':assert set(q)=={j for j in B if f[j] in {f[k] for k in q}}
                for j,k in itertools.combinations(B,2):
                    kind='same' if f[j]==f[k] else 'cross'
                    bit=(j in q or k in q)
                    selected=run.answer(q,B,A,bit,mode)
                    c[kind]+=1;c[kind+'_harm']+=int(j not in selected or k not in selected)
            assert c['same']+c['cross']==45*len(X)
            if mode=='full':assert c['same_harm']==0
            data[phase+'_'+name+'_'+mode]=dict(c)
print(json.dumps(data,sort_keys=True,indent=1))

