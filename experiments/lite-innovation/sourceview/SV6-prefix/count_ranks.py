"""Count visibility only, never rescore using the historical output order."""
from pathlib import Path
import json,hashlib
from collections import Counter
HERE=Path(__file__).resolve().parent
def count(records):
    rows=[p for row in records for p in row]
    def summary(col):
        observed=[[v[col] for v in record if v[col]] for record in records]
        return dict(positions=sum(map(len,observed)),missing=sum(map(len,records))-sum(map(len,observed)),
                issues_no_record=sum(not a for a in observed),
                issues_missing_some=sum(len(a)<len(b) for a,b in zip(observed,records)),
                issues_all_first_10_ranks=sum(set(range(1,11))<=set(a) for a in observed),
                max_observed=max(max(a,default=0) for a in observed))
    def missed(a):return not (a[-1] or a[-2])
    return dict(positions=len(rows),columns={k:summary(j) for j,k in enumerate(x['names'])},
                solo_both=sum(bool(a[-1] and a[-2]) for a in rows),
                solo_neither=sum(missed(a) for a in rows),
                solo_union=sum(not missed(a) for a in rows),
                issues_solo_union_misses=sum(any(map(missed,v)) for v in records),
                issues_solo_union_miss_hist=dict(Counter(sum(map(missed,v)) for v in records)),
                solo_or_fifth_missing=sum(missed(a) and not a[0] for a in rows),
                issues_solo_or_fifth_miss=sum(any(missed(a) and not a[0] for a in v) for v in records))
assert __debug__
for f in ['plan.sha256','code.sha256','ranks.sha256']:
    for line in (HERE/f).read_text().splitlines():
        d,p=line.split()
        assert Path(p).name==p and hashlib.sha256((HERE/p).read_bytes()).hexdigest()==d
x=json.loads((HERE/'ranks.json').read_bytes())
assert len(x['rows'])==177 and x['names'][-2:]==['B4_single_content','B5_single_symbol']
assert x['cache_entries']==0 and len(x['code_blob_ids'])==4
assert all(len(p)==11 and all(isinstance(a,int) and a>=0 for a in p) for r in x['rows'] for p in r)
assert all(10<=len(r)<=50 for r in x['rows'])
result=dict(issues=len(x['rows']),cache_entries=x['cache_entries'],
            lengths=dict(Counter(map(len,x['rows']))),all_retained=count(x['rows']),
            first10=count([v[:10] for v in x['rows']]))
print(json.dumps(result,indent=1,sort_keys=True))
