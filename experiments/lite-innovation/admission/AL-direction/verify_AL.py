"""Independent checks of decisions, assignment, prompt serialization and budgets. No scoring."""
from common import *
from vocabulary import PAIRS
def verify():
 check_file('AL-concept.sha256');check_file('probe.sha256');check_file('predicted.sha256')
 verify_files()
 D=Reader();m=D.m
 R={x['id']:x for x in map(json.loads,Path('results/decisions.jl').read_text().splitlines())}
 assert R.keys()==SCOPE
 arms=('full','reverse','pair_order','pair_name','pair_lex','pair_near','pair_interval','order','name','lex','near','interval')
 prompts=set();roles=Counter();counts=Counter();stats=defaultdict(Counter);diff=Counter()
 def pieces(name):
  return re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+',name)
 for i in sorted(D.ref):
  r=R[kh(i)];a=r['arms']
  if not a:continue
  p=D.packet(i);t=p['table'];L=p['lib'];assert set(a)==set(arms)
  n=a['full']['slot'];assert n>=10 and not locked(p,n)
  x,y=a['full']['receiver'],a['reverse']['receiver']
  assert x!=y and x<y and a['full']==a['pair_order']
  assert p['keys'][x][0]==p['keys'][y][0]
  q1,q2=(p['keys'][u][1] for u in (x,y));assert q1.rpartition('.')[0]==q2.rpartition('.')[0]
  l1,l2=([tok.lower() for tok in pieces(q.rsplit('.',1)[-1])] for q in [q1,q2]);assert len(l1)==len(l2)
  z=[(s,v) for s,v in zip(l1,l2) if s!=v];assert len(z)==1
  a1,a2=z[0];pairs=PAIRS+(('loads','dumps'),)
  assert (a1,a2) in pairs or (a2,a1) in pairs
  roles[a1+' vs '+a2]+=1
  old=render(L[t[n]],n)
  for name in arms:
   data=a[name];j=data['receiver']
   assert n==data['slot'] and j<len(p['bound']) and p['keys'][j] not in p['base']
   if name.startswith('pair_'):assert j in (x,y)
   changed=t.copy();changed[n]=j
   assert len(set(p['keys'][v] for v in changed))==len(t)
   cards=[render(L[h],idx) for idx,h in enumerate(changed)]
   c=cards[n]
   assert c['source'] and len(c['lines'])==len(set(c['lines']))
   costs=[len(c['lines']),m.count(c['source']),m.count(compact(c))]
   assert costs==data['units'] and fits(costs,scalar(old,m))
   random.Random('198-source-final-'+i).shuffle(cards)
   req=m.instruction+compact({'issue':p['issue'],'candidates':cards})
   n_tok=m.count(m.header+req+m.end)
   assert digest(req)==data['digest']!=p['sha'] and n_tok==data['tokens']<=p['estimate']
   prompts.add((i,digest(req)));diff[name]+=int(x!=j)
   stats[name].update(dict(lines=costs[0],source=costs[1],card=costs[2],prompt=n_tok,old_prompt=p['estimate']))
   counts['arms']+=1
  counts['cases']+=1
 c=json.loads(Path('results/census.json').read_text())
 assert c['interventions']==counts['cases'] and len(prompts)==c['distinct_modified_prompts'] and dict(diff)==c['diffs']
 assert not c['pass_gate'] and diff['pair_order']==0
 out=dict(checks=counts,distinct_prompts=len(prompts),role_count=roles,sums=stats)
 Path('results/verification.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(dict(counts),len(prompts),dict(roles))
if __name__=='__main__':verify()
