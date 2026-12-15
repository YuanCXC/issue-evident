"""Anonymous USE1 projection replay; every expression is a flag set, not source text."""
import json,sys
from pathlib import Path
from collections import Counter,defaultdict
DIRECT=['no_consumer','no_input','no_same_call']
SIMPLE=['old_slot','arity','decl','bm','original']
ALL=['full',*DIRECT,*SIMPLE,'same_func']
def inspect(group):
 offered={k:[]for k in ALL}
 for f,decl,funcs in group:
  assert decl in (0,1)and funcs and all(a and all(isinstance(b,int)and 0<=b<=7 for b in a)for a in funcs)
  items={v for vals in funcs for v in vals}
  a=any(v&1 for v in items);b=any(v&2 for v in items)
  if any((v&3)==3 for v in items):offered['full'].append(f)
  if a:offered['no_consumer'].append(f)
  if b:offered['no_input'].append(f)
  if a and b:offered['no_same_call'].append(f)
  if any(any(v&1 for v in vs)and any(v&2 for v in vs)for vs in funcs):offered['same_func'].append(f)
  if any(v&4 for v in items):offered['arity'].append(f)
  if decl:offered['decl'].append(f)
  offered['old_slot'].append(f)
 assert set(offered['full'])<=set(offered['same_func'])<=set(offered['no_same_call'])<=set(offered['no_consumer'])&set(offered['no_input'])
 return offered
def first(group,bm):
 offered=inspect(group);ids=offered['old_slot']
 if len(ids)<2 or ids[0]>=10 or len(offered['full'])!=1:return
 wins={k:(v[0]if v else None)for k,v in offered.items()}
 j=max(ids,key=lambda f:bm[f])
 wins['bm']=j if bm[j]>0 else None
 wins['original']=ids[0]
 return wins
def choose(row):
 for i,m in enumerate(row['matches']):
  w=first(m,row['bm'])
  if w is not None:return [i,w]
 return None
def top(n,seat,proposal):
 assert 10<=n<=50 and 0<=seat<10
 out=list(range(n))
 if proposal is not None:
  assert seat<=proposal<n
  out.remove(proposal);out.insert(seat,proposal)
 assert out[:seat]==list(range(seat)) and len(set(out[:10]))==10
 return out[:10]
def verify(rows):
 assert len(rows)==177 and [x['idx']for x in rows]==list(range(177))
 totals=Counter();num=Counter();repos=defaultdict(set)
 def add(k,x,n=1):
  if n:num[k]+=1;repos[k].add(x['group'])
 def stat(k):return [num[k],len(repos[k])]
 stages=['paired_slot','competing','competing_top10','any_joint','unique','beyond_original','additional_no_consumer','additional_no_input','additional_no_same_call','additional_same_func']
 for row in rows:
  if row['guard']:add(row['guard'],row);continue
  add('eligible',row)
  q=row['queries'];n=row['n'];assert 10<=n<=50
  if not q:continue
  add('examples',row);totals['patterns']+=len(q)
  totals.update(row['stats'])
  assert len(q)==len(row['matches'])and len(row['bm'])==n
  used=Counter()
  for m in row['matches']:
   if not m:continue
   a=inspect(m);ids=a['old_slot'];assert ids==sorted(set(ids))and 0<=min(ids)<=max(ids)<n
   used['paired_slot']+=1
   if len(ids)<2:continue
   used['competing']+=1
   if ids[0]>=10:continue
   used['competing_top10']+=1
   if not a['full']:continue
   used['any_joint']+=1
   if len(a['full'])!=1:continue
   used['unique']+=1
   if a['full'][0]!=ids[0]:used['beyond_original']+=1
   for k in [*DIRECT,'same_func']:
    if len(a[k])>1:used['additional_'+k]+=1
  totals.update(used)
  for k in stages:add(k,row,used[k])
  z=choose(row)
  assert z==row['choice']
  if z is None:continue
  add('active',row)
  j,w=z
  seat=w['original'];winner=w['full']
  a=inspect(row['matches'][j])
  orders={k:top(n,seat,v)for k,v in w.items()}
  for k in ALL:
   support=w[k]is not None
   add((k,'supported'),row,support)
   add((k,'moved'),row,orders[k]!=orders['original'])
   add((k,'changed_members'),row,set(orders[k])!=set(orders['original']))
   add((k,'different'),row,orders[k]!=orders['full'])
   add((k,'true_fork'),row,support and orders[k]!=orders['full'])
   add((k,'real_member_fork'),row,support and set(orders[k])!=set(orders['full']))
   if k in DIRECT or k=='same_func':add((k,'extra_files'),row,len(a[k])>1)
 assert num['prior']==6 and num['eligible']==171 and num['active']==num['unique']
 passed=num['full','moved']>=8 and all(num[k,'true_fork']>=6 and len(repos[k,'true_fork'])>=2 for k in DIRECT)and all(num[k,'true_fork']>0 for k in SIMPLE)
 return dict(positions=len(rows),gate=passed,stages={k:stat(k)for k in ['prior','additional','eligible','examples',*stages,'active']},totals=dict(totals),controls={k:{a:stat((k,a))for a in ['supported','moved','changed_members','different','true_fork','real_member_fork']+(['extra_files']if k in DIRECT or k=='same_func'else [])}for k in ALL})
if __name__=='__main__':
 assert __debug__
 print(json.dumps(verify([json.loads(x)for x in Path(sys.argv[1]).read_text().splitlines()]),sort_keys=True,indent=2))
