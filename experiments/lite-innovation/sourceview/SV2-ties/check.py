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
d=json.loads((base/'scan.json').read_bytes());t=d['total'];total=Counter()
assert t['tasks']==177 and t['active']==25 and t['tie']==len(d['rows'])==7
for r,token in d['rows']:
    assert r['tie']==r['active']==r['tasks']==1 and r['entries']>=2
    if r.get('abstain'):
        assert token is None and 'assessed' not in r
    else:
        assert re.fullmatch('[a-f0-9]{64}',token)
        assert r['fitting_rivals']>=r['exact_spend_rivals']
        assert bool(r['fitting_rivals'])==r['fit_decisions']
        assert not r['fit_exclusive_variation']
        assert not any(v for k,v in r.items() if k.startswith('different_') and k not in {'different_fact_sets','different_exclusive_counts'})
    total.update(r)
assert t['assessed']+t['abstain']==t['tie']
assert all(t[k]==v for k,v in total.items() if k not in {'tasks','active'})
assert t['different_exclusive_counts']==t['maximum_change_before_budget']==1
assert t['fit_decisions']==1 and t['fitting_rivals']==1 and t['exact_spend_rivals']==0
print('SV2 verified',t)

