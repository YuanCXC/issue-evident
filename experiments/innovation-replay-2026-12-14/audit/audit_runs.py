"""Independent static replay: no imports from experiment modules. Set ../{candidate,workflow,terminal} paths as in the distribution."""
from audit_core import *
from verify_archive import unshuffle
from collections import defaultdict,Counter
import random
def read_checked(p,sha=None):
 raw=p.read_bytes();h=hashlib.sha256(raw).hexdigest()
 if sha:assert h==sha,(p,h)
 rr=rows(p);r={x['iid']:x for x in rr}
 assert len(rr)==len(r)==len(I) and set(r)==set(I)
 print(p.name,h)
 return r
def groupscore(d,sets,full='full'):
 z={}
 for group,ids in sets.items():
  z[group]={'scores':{a:score(m,ids) for a,m in d.items()},
   'pairs':{a:paired(d[full],m,ids) for a,m in d.items() if a!=full}}
  print(group,len(ids),' '.join(a+':'+str(score(m,ids)['hits']) for a,m in d.items()))
  for a in z[group]['pairs']:
   p=z[group]['pairs'][a]
   print(' ',a,'fork',p['changed_members'],'+/-',p['added_targets'], p['lost_targets'],'net',p['net'],p['repo_delta'])
 return z
def candidate():
 rr=read_checked(lab/'candidate/results/predictions.jsonl','fafd7dc13480a9305369744a915c6f822857134d57e9c628057a8cdd3d521738')
 subsets={'all':I,'not_named':[i for i in I if rr[i]['split']!='design'],'transfer':[i for i in I if rr[i]['split']=='audit']}
 z={}
 for family,names in [('A',['full','abl','support']),('B',['full','abl','count','order'])]:
  d={'base':C,**{a:{} for a in names}};fired=[]
  for i,r in rr.items():
   assert keys(r['base'])==unshuffle(i,C[i]); assert r['hash']==data['exchange'][i]['arms']['D']['sha256']
   assert r['cost']==data['exchange'][i]['arms']['D']['estimate']
   b=r[family];act='full' in b
   assert all((a in b)==act for a in names)
   if act:fired.append(i);assert b['n']>=2
   for a in names:
    x=list(keys(r['base']))
    if act:
     v=b[a];slot=r['seat']
     assert v['tokens']<=r['cost'] and v['srctokens']<=r['oldtokens'] and v['lines']<=r['oldlines']
     assert slot>=19 and tuple(r['old'])==x[slot] and tuple(v['key']) not in x
     assert (v['key'][0] in {k[0] for k in x})==(family=='B')
     x[slot]=tuple(v['key'])
    assert len(set(x))==len(C[i])
    d[a][i]=tuple(x)
  print(family,len(fired))
  z[family]=groupscore(d,subsets)
  for g,ids in subsets.items():
   z[family][g]['fires']=len(set(fired)&set(ids))
   z[family][g]['delta']={i:[sorted(anyhits(d['full'],i)-anyhits(C,i)),sorted(anyhits(C,i)-anyhits(d['full'],i))] for i in ids if anyhits(d['full'],i)!=anyhits(C,i)}
 dump('candidate_recomputed.json',z)
def workflow():
 rr=read_checked(lab/'workflow/out/frozen.jsonl','607f9c4b4efcad6cfd2a67bfe94e1cfcfebb4e26973426b61aab02aec6f0bfe5')
 sets={'all':I,'not_named':[i for i in I if not rr[i]['design']],'transfer':[i for i in I if rr[i]['transfer']]}
 d={a:{} for a in rr[I[0]]['skip']}
 for i,r in rr.items():
  assert keys(r['keys'])==unshuffle(i,C[i]);assert r['input_hash']==data['exchange'][i]['arms']['D']['sha256']
  core=bool(set(r['linked'])&set(range(10))) and not any(j>9 for j in r['plan'])
  assert core==r['skip']['unrestricted_no_veto']
  assert r['skip']['full']==(core and not any(j>9 for j in r['issue']+r['ast']))
  for a in d:
   d[a][i]=keys(r['keys'][:10]) if r['skip'][a] else T[i]
   assert len(set(d[a][i]))==10 and set(d[a][i])<=set(C[i])
   if a not in {'unrestricted_no_veto','no_terminal','all_terminal'}:
    assert Counter((R[j],rr[j]['design']) for j in I if rr[j]['skip']['full'])==Counter((R[j],rr[j]['design']) for j in I if rr[j]['skip'][a])
 z=groupscore(d,sets)
 for g,ids in sets.items():
  z[g]['skip_counts']={a:sum(rr[i]['skip'][a] for i in ids) for a in d}
  z[g]['full_skipped_tokens']={a:sum(rr[i]['prompts']+59 for i in ids if rr[i]['skip'][a]) for a in d}
  z[g]['delta']={i:[sorted(anyhits(d['full'],i)-anyhits(T,i)),sorted(anyhits(T,i)-anyhits(d['full'],i))] for i in ids if anyhits(d['full'],i)!=anyhits(T,i)}
 p=lab/'workflow/out/rows.jsonl'
 if p.exists():
  v=read_checked(p)
  for i,r in v.items():
   assert r['skip']==rr[i]['skip'] and r['keys']==rr[i]['keys']
   assert r['historical_terminal_tokens']==rr[i]['prompts']+59
   assert tuple(keys(r['keys'])[j] for j in r['terminal_ids'])==T[i]
  assert sum(x['plan_tokens'] for x in v.values())==898297
  assert sum(x['historical_terminal_tokens'] for x in v.values())==1410647
 dump('workflow_recomputed.json',z)
if __name__=='__main__':candidate();workflow()
