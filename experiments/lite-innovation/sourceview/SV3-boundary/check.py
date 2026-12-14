"""Check anonymized accounting. Does not replace rebuilding from pinned original inputs."""
from pathlib import Path
from collections import Counter
import json,hashlib,re
assert __debug__
base=Path(__file__).resolve().parent
for file in ['plan.sha256','code.sha256','seal.sha256','MANIFEST.sha256']:
    for line in (base/file).read_text(encoding='utf-8').splitlines():
        digest,name=line.split()
        assert re.fullmatch(r'[\w.-]+',name)
        assert hashlib.sha256((base/name).read_bytes()).hexdigest()==digest,name
assert len(set(json.loads((base/'scope_ah.json').read_bytes())))==177
d=json.loads((base/'counts.json').read_bytes());t=d['totals'];s=Counter();u=Counter()
assert t['tasks']==len(d['rows'])==177 and d['repos']==len(d['groups'])==12
for g in d['groups']:u.update(g)
for r,token in d['rows']:
    assert re.fullmatch('[a-f0-9]{64}',token)
    s.update(r)
    assert r['cards'] in (25,26) and r['tasks']==1 and r['queues']==6
    assert sum(v for k,v in r.items() if k.startswith('threshold_'))==1
    assert r.get('straddles',0)==r.get('straddle_zero',0)+r.get('straddle_positive',0)
    assert r.get('straddle_positive',0)==r.get('tested',0)+r.get('abstain',0)
    for arm in d['different_repos']:
        assert 0<=r['different_'+arm]<=r.get('tested',0)
        assert int(r['changed_seats_'+arm]>0)==r['different_'+arm]
        assert 0<=r['changed_seats_'+arm]<=r.get('seats',0)
assert dict(s)==dict(u)==t
for arm,n in d['different_repos'].items():
    assert n==sum(g['different_'+arm]>0 for g in d['groups'])
gate=t['extra_unique_vs_direct']>0 and all(t['different_'+k]>=6 and n>=2 for k,n in d['different_repos'].items() if k!='full')
assert gate==d['gate']==False
print('SV3 verified',t,d['different_repos'],'gate',gate)

