from policy import *
def calc(R,T,A,mode,paths='fallback'):
 c=Counter()
 for r in R:
  i=r['id'];t=T[i];n=t['n'];hit=t['hit'];old=t['file']in r['files']['implicit']
  act=mode in A[i];new=(t['file']in r['files'][paths])if act else old
  c.update(issues=1,empty=int(not n),including_new=int(not n and t['new']),goals=n,retained=0 if act else hit,before=hit,
    function_issues=int(not act and bool(hit)),singles=int(n==1 and not act and hit),multi_complete=int(n>1 and n==hit and not act),
    file_after=int(new),file_before=int(old),file_added=int(new and not old),file_dropped=int(old and not new),
    empty_file_after=int(not n and new),empty_file_before=int(not n and old))
  c.update(switched=int(act),empty_switched=int(act and not n),help=int(act and not n and new),
    new_help=int(act and not n and new and not old),existing_help=int(act and not n and new and old),
    file_miss_empty=int(act and not n and not new),wrong=int(act and n>0),
    wrong_but_file_hit=int(act and n>0 and new),lost_issues=int(act and hit>0),lost_goals=hit if act else 0,
    wrong_from_miss=int(act and n>0 and not hit),avoided_lists=int(act and not n))
 assert c['before']==c['lost_goals']+c['retained']and c['help']==c['new_help']+c['existing_help']
 assert c['switched']==c['wrong']+c['help']+c['file_miss_empty']
 return c
def run():
 verify('freeze.sha256');verify('sealed.sha256')
 R=get('observed.b64');T=get('targets.json');A={}
 for name in sorted(set(r['repo']for r in R)):
  z=get('sealed/'+name+'.json')
  assert set(z['actions'])=={r['id']for r in R if r['repo']==name}
  assert z['n_train']==sum(r['dev']and r['repo']!=name and not r['protect']for r in R)
  A.update(z['actions']);L=get('train/'+name+'.json')
  assert set(L)=={r['id']for r in R if r['repo']==name and r['dev']}
  for r in R:
   i=r['id'];t=T[i]
   if i in L:assert L[i]==[int(not t['n']and t['file']in r['files']['fallback']),int(t['hit']>0)]
 assert len(T)==len(A)==len(R)==263
 d={}
 for k,s in [('all',R),('dev',[r for r in R if r['dev']]),('audit',[r for r in R if not r['dev']])]:
  d[k]={m:calc(s,T,A,m)for m in ['unchanged']+MODES}
  d[k]['path_control']={p:calc(s,T,A,'full',p)for p in ('implicit','plain','original')}
  assert all(d[k][m]['switched']==dict(all=13,dev=9,audit=4)[k]for m in MODES)
 d['repos']={g:{m:calc([r for r in R if r['repo']==g],T,A,m)for m in ('full','no_role','no_loss')}for g in sorted(set(r['repo']for r in R))}
 d['full_differences']={m:sum(('full'in a)!=(m in a)for a in A.values())for m in MODES}
 d['capacity']={k:{p:sum(not T[r['id']]['n']and T[r['id']]['file']in r['files'][p]for r in s)for p in ('implicit','fallback','original','plain')}for k,s in (('all',R),('dev',[r for r in R if r['dev']]),('audit',[r for r in R if not r['dev']]))}
 d['empty_file_new_cap_implicit']={p:sum(not T[r['id']]['n']and T[r['id']]['file']in r['files'][p]and T[r['id']]['file']not in r['files']['implicit']for r in R)for p in ('plain','fallback','original')}
 d['actions']=[dict(id=r['id'],repo=r['repo'],dev=r['dev'],changed=A[r['id']],targets=T[r['id']]['n'],original_hits=T[r['id']]['hit'],file_hit={p:int(T[r['id']]['file']in z)for p,z in r['files'].items()})for r in R if A[r['id']]]
 print('cap',d['capacity'],d['empty_file_new_cap_implicit'])
 cols='switched empty_switched help new_help wrong wrong_from_miss lost_goals retained file_added'.split();print(cols,'dev/audit help')
 for m in ['unchanged']+MODES:
  print(m,*[d['all'][m][q]for q in cols],d['dev'][m]['help'],d['audit'][m]['help'])
 print('controls', {p:(x['help'],x['new_help'])for p,x in d['all']['path_control'].items()})
 print('diff',d['full_differences'])
 store('summary.json',d)
if __name__=='__main__':run()
