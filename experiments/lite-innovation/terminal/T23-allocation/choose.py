from data import *
ARMS=['full','one','replace','global_count','conditional','confidence','binary','alert','confidence_old','uniform','random','unchanged']
def assign(R,X,ids,mode,arm):
 out={};extra=[];fixed=0
 for i in ids:
  r=R[i];t=X[i][mode];assert r['iid']==X[i]['iid']
  if arm=='unchanged':out[i]=r[mode];continue
  if arm=='uniform':out[i]=t['core']+t['extra'][:2];continue
  out[i]=t['core'].copy()
  if arm=='alert':q=[r['alarms']['minus']/(j+1) for j in range(6)]
  elif arm=='confidence_old':q=[(1+r['alarms']['max_low'])/(j+1)for j in range(6)]
  elif arm=='random':q=sorted([int(digest(('T23'+r['iid']+':'+str(j)).encode()),16)for j in range(6)],reverse=True)
  else:q=t[arm]
  cand=t['alt']if arm=='binary'else t['extra']
  assert len(q)==len(cand)==6 and q==sorted(q,reverse=True)
  for j,(a,sc)in enumerate(zip(cand,q)):
   extra.append((-sc,j,digest(('T23-order'+r['iid']).encode()),i,a))
 for _,_,_,i,a in sorted(extra)[:2*len(ids)]:out[i].append(a)
 assert sum(map(len,out.values()))==10*len(ids)
 for i,v in out.items():
  assert len(v)==len(set(v)) and 8<=len(v)<=14 and 0<=min(v)<=max(v)<R[i]['count']
  if arm!='unchanged':assert v[:8]==X[i][mode]['core']
 return out
def scopes(R):
 exposed=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396'.split())
 return dict(all=list(range(len(R))),audit=[i for i,r in enumerate(R)if r['audit']],transfer=[i for i,r in enumerate(R)if r['transfer']],stricter=[i for i,r in enumerate(R)if r['iid'].split('__')[-1]not in exposed])
def run(R,X,mode,ids):
 groups=defaultdict(list)
 for i in ids:groups[R[i]['repo']].append(i)
 A={}
 for arm in ARMS:
  A[arm]={}
  for repo,rows in groups.items():A[arm].update(assign(R,X,rows,mode,arm))
 return A
if __name__=='__main__':
 R=unpack('numeric.z64');X=unpack('offers.z64')
 for mode in ('T21','D'):
  for title,ids in scopes(R).items():
   p=run(R,X,mode,ids);a=p['full']
   print(mode,title,len(ids),Counter(len(v)for v in a.values()),{k:sum(set(a[i])!=set(v[i])for i in ids)for k,v in p.items()})
