"""Audit receiver interchange, explicit clue overlap, and exact costs without labels."""
from common import *
from aq_source import PROP
def run():
 for f in ('AQ-concept.sha256','source.sha256','choose.sha256','edges.sha256','decisions.sha256'):check_file(f)
 verify_files()
 def load(key):
  r={a['id']:a for a in map(json.loads,Path('results/'+key+'.jl').read_text().splitlines())}
  assert r.keys()==SCOPE
  return r
 E=load('edges');R=load('decisions')
 D=Reader();m=D.m;prompts={};z=Counter();diff=Counter()
 for i in sorted(D.ref):
  e=E[kh(i)];r=R[kh(i)];db=dict(e['pool'])
  if not r['installed']:assert not r['arms'];continue
  p=D.packet(i);L=p['lib'];t=p['table'];n=r['installed'][0]['slot']
  assert n>=10 and not locked(p,n)
  costs=scalar(render(L[t[n]],n),m)
  def check(q):
   j=q['j'];assert j<len(p['bound']) and p['keys'][j] not in p['base'] and q['slot']==n
   tmp=t.copy();tmp[n]=j
   assert len(set(p['keys'][u] for u in tmp))==len(t)
   cards=[render(L[u],a) for a,u in enumerate(tmp)]
   c=cards[n];units=(len(c['lines']),m.count(c['source']),m.count(compact(c)))
   assert list(units)==q['units'] and fits(units,costs) and c['lines']
   random.Random('198-source-final-'+i).shuffle(cards)
   msg=m.instruction+compact(dict(issue=p['issue'],candidates=cards));h=digest(msg)
   assert h==q['digest']!=p['sha']
   assert m.count(m.header+msg+m.end)==q['tokens']<=p['estimate']
  get=[];plain=[];words_in_issue=set(PROP.findall(p['issue']))
  for a in r['installed']:
   check(a);j=a['j'];v=db[j]
   assert v['mentioned']==(p['keys'][j][1].rsplit('.',1)[-1] in words_in_issue)
   if v['kind']=='ordinary':plain.append(j);z['ordinary']+=1
   else:get.append(j);z['getter']+=1
  if get and plain:
   z['competition']+=1;z['competing_getters']+=len(get);z['competing_ordinary']+=len(plain)
   z['competing_getter_visible']+=sum(bool(db[j]['visible']) for j in get)
   z['competing_getter_not_in_issue']+=sum(not db[j]['mentioned'] for j in get)
  if not r['arms']:continue
  z['cases']+=1;assert len(r['arms'])==12
  key=r['arms']['full']['j'];assert key in get
  for arm,v in r['arms'].items():
   check(v);z['arm_records']+=1;diff[arm]+=int(v['j']!=key)
   prompts[(i,v['digest'])]=v['tokens']
   if arm=='no_descriptor' and v['j']!=key:assert v['j'] in plain
 g=json.loads(Path('results/forecast.json').read_text());assert g['difference']==dict(diff)
 assert g['distinct_prompts']==len(prompts) and z['competition']<4 and not g['pass_gate']
 out=dict(checks=z,different=diff,distinct_prompts=len(prompts))
 Path('results/verification.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n');print(dict(z),len(prompts))
if __name__=='__main__':run()
