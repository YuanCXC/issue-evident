from context import *
def reseat(x):
 focus={k[0] for k in x.base[:10]}
 def protect(t):
  return t in x.p['fallback'] or str(t) in x.p['facts'] or re.search(r'(?<!\w)'+re.escape(x.keys[t][1].split('.')[-1])+r'(?!\w)',x.p['issue'])
 seats=[n for n,j in enumerate(x.table) if n>=len(x.p['fallback']) and x.base[n][0] not in focus and not protect(j)]
 if not seats:return False
 x.seat=n=max(seats,key=lambda n:(x.count[x.base[n][0]]>=2,x.d.m.count(compact(render(x.lib[x.table[n]],n))),n))
 slot=x.table[n];x.old=old=render(x.lib[slot],n);x.lim=x.d.m.count(compact(old));x.smax=x.d.m.count(old['source']);x.lmax=len(old['lines'])
 x.result.update(seat=n,oldslot=slot,old=x.base[n],oldtokens=x.smax,oldlines=x.lmax,oldcard=x.lim)
 return True
NAMED=DESIGN | {'django-13230','django-13265','django-11583','django-12284','pytest-5692','pylint-7114','scikit-learn-11040','scikit-learn-10508','scikit-learn-25747','requests-2148','sphinx-10451','astropy-12907','sympy-22840','sympy-18621','flask-5063'}
def is_prior(iid):return iid.rsplit('__',1)[-1] in NAMED
def geometry(x):
 if not reseat(x):return {},{}
 starts={k:(min(x.lib[i]['source_lines']),max(x.lib[i]['source_lines'])) for k,i in x.rank.items() if x.lib[i]['source_lines']}
 byfile=defaultdict(list)
 for k,v in starts.items():byfile[k[0]].append(v[0])
 ordinal={(f,s):n for f,rows in byfile.items() for n,s in enumerate(sorted(set(rows)))}
 profile={}
 for k in x.by:
  if k in x.seen or k[0] not in x.paths:continue
  feasible=x.feasible(k)
  if not feasible:continue
  assert k in starts
  j,c,ts=feasible;lo,hi=starts[k];dmin=[10**7]*8
  for i,t in enumerate(x.base[:20]):
   if t[0]!=k[0] or t not in starts:continue
   tlo,thi=starts[t];d=abs(lo-tlo)
   dmin[7]=min(dmin[7],d)
   if i<5:dmin[6]=min(dmin[6],d)
   if i>=10:continue
   anchors=x.lib[x.table[i]]['source_lines']
   diffs=[d,abs(hi-thi),abs(lo+hi-tlo-thi)/2,max(0,lo-thi,tlo-hi),abs(ordinal[k[0],lo]-ordinal[t[0],tlo]),abs(min(c['lines'])+max(c['lines'])-min(anchors)-max(anchors))/2]
   for h,v in enumerate(diffs):dmin[h]=min(dmin[h],v)
  profile[k]=tuple(dmin)+(x.info(ts),)
 names=('full','end','center','interval','ordinal','visible_center','first5','first20')
 scores={n:(lambda v,i=i:(-v[i],v[-1])) for i,n in enumerate(names)}
 scores['lex']=lambda v:v[-1]
 return profile,scores
