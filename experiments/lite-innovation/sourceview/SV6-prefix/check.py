"""Check anonymized accounting. Does not replace rebuilding from pinned original inputs."""
from pathlib import Path
from collections import Counter
import json,hashlib,re
assert __debug__
base=Path(__file__).resolve().parent
for file in ['plan.sha256','code.sha256','ranks.sha256','seal.sha256','MANIFEST.sha256']:
    for line in (base/file).read_text(encoding='utf-8').splitlines():
        digest,name=line.split()
        assert re.fullmatch(r'[\w.-]+',name)
        assert hashlib.sha256((base/name).read_bytes()).hexdigest()==digest,name
assert len(set(json.loads((base/'scope_ah.json').read_bytes())))==177

from subprocess import check_output
import sys
assert check_output([sys.executable,'-I','-B',str(base/'count_ranks.py')])==(base/'result.json').read_bytes()
raw=json.loads((base/'ranks.json').read_bytes());stats=json.loads((base/'result.json').read_bytes())
assert len(raw['rows'])==stats['issues']==177
assert raw['cache_entries']==0 and len(raw['code_blob_ids'])==4
assert Counter(map(len,raw['rows']))=={50:176,31:1}
assert raw['names'][0]=='fifth' and raw['names'][-2:]==['B4_single_content','B5_single_symbol']
for k,head in [('first10',10),('all_retained',50)]:
    r=stats[k];L=[a[:head] for a in raw['rows']]
    seen={(i,j) for i,a in enumerate(L) for j in range(len(a))}
    cols={}
    for p,n in enumerate(raw['names']):
        m=r['columns'][n]
        recorded=cols[n]={(i,j) for i,j in seen if L[i][j][p]>0}
        assert len(recorded)==m['positions'] and len(seen-recorded)==m['missing']
        assert max(L[i][j][p] for i,j in recorded)==m['max_observed']==10
        assert sum(set(range(1,11))=={row[p] for row in a if row[p]>0} for a in L)==m['issues_all_first_10_ranks']
        assert len(set(i for i,j in seen-recorded))==m['issues_missing_some']
    c=cols['B4_single_content'];s=cols['B5_single_symbol'];f=cols['fifth']
    assert len(c&s)==r['solo_both'] and len(c|s)==r['solo_union']
    no=seen-(c|s);none=no-f
    assert len(no)==r['solo_neither'] and len(none)==r['solo_or_fifth_missing']
    assert len(set(i for i,j in no))==r['issues_solo_union_misses']
    assert len(set(i for i,j in none))==r['issues_solo_or_fifth_miss']
    if k=='first10':assert (len(seen),len(no),len(none))==(1770,521,156)
print('SV6: 177 archived windows, 8,831 slots; rank visibility verified. No pruning benchmark.')
