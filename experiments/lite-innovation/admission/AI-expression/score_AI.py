"""Aggregate post-seal intersections only: no change of identity pool, ranking, gate or source."""
from verify_AI import load
from common import *
def compare(rows,a,b):
 terms=[(len(r['hits'][a]-r['hits'][b]),len(r['hits'][b]-r['hits'][a])) for r in rows]
 added=sum(g for g,l in terms);lost=sum(l for g,l in terms)
 w=sum(g>l for g,l in terms);l=sum(g<l for g,l in terms);n=w+l
 return dict(added=added,displaced=lost,net=added-lost,wins=w,losses=l,equal_trade=sum(g==z and g>0 for g,z in terms),
  sign_p=min(1.,2*sum(math.comb(n,j) for j in range(min(w,l)+1))/2**n) if n else None)
def aggregate(rows,names):
 return dict(n=len(rows),targets=sum(r['ng'] for r in rows),hits={a:sum(len(r['hits'][a]) for r in rows) for a in ('194','D','S',*names)},
  vs_D={a:compare(rows,a,'D') for a in names},full_vs={a:compare(rows,'full',a) for a in ['D','S',*names] if a!='full'})
def main():
 R,C=load();check_file('check.sha256')
 h=filehash('results/decisions.jl')
 check=json.loads(Path('results/verification.json').read_text());support=json.loads(Path('results/sourcecheck.json').read_text())
 assert check['prediction']==h and support['confirmed_active']==check['counts']['active']==82
 y=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(y)==DIGEST[str(y)]
 d=Reader();gold=select(y)
 names=sorted(next(r['draw'] for r in R.values() if r['draw']));rows=[];diag=Counter()
 for i in sorted(d.ref):
  p=d.packet(i);r=R[kh(i)];assert gold[i]['snapshot_id']==p['snapshot_id']
  g=set(map(tuple,gold[i]['targets']));base=set(p['base']);b=set(map(tuple,p['bound']))
  hits={'194':b&g,'D':base&g,'S':base&g}
  if r['ref']:
   n,j=r['ref'];hits['S']=((base-{p['base'][n]})|{p['keys'][j]})&g
  for a in names:hits[a]=hits['D']
  diag['omitted_in_194']+=len((b-base)&g)
  if r['draw']:
   rem=p['base'][r['slot']];diag['mandatory_lost']+=int(rem in g)
   diag['activated_omitted_in_194']+=len((b-base)&g);diag['activated_omitted_cases']+=int(bool((b-base)&g))
   for key,indices in r['pools'].items():
    k={p['keys'][j] for j in indices};assert k<=b-base
    diag[key+'_identities']+=len(k);diag[key+'_targets']+=len(g&k);diag[key+'_cases']+=int(bool(g&k))
   for name,a in r['draw'].items():
    new=p['keys'][a['j']];hits[name]=((base-{rem})|{new})&g
    assert (hits['D']-hits[name])==(g&{rem})
  rows.append(dict(ng=len(g),repo=i.split('__')[0],active=bool(r['draw']),hits=hits))
 development=aggregate(rows,names);hits=development['hits']
 assert (development['n'],development['targets'],hits['194'],hits['D'],hits['S'])==(177,186,170,135,137)
 active=aggregate([r for r in rows if r['active']],names)
 default_S={a:sum(len(r['hits'][a] if r['active'] else r['hits']['S']) for r in rows) for a in names}
 for k in ('ordinary','paired','positive'):
  # Candidate-level upper bound under exact single-card tests, before hypothetical full-prompt rendering.
  diag[k+'_optimistic_ceiling']=hits['D']-diag['mandatory_lost']+diag[k+'_cases']
 repos={r['repo'] for r in rows};leave={}
 for a in ('D','S',*names):
  if a=='full':continue
  delta=[compare([r for r in rows if r['repo']!=repo],'full',a)['net'] for repo in repos]
  leave[a]=dict(min=min(delta),max=max(delta),positive=sum(t>0 for t in delta),tie=delta.count(0),negative=sum(t<0 for t in delta))
 info=json.loads(Path('results/forecast.json').read_text())['metrics']
 gates={'discriminable':info['active']>=8 and min(info['different_whole'],info['different_shape'])>=4,
  'wins_all':all(hits['full']>hits[a] for a in ('D','S',*names) if a!='full'),
  'no_reversal':all(v['min']>=0 for v in leave.values()),
  'strict_vs_forward':hits['full']>hits['forward']}
 out=dict(prediction=h,development=development,active=active,common_S_on_inactive=default_S,opportunity=dict(diag),
  remove_one=leave,repos=len(repos),screens=gates,passed=all(gates.values()))
 Path('results/summary.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(hits);print('opportunity',dict(diag));print(gates)
if __name__=='__main__':main()
