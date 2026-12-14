"""Descriptive audit after no-label decisions. No respecification of the gate."""
from rank import *
def run():
 verify_files()
 for f in ('AN-concept.sha256','inventory.sha256','projection.sha256','AN-rank.sha256','rank.sha256','prediction.sha256'):check_file(f)
 def table(s):
  out={r['id']:r for r in map(json.loads,Path('results/'+s+'.jl').read_text().splitlines())}
  assert out.keys()==SCOPE
  return out
 C=table('projection');R=table('decisions')
 stats=Counter();checks=Counter();diff=Counter();active=Counter();prompts={};signs=Counter()
 D=Reader();m=D.m
 for i in sorted(D.ref):
  p=D.packet(i);r=R[kh(i)];a=r['arms'];old=set(p['base'])
  L=p['lib'][:len(p['lib'])-len(D.add[i]['extra'])]
  out,roots,total,uniq=plan_rows(p,m,L)
  c=C[kh(i)]
  for j,metrics in c['features']:
   z=Counter(metrics)
   if not z['op']:continue
   signs['offered']+=1
   if z['direct']==z['op']:signs['perfect']+=1
   elif z['direct']:signs['partial_positive']+=1
   else:signs['zero']+=1
   signs['source_diff']+=int(z['unbound']!=z['direct']);signs['debit_diff']+=int(z['passive']!=0)
  rows={tuple(b['options']):b['arms'] for b in p['plans']}
  for (mode,P),(before,_,__,___) in out.items():
   if len(P)>2:continue
   exts=[z for z in roots if z not in P and (mode,P+(z,)) in out]
   for x,y in permutations(exts,2):
    A,X,ta,la=out[mode,P+(x,)];B,Y,tb,lb=out[mode,P+(y,)]
    if not X or len(X)!=len(Y) or len(A)!=len(B):continue
    for j in roots[x]-roots[y]-before:
     if p['keys'][j] in old:continue
     stats['events']+=1
     key=('x' if j in A else '-')+('y' if j in B else '-')
     stats[key]+=1
     if j in X:stats['by_added_x']+=1
     if j in Y:stats['by_added_y']+=1
     if ta==tb and la==lb:stats['tight_'+key]+=1
     if j in A:
      item=[u for u in rows[P+(x,)][mode]['cards'] if p['keys'][u]==p['keys'][j]]
      assert len(item)==1
      if not lines(L[item[0]]):stats['x_no_lines']+=1
  if not a:continue
  assert set(a)==set(ARMS)
  checks['cases']+=1;active.update(r['active']);t=p['table']
  n=a['full']['slot'];assert n>=10 and not locked(p,n)
  old_card=render(p['lib'][t[n]],n)
  for name,v in a.items():
   j=v['j'];assert n==v['slot'] and j<len(p['bound']) and p['keys'][j] not in old
   checks['arm_records']+=1;diff[name]+=int(j!=a['full']['j'])
   table2=t.copy();table2[n]=j;assert len(set(p['keys'][k] for k in table2))==len(t)
   cards=[render(p['lib'][k],z) for z,k in enumerate(table2)]
   new=cards[n]
   units=(len(new['lines']),m.count(new['source']),m.count(compact(new)))
   assert fits(units,scalar(old_card,m)) and list(units)==v['units']
   random.Random('198-source-final-'+i).shuffle(cards)
   text=m.instruction+compact(dict(issue=p['issue'],candidates=cards))
   h=digest(text);assert h==v['digest']!=p['sha']
   key=(i,h)
   if key not in prompts:prompts[key]=m.count(m.header+text+m.end)
   assert prompts[key]==v['tokens']<=p['estimate']
 g=json.loads(Path('results/forecast.json').read_text());z=json.loads(Path('results/inventory.json').read_text())['counts']
 assert stats['events']==z['matched_exposures']
 assert g['difference']==dict(diff) and g['active']==dict(active) and g['distinct_modified_prompts']==len(prompts)
 assert checks['cases']==g['counts']['matched_cases'] and not g['pass_gate']
 result=dict(signs=signs,events=stats,checks=checks,distinct_prompts=len(prompts))
 Path('results/verification.json').write_text(json.dumps(result,indent=1,sort_keys=True)+'\n')
 print(result)
if __name__=='__main__':run()
