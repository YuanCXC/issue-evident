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
for r,token,dp in d['rows']:
    assert re.fullmatch('[a-f0-9]{64}',token)
    s.update(r)
    assert r['cards'] in (25,26) and r['tasks']==1
    assert r.get('straddle_positive',0)==r.get('tested',0)+r.get('abstained',0)
    assert r.get('test_operations',0)<=r['operations']
    assert r.get('both_in_D',0)<=r.get('test_operations',0)
    assert r.get('both_boundary_or_above',0)==r.get('feasible',0)==r.get('active',0)==0 and dp is None
    for k in ('literal_at_boundary_or_above','symbol_at_boundary_or_above','both_in_D'):
        assert int(r.get(k,0)>0)==r.get('case_'+k,0)
    for arm in d['different_repos']:
        assert r['different_'+arm]==r['changed_'+arm]==0
assert dict(s)==dict(u)==t
assert not d['gate']
assert t['straddle_positive']==138 and t['abstained']==4 and t['tested']==134
assert t['operations']==134 and t['test_operations']==113 and t['both_in_D']==3
print('SV4 verified',t)

