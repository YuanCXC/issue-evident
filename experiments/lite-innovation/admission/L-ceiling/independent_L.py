"""Cross-check projection of 77 misses with a separate implementation. No candidate scoring."""
from policy import *
a=json.loads(Path('results/L_summary.json').read_text())['clean']
truth=readmap(BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl')
total=Counter()
for iid,p in readmap(Path('results/S.jsonl')).items():
 if is_prior(iid) or iid in SKIP:continue
 data=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
 files={t[0] for t in p['base']};seen={tuple(t) for t in p['base']};S=p.get('methods',{}).get('S',{})
 original={tuple(t) for t in data['bound']};catalog={tuple(z['key']) for z in data['library'][:len(original)]};assert original==catalog
 gold={tuple(t) for t in truth[iid]['targets']}
 kept=gold-seen;adds=set()
 if S.get('arms'):
  replacement=tuple(S['arms']['full']['key']);adds={replacement}&kept
  assert tuple(p['old']) not in gold
  pool={tuple(data['library'][v]['key']) for v in S['pool']}
  total['samefile_fits']+=len((kept-adds)&pool)
  total['same_file_additional_issues']+=int(not adds and bool(pool&kept))
  total['samefile_blocked']+=len({t for t in kept if t[0] in files and t in original and t not in pool})
 else:total['no_action_all']+=len(kept)
 for t in kept-adds:
  total['missing']+=1
  total['same_file_214D' if t[0] in files else 'never_in_214D']+=1
  total['identity_in_194' if t in original else 'identity_not_in_194']+=1
  total['has_194_file' if any(f[0]==t[0] for f in original) else 'no_194_file']+=1
for k,v in total.items():assert v=={**a['breakdown'],**a['totals'],**a['potential']}[k],(k,v)
print('independent checks passed:',dict(total))
