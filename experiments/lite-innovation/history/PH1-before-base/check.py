"""Verify small, anonymized PH1 evidence. No external files or network."""
from pathlib import Path
from collections import Counter
import hashlib,json,sys
assert __debug__
here=Path(__file__).resolve().parent
for line in (here/'MANIFEST.sha256').read_text().splitlines():
 h,f=line.split()
 assert f==Path(f).name and hashlib.sha256((here/f).read_bytes()).hexdigest()==h,f
load=lambda f:json.loads((here/f).read_bytes())
a=load('tally.json');b=load('context.json');provenance=load('attest.json')
assert len(a['rows'])==len(b['rows'])==provenance['rows']==10
assert [r['row'] for r in a['rows']]==[r['row'] for r in b['rows']]
assert len({r['row'] for r in a['rows']})==10
tot={f:Counter() for f in ('meta','probe','different')}
counts=Counter();hsub=Counter();hoverlap=Counter()
for r,s in zip(a['rows'],b['rows']):
 for f in tot:tot[f].update(r[f])
 m=Counter(r['meta']);p=Counter(r['probe'])
 assert (m['protected_case'],m['chains']) in {(0,1),(1,0)} and m['links']==65*m['chains']
 assert m['paths']>=m['prechange_paths']>=m['verified_paths']>=m['usable_paths']>=p['n_files']
 assert m['candidates']>=m['possible_ids']>=p['preliminary']
 assert p['n_files']==s['PH1_files']==p['exact_single_pairs']+p['exact_merge_pairs']
 assert p['n_files'] in (0,2)
 assert p['preliminary']==p['no_unique_identity']+p['binding_fail']+p['full_cap_fail']+p['eligible']
 assert p['eligible']==p['linked']+p['unlinked']
 assert p['linked']>=p['historical_text_changed']>=p['ast_delta']>=p['signature_delta']>=p['signal']==0
 assert p['renamed']==p['alias_delta']==p['activation']==p['lex_delta']==p['old_only_signal']==p['new_only_signal']==0
 assert r['different']=={}
 counts['files']+=bool(p['n_files']);counts['autofilter']+=bool(m['chains'] and not p['n_files'])
 counts['delta']+=bool(p['signature_delta']);counts['H']+=any(s['H_active'].values())
 assert set(s['H_active'])==set(s['H_file_intersection'])=={f'H{j}' for j in range(1,8)}
 for k,v in s['H_active'].items():assert 0<=s['H_file_intersection'][k]<=v<=1
 hsub.update(s['H_active']);hoverlap.update(s['H_file_intersection'])
for k,z in tot.items():assert z==Counter(a[k])
assert counts==dict(files=6,autofilter=1,delta=3,H=10)
assert b['any_H']==10 and b['H_active']==hsub and b['H_file_intersection']==hoverlap
assert [hsub[f'H{j}'] for j in range(1,8)]==[4,4,5,6,8,10,0]
assert hoverlap==Counter(H2=1)
p=tot['probe']
assert provenance['selected']==p['n_files']==12
assert [p[k] for k in ('exact_merge_pairs','exact_single_pairs','n_old_bytes','preliminary','eligible','linked','ast_delta','signature_delta','signal')]==[8,4,644878,65,64,61,8,7,0]
for name in sys.argv[1:]:
 f=Path(name)
 assert f.name in {'attest.json','context.json','tally.json'}
 assert json.loads(f.read_bytes())==load(f.name),f.name
print('PH1 OK: 10 cases, 12 pairs, 64 eligible identities, 61 links, 7 feature deltas, zero query-aligned signals. No outcome test.')
