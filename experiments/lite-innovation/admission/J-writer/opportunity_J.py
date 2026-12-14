"""Post-score witness opportunity ceilings, not predictive performance."""
from policy import *
def main():
 pp=readmap(Path('results/J.jsonl'));out={}
 assert filehash('results/J.jsonl')==Path('results/J.sha256').read_text().split()[0]
 g=readmap(BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl')
 for r in pp.values():
  iid=r['iid'];j=r.get('methods',{}).get('J',{})
  if is_prior(iid) or r['excluded'] or not j.get('arms'):continue
  p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()));keys=[tuple(v['key']) for v in p['library']]
  gold=set(map(tuple,g[iid]['targets']));near=tuple(j['arms']['near']['key'])
  for group in ['clean',r['split']]:
   for arm,pool in j['supported'].items():
    a=out.setdefault(group,{}).setdefault(arm,Counter())
    a['eligible']+=1;a['nonempty']+=int(bool(pool));a['different']+=int(tuple(j['arms'][arm]['key'])!=near)
    a['supported_candidates']+=len(pool)
    any_hit=bool({keys[i] for i in pool}&gold)
    a['any_gold']+=int(any_hit);a['max_extra_over_near_if_oracle']=a['max_extra_over_near_if_oracle']+int(any_hit and near not in gold)
 print(json.dumps(out,indent=1))
 Path('results/J_opportunities.json').write_text(json.dumps(out,indent=1)+'\n')
if __name__=='__main__':main()
