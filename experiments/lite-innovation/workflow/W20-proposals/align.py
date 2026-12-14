"""Numeric alignment to T12 outside nominations, retaining no issue or repository identity."""
from pathlib import Path
import sys,json,hashlib
H=Path(__file__).resolve().parent
PH=sys.argv[1];old=Path(sys.argv[2]);P=Path(sys.argv[3])
lookup=['full','minus','prior','rank_anchor','without_lex','D_near','D_gap','rank_near','rank_gap','idf']
def read(name,h,allow=None):
 raw=(P/name).read_bytes();assert hashlib.sha256(raw).hexdigest()==h
 return {r['iid']:r for r in map(json.loads,raw.splitlines()) if ((r['audit']==(PH=='audit')) if allow is None else r['iid'] in allow)}
R=read('input.jsonl','21318ce30dec4e25eefc6863d121197a4c0be707ade13ffedcc33c3760f30cd6')
A=read('prediction.jsonl','c78b42e93fd1c5b732c739d0c8900f0c43376f6cb1eb5356e1ce5e1420cbc5c5')
assert set(A)==set(R)
X=json.loads((old/(PH+'-signal.json')).read_bytes())
keys=sorted(R,key=lambda i:hashlib.sha256(('anon12.'+i).encode()).hexdigest())
pools=[]
for i,x in zip(keys,X):
 r=R[i];a=A[i]['picks'];assert len(r['pos'])==len(x[0]) and a['D']==r['D']
 source=[]
 for k in lookup:
  delta=set(a[k])-set(a['T7']);assert len(delta)==1
  choice=next(iter(delta));assert len(r['pos'])<=choice<len(r['pos'])+r['n'];source.append(choice)
 alt=list(dict.fromkeys(source));pools.append(alt)
 x.append([len(x[0])+alt.index(j) for j in source])
assert len(X)==len(R)==(177 if PH=='discovery' else 86)
(H/(PH+'-signal.json')).write_text(json.dumps(X,separators=(',',':'))+'\n')
Y=json.loads((old/(PH+'-evaluation.json')).read_bytes())
gold=read('labels.jsonl','07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917',set(R))
for i,y,alt in zip(keys,Y,pools):
 r=R[i];pos=r['D']+[j for j in range(len(r['pos'])) if j not in r['D']]
 assert y==[gold[i]['n'],sum(1<<j for j,a in enumerate(pos) if a in gold[i]['gold'])]
 y[1]+=sum(1<<(j+len(pos)) for j,a in enumerate(alt) if a in gold[i]['gold'])
(H/(PH+'-evaluation.json')).write_text(json.dumps(Y,separators=(',',':'))+'\n')

