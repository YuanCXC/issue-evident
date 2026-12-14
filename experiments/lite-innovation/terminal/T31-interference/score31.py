"""Post-seal only. Every score is one observed answer, not an inferred response."""
from select31 import *
from collections import Counter
def metrics(t):return {j for j,x in enumerate(t[1])if x>=0 and t[0]>>x&1}
def vis(t):return {j for j,x in enumerate(t[1])if x>=0}
def detail(r,T,mask,pred,cond):
 old=r['alias'][3];i=r['id'];d=T[i];x=metrics(d[old]);n=len(d[old][1])
 valid,chosen=mask
 active=bool(pred and (cond=='same_calls'or pred['score']['shortest']>=0))
 assert valid==active
 options=[old]+([pred['alt']]if active else[])
 best=max(len(metrics(d[h]))for h in options)
 stable=set()
 if active:
  a=pred['alt'];u=pred['slot']
  stable={k for k,v in enumerate(d[old][1])if v>=0 and v!=u}
  assert all(d[old][1][j]==d[a][1][j]for j in stable)
  assert cond!='budget'or d[a][2]<=d[old][2]
 def one(h):
  assert h in options and d[h][0].bit_count()==10
  y=metrics(d[h]);p=y-x;m=x-y
  return dict(changed=int(h!=old),hit=len(y),cover=len(vis(d[h])),g=len(p),l=len(m),cg=len(p&stable),cl=len(m&stable),single=int(n==1 and len(y)==1),multi=int(n>1 and len(y)==n),wins=int(len(y)>len(x)),losses=int(len(y)<len(x)),inp=d[h][2],out=d[h][3],tokens=sum(d[h][2:]),up=int(d[h][2]>d[old][2]),mac=len(y)/n if n else 0)
 assert chosen['D']==old and tuple(chosen)==ARMS
 ans={k:one(h)for k,h in chosen.items()}
 return dict(n=n,eligible=int(active),best=best,arms=ans,oracle_plus=int(best>len(x)),common_cap=max(len(metrics(d[h])&stable)-len(x&stable)for h in options))
def summarize(rows):
 c=Counter();w={k:Counter()for k in ARMS}
 for d in rows:
  n=d['n'];c.update(issues=1,targets=n,has=int(n>0),singles=int(n==1),multis=int(n>1),elig=d['eligible'],posthoc=d['best'],posthoc_pos=d['oracle_plus'],posthoc_common=d['common_cap'])
  for k,m in d['arms'].items():w[k].update(m)
 for k,v in w.items():v['mac']=round(v['mac']/max(1,c['has']),8)
 return dict(c=c,arms=w)
def evaluate(R,T,logs,cond):
 D={};loss={k:Counter()for k in ('all','dev','audit')}
 for r in R:
  i=r['id'];data=logs[r['repo']];p=data['pred'][i];m=data[cond][i]
  D[i]=detail(r,T,m,p,cond)
  if m[0]:
   old=r['alias'][3];a=p['alt'];j=[j for j in range(len(r['disp']))if j!=p['slot']]
   dy=[(T[i][a][0]>>v&1)-(T[i][old][0]>>v&1)for v in j]
   for k in ('all','dev'if r['dev']else'audit'):
    z=loss[k];z.update(rows=1,cards=len(j),flip=sum(abs(t)for t in dy))
    for s in ('generic','common'):z[s]+=sum((y-yh)**2 for y,yh in zip(dy,p[s]))
 for z in loss.values():
  for s in ('generic','common','zero'):z[s]=round(z[s if s!='zero'else'flip']/z['cards'],10)
 out={'all':summarize(D.values()),'dev':summarize(D[r['id']]for r in R if r['dev']),'audit':summarize(D[r['id']]for r in R if not r['dev']),'strict':summarize(D[r['id']]for r in R if r['strict'])}
 assert out['all']['arms']['D']['hit']==184 and out['all']['c']['targets']==276
 assert out['audit']['arms']['D']['hit']==59 and out['audit']['c']['targets']==90
 repos={}
 for name in sorted(logs):
  s=summarize(D[r['id']]for r in R if r['repo']==name)
  assert len({s['arms'][a]['changed']for a in ('full','mismatch','equal_direct')})==1
  repos[name]=dict(n=s['c']['issues'],elig=s['c']['elig'],hit={k:v['hit']for k,v in s['arms'].items()},full_gain=s['arms']['full']['g'],full_loss=s['arms']['full']['l'],omit_net=(out['all']['arms']['full']['hit']-184)-(s['arms']['full']['hit']-s['arms']['D']['hit']))
 changes=[]
 for r in R:
  i=r['id'];d=D[i]
  if not d['eligible']:continue
  pr=logs[r['repo']]['pred'][i];x=d['arms']['full'];old=r['alias'][3];a=pr['alt']
  changes.append(dict(id=i,repo=r['repo'],dev=r['dev'],old=old,alternative=a,activated=[k for k,w in d['arms'].items()if w['changed']],before=sorted(metrics(T[i][old])),after=sorted(metrics(T[i][a])),full_common_gain=x['cg'],full_common_loss=x['cl']))
 return dict(scopes=out,errors=loss,repositories=repos,per_issue=changes)
def run():
 verify('freeze.sha256');verify('sealed.sha256')
 R=get('candidate.b64');T=get('truth.b64');logs={p.stem:get(p)for p in Path('sealed').glob('*.json')}
 assert set(logs)==set(r['repo']for r in R)
 totals={};raw={}
 for k,name in enumerate(M):
  raw[name]=sum(len(metrics(T[r['id']][r['alias'][k]]))for r in R)
 print('unrestricted fixed references',raw)
 for cond in ('budget','same_calls'):
  z=evaluate(R,T,logs,cond);totals[cond]=z
  print(cond,z['scopes']['all']['c'],z['errors']['all'])
  for k in ARMS:
   q=z['scopes']['all']['arms'][k]
   print(k,*[q[j]for j in ('changed','hit','g','l','cg','cl','single','multi','tokens')],*[z['scopes'][s]['arms'][k]['hit']for s in ('dev','audit','strict')])
  print('net by repo',{n:(m['full_gain'],m['full_loss'])for n,m in z['repositories'].items()if m['full_gain']or m['full_loss']})
 store('results.json',dict(raw=raw,**totals))
if __name__=='__main__':run()
