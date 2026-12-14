"""Historical design-bias check. Never loaded by the decision policy."""
from pathlib import Path
import hashlib,json,sys,collections
p=Path(sys.argv[1]);b=p.read_bytes()
assert hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()=='0436267d090be06c16441c8138d9d722a07079d2'
c=Path(sys.argv[2]).read_bytes();assert hashlib.sha256(c).hexdigest()=='21318ce30dec4e25eefc6863d121197a4c0be707ade13ffedcc33c3760f30cd6'
allowed={r['iid']:('audit' if r['audit'] else 'discovery') for r in map(json.loads,c.splitlines())}
assert len(allowed)==263
found={}
for s in b.splitlines():
    if not any(i.encode() in s for i in allowed):continue
    r=json.loads(s);i=r['iid']
    if i not in allowed:continue
    assert i not in found
    found[i]=(len(r['targets']),len({t[0] for t in r['targets']}))
assert found.keys()==allowed.keys()
result={}
for phase in ('discovery','audit'):
    ids=sorted((i for i in allowed if allowed[i]==phase),key=lambda i:hashlib.sha256(('anon12.'+i).encode()).hexdigest())
    labels=json.loads(Path(phase+'-evaluation.json').read_bytes())
    assert [found[i][0] for i in ids]==[v[0] for v in labels]
    result[phase]=dict(n=len(ids),nonempty=sum(found[i][0]>0 for i in ids),multi=sum(found[i][0]>1 for i in ids),
        files=dict(collections.Counter(found[i][1] for i in ids)))
print(json.dumps(result,sort_keys=True,indent=1))

