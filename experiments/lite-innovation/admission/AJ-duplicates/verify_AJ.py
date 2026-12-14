"""Recheck matched treatment, costs and direct control equivalence. No labels."""
from common import *
def run():
 verify_files()
 for f in ('census.sha256','forecast.sha256','results/prediction.sha256'):check_file(f)
 assert filehash('results/census.jl')==Path('donor.sha256').read_text().strip()
 def collect(stem):
  a=list(map(json.loads,Path('results/'+stem+'.jl').read_text().splitlines()))
  b={r['id']:r for r in a}
  assert len(a)==len(SCOPE) and b.keys()==SCOPE
  return b
 C=collect('census');R=collect('decisions');d=Reader();m=d.m
 A=('full','raw','overlap','text_near','lexical','near','interval','order')
 B=('structural','lexical','last')
 checks=Counter();con=defaultdict(Counter);prompts=set()
 for i in sorted(d.ref):
  r=R[kh(i)];c=C[kh(i)]
  if not c['pairs']:assert not r['A'] and not r['B'];continue
  p=d.packet(i);t=p['table'];L=p['lib'];n=len(t)
  assert c['n']==n and set(r['donors'])==set(B)
  duties=dict(c['pairs']);assert set(r['donors'].values())<=duties.keys()
  assert r['donors']['last']==max(duties)
  for u,peers in duties.items():
   assert not locked(p,u) and peers and u not in peers
  def audit(group,arm,s,j):
   z=r[group][arm]
   assert (z['slot'],z['j'])==(s,j)
   assert not locked(p,s) and j<len(p['bound']) and p['keys'][j] not in p['base']
   w=t.copy();w[s]=j
   assert len(set(p['keys'][q] for q in w))==n and sum(x!=y for x,y in zip(t,w))==1
   lo=scalar(render(L[t[s]],s),m);hi=scalar(render(L[j],s),m)
   assert fits(hi,lo) and hi[0]>0 and list(hi)==z['units']
   h,cost=m.meter(i,p['issue'],L,w)
   assert (h,cost)==(z['digest'],z['tokens']) and h!=p['sha'] and cost<=p['estimate']
   prompts.add((i,h));checks[group]+=1
   con[group+'-'+arm].update(dict(lines=hi[0],source=hi[1],card=hi[2],prompt=cost,old_prompt=p['estimate']))
  opts=r['offers'];assert len(set(y[0] for y in opts))==len(opts)
  choose=lambda vals,col:max(vals,key=lambda z:(z[col],z[5],-z[0]))[0]
  if r['A']:
   assert len(opts)>=2 and set(r['A'])==set(A)
   for q,name in enumerate(A,1):audit('A',name,r['donors']['structural'],choose(opts,q))
   assert r['A']['full']==r['A']['raw']==r['A']['text_near']
   checks['A_cases']+=1
  if r['B']:
   assert len(duties)>=2 and set(r['B'])==set(B)
   y=[z for z in opts if z[0] in r['pair_pool']];assert y
   for name in B:audit('B',name,r['donors'][name],choose(y,2))
   checks['B_cases']+=1
   for name in B[1:]:checks['diff_'+name]+=int(r['B'][name]['slot']!=r['B']['structural']['slot'])
 out=dict(checks=dict(checks),distinct_prompts=len(prompts),sums=con)
 Path('results/verification.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(dict(checks),len(prompts),flush=True)
if __name__=='__main__':run()
