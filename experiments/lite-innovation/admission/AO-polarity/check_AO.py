"""Verify the pre-identity upper bound, without opening source snapshots."""
from ao import *
def run():
 for f in ('AO-concept.sha256','probe.sha256','projection.sha256'):check_file(f)
 verify_files();d=Reader();cases=Counter();tot=Counter()
 sample={r['id']:r['stats'] for r in map(json.loads,Path('results/projection.jl').read_text().splitlines())};assert sample.keys()==SCOPE
 for i in sorted(d.ref):
  p=d.packet(i);g=sample[kh(i)];seen=set(p['base']);facts=records(p,d.ref[i])
  tests,pair=issue(p['issue']);assert len(tests)==g['issue_P_keys'] and int(bool(pair))==g['issue_R_pair']
  tab=Counter()
  if tests or pair:tab['question_scope']=1
  for j,v in facts.items():
   table=p['keys'][j] in seen
   for fact,ls in v.items():
    visible=dict(lines(p['lib'][j]))
    for line in ls:
     hit=single(visible[line],True)
     if not hit or fact not in hit[-1]:continue
     kind=hit[0];a=role(hit,tests,pair)
     for prefix in ([''] if table else ['','outside_']):
      tab[prefix+kind+'_loose_occurrences']+=1
      if a is not None:tab[prefix+kind+'_loose_shared']+=1
      if a==-1:tab[prefix+kind+'_loose_opposite']+=1
  for k in ('P','R'):
   for side in ('','outside_'):
    for metric in ('_loose_occurrences','_loose_shared','_loose_opposite'):
     key=side+k+metric
     assert tab[key]==g.get(key,0)
  tot.update(tab);cases.update(k for k,a in tab.items() if a)
 assert cases['question_scope']<8
 z=dict(n=len(sample),hits=dict(tot),questions=dict(cases))
 Path('results/preidentity.json').write_text(json.dumps(z,indent=1,sort_keys=True)+'\n')
 print('Pre-identity upper bound:',cases['question_scope'],'out of',len(sample))
if __name__=='__main__':run()
