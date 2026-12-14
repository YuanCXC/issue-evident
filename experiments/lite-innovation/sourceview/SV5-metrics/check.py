"""Check anonymized accounting. Does not replace rebuilding from pinned original inputs."""
from pathlib import Path
from collections import Counter
import json,hashlib,re
assert __debug__
base=Path(__file__).resolve().parent
for file in ['plan.sha256','project.sha256','masked.sha256','score.sha256','seal.sha256','MANIFEST.sha256']:
    for line in (base/file).read_text(encoding='utf-8').splitlines():
        digest,name=line.split()
        assert re.fullmatch(r'[\w.-]+',name)
        assert hashlib.sha256((base/name).read_bytes()).hexdigest()==digest,name
assert len(set(json.loads((base/'scope_ah.json').read_bytes())))==177

from itertools import combinations
from subprocess import check_output
import sys
ledger=base/'result.json'
assert check_output([sys.executable,'-I','-B',str(base/'replay.py')])==ledger.read_bytes()
x=json.loads((base/'masked.json').read_bytes())['rows'];r=json.loads(ledger.read_bytes())
assert len(x)==177 and len(set(a['repo'] for a in x))==12
assert all(set(a['parents'][k] for k in a['gold'])=={a['file']} for a in x if a['gold'])
assert all(len(set(v['ten']))==len(v['ten'])==10 and set(v['ten']).issubset(v['candidates']) for a in x for v in a['arms'].values())
arms=['125B','199','200','205','208','214D']
def sign(x,y):
    if x==y:return 'same_margin'
    if not x:return 'from_tie'
    if not y:return 'to_tie'
    return 'reversal' if (x>0)!=(y>0) else 'same_direction'
for name in ['primary','omit_collision']:
    rows=[a for a in x if name=='primary' or not a['collision']]
    pop={j for j,a in enumerate(rows) if a['gold']}
    empty=set(range(len(rows)))-pop
    singles={j for j in pop if len(rows[j]['gold'])==1}
    files={j for j,a in enumerate(rows) if a['file'] in a['top10']}
    q=r[name];u=q['totals']
    assert len(pop)==u['nonempty'] and len(empty)==u['empty']==19
    assert len(files & empty)==u['file_only']==14
    assert len(files & pop)==u['file_pass'] and len(singles)==u['single']
    assert len(pop-singles)==u['multi']==25 and sum(len(rows[j]['gold']) for j in pop)==u['targets']
    hits={};suc={}
    for m in arms:
        hits[m]={(j,k) for j in pop for k in rows[j]['gold'] if k in rows[j]['arms'][m]['ten']}
        fail={j for j in pop for k in rows[j]['gold'] if (j,k) not in hits[m]}
        suc[m]={'A':pop-fail,'B':files & (pop-fail)}
        o=q['arms'][m]
        for ids,score in [(pop,o),(singles,o['single']),(pop-singles,o['multi'])]:
            assert sum(j in ids for j,k in hits[m])==score['targets']
            for metric in 'AB':assert len(ids & suc[m][metric])==score[metric]
    for l,h in combinations(arms,2):
        t=q['pairs'][l+'/'+h]
        assert (len(hits[l]-hits[h]),len(hits[h]-hits[l]))==(t['plus'],t['minus'])
        for metric in 'AB':
            p,w=suc[l][metric],suc[h][metric]
            assert (len(p-w),len(w-p),len(pop-(p^w)))==tuple(t[metric+'_'+e] for e in ('win','loss','equal'))
            assert len(p)-len(w)==t[metric]
        assert t['A_to_B']==sign(t['A'],t['B']) and t['targets_to_A']==sign(t['targets'],t['A'])
        fold=[]
        for repo in set(rows[j]['repo'] for j in pop):
            keep={j for j in pop if rows[j]['repo']!=repo}
            fold.append({m:len(suc[l][m]&keep)-len(suc[h][m]&keep) for m in 'AB'})
        assert all(f['A']*f['B']>=0 for f in fold)
        assert t['A_to_B_drop_repo_reversals']==0
        for metric in 'AB':
            vals=[f[metric] for f in fold]
            assert [min(vals),max(vals)]==t[metric+'_drop_repo_range']
    assert hits['208']==hits['214D']
assert all(z=='same_margin' for t in r['collision_transition'].values() for z in t.values())
assert r['primary']['transitions']['A']=={'same_direction':8,'same_margin':6,'to_tie':1}
assert r['primary']['pairs']['199/205']['A_to_B']=='to_tie'
print('SV5 OK: 177 rows, 6 arms, 15 pairs, 12 repository omissions, 2 fixed populations; no A/B reversal.')

