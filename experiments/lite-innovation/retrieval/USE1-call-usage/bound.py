"""USE1 secondary support bound. Re-express the five conditions directly from Boolean flags.
No selection change or label access. Production and Issue snippets are not required.
"""
from collections import Counter
from pathlib import Path
import hashlib,json,sys
def report(rows):
 assert len(rows)==177
 groups={};totals=Counter()
 def note(row,key):
  groups.setdefault(key,set()).add((row['idx'],row['group']));totals[key]+=1
 def inspect(r):
  for j,m in enumerate(r['matches']):
   if len(m)<2 or m[0][0]>=10:continue
   both=set();loose=set();within=set();inp=set();out=set()
   for f,_,funcs in m:
    for marks in funcs:
     if set(marks)&{3,7}:both.add(f)
     if set(marks)&{1,3,5,7}:inp.add(f)
     if set(marks)&{2,3,6,7}:out.add(f)
     if set(marks)&{1,3,5,7}and set(marks)&{2,3,6,7}:within.add(f)
   loose=inp&out
   assert both<=within<=loose<=inp and loose<=out
   if not both:continue
   note(r,'matched')
   if loose!=both:note(r,'relaxed_nonunique_new')
   if within!=both:note(r,'relaxed_nonunique_new_within')
   if len(both)!=1:continue
   winner=min(both)
   note(r,'eligible')
   if winner!=m[0][0]:note(r,'any_moved')
   if winner>=10:note(r,'any_moved_outside')
   if r['queries'][j][2]=='standalone':note(r,'standalone')
   else:note(r,'explicit_consumer')
   for name,pool in [('no_consumer',inp),('no_input',out),('no_same_call',loose),('same_func',within)]:
    if len(pool)>1:note(r,name+'_more_files')
    if min(pool)!=winner:note(r,name+'_fork')
   if all(min(p)!=winner for p in (inp,out,loose)):note(r,'all_direct_forks')
   yield j,winner,min(loose)
 for row in rows:
  if row['guard']or not row['queries']:continue
  q=list(inspect(row))
  if not q:assert row['choice']is None;continue
  j,w,u=q[0]
  assert row['choice'][0]==j and row['choice'][1]['full']==w and row['choice'][1]['no_same_call']==u
  if w!=u:note(row,'first_pattern_fork')
 keys=['matched','relaxed_nonunique_new','relaxed_nonunique_new_within','eligible','any_moved','any_moved_outside','explicit_consumer','standalone','all_direct_forks','first_pattern_fork']
 for k in ('no_consumer','no_input','no_same_call','same_func'):
  keys.extend((k+'_more_files',k+'_fork'))
 def metrics(k):
  items=groups.get(k,set())
  return dict(question_patterns=totals[k],questions=len(items),groups=len({g for _,g in items}))
 return {k:metrics(k)for k in keys}
if __name__=='__main__':
 assert __debug__
 print(json.dumps(report([json.loads(x)for x in Path(sys.argv[1]).read_text().splitlines()]),indent=2,sort_keys=True))
