"""Align both prefiltered Lite cohorts, without emitting any row identity."""
from pathlib import Path
import json,hashlib,sys
T=Path(sys.argv[1]);prev=Path(sys.argv[2]);H=Path(__file__).resolve().parent
def read(name,sha):
    raw=(T/name).read_bytes();assert hashlib.sha256(raw).hexdigest()==sha
    return {r['iid']:r for r in map(json.loads,raw.splitlines())}
P=read('prediction.jsonl','c78b42e93fd1c5b732c739d0c8900f0c43376f6cb1eb5356e1ce5e1420cbc5c5')
R=read('input.jsonl','21318ce30dec4e25eefc6863d121197a4c0be707ade13ffedcc33c3760f30cd6')
assert set(R)==set(P) and len(R)==263
lookup=['full','minus','prior','rank_anchor','without_lex','D_near','D_gap','rank_near','rank_gap','idf']
for phase in ('discovery','audit'):
    offers=json.loads((prev/(phase+'-offers.json')).read_bytes())
    val=sorted([i for i,r in R.items() if r['audit']==(phase=='audit')],key=lambda i:hashlib.sha256(('anon12.'+i).encode()).hexdigest())
    assert len(offers)==len(val)
    compact=[]
    for i,(group,old,_) in zip(val,offers):
        r=R[i];p=P[i]['picks'];proposal=[]
        for method in lookup:
            e=set(p[method])-set(p['T7']);assert len(e)==1
            a=next(iter(e))-len(r['pos']);assert 0<=a<r['n']
            proposal.append(a)
        assert proposal[3]==old
        compact.append([group,old,proposal[5],proposal.count(old)])
    (H/(phase+'-offers.json')).write_text(json.dumps(compact,separators=(',',':'))+'\n')

