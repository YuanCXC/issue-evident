from predict_P import *
DUAL=('full','two_near','two_interval','no_role','no_missing','prior_minus','fields','ordinary045','order')
def base_repr(s):
 frozen=old_choices(s)
 def torec(a):
  return dict(swaps=[] if not a else [[a['seat'],a['index']]],hash=s['hash'] if not a else a['hash'],tokens=s['cost'] if not a else a['tokens'])
 return {k:torec(v) for k,v in frozen.items()}
def second(x,n1):
 f={k[0] for k in x.base[:10]}
 choices=[n for n in range(len(x.table)) if n!=n1 and not protect(x,n)]
 if not choices:return None
 return max(choices,key=lambda n:(x.base[n][0] not in f,x.count[x.base[n][0]]>=2,x.d.m.count(compact(render(x.lib[x.table[n]],n))),n))
def start_candidates(x):
 starts={k:(min(x.lib[j]['source_lines']),max(x.lib[j]['source_lines'])) for k,j in x.rank.items() if x.lib[j]['source_lines']}
 loc=defaultdict(list)
 for t in x.base[:10]:
  if t in starts:loc[t[0]].append(starts[t])
 data={}
 for k in x.by:
  if k in x.seen or k[0] not in x.paths or k not in starts:continue
  f=x.feasible(k)
  if f is None:continue
  lo,hi=starts[k];peers=loc[k[0]]
  near=min((abs(lo-a) for a,b in peers),default=10**7)
  inter=min((max(0,lo-b,a-hi) for a,b in peers),default=10**7)
  data[k]=(near,inter,-x.info(f[2]),x.rank[k])
 return data
def extra_files(x,iid):
 paths=sorted({k[0] for k in x.by})
 return {name:[paths[t] if t>=0 else None for t in l] for name,l in RANKS[iid].items()}
def choose(x,iid,first):
 data=start_candidates(x);files=extra_files(x,iid)
 names={};info={}
 for arm,idx in [('two_near',0),('two_interval',1)]:
  opts=[k for k in data if k!=first[arm]]
  if not opts:return {},{'reason':'few same-file choices'}
  names[arm]=min(opts,key=lambda k:(data[k][idx],data[k][2:]))
 cache={}
 def options(file):
  if file not in cache:
   z={}
   for k in x.by:
    if k[0]!=file or k in x.seen or k==first['full']:continue
    f=x.feasible(k)
    if not f:continue
    _,c,ts=f
    z[k]=(x.info(supported(c,ts)),x.info(ts),-x.rank[k])
   cache[file]=z
  return cache[file]
 for arm,route in [('full','P5'),('no_role','P5'),('no_missing','P5'),('prior_minus','P5minus'),('fields','fields'),('ordinary045','045'),('order','P5')]:
  opts={}
  for f in files[route]:
   if f is None or (arm!='no_missing' and f in x.paths):continue
   opts=options(f)
   if opts:break
  if not opts:return {},{'reason':'no joint file options'}
  best=max(opts,key=lambda k:opts[k][1:] if arm=='no_role' else opts[k][-1] if arm=='order' else opts[k])
  names[arm]=best
  if arm=='full':
   assert best[0] not in x.paths
   info={'pool':sorted(x.rank[k] for k in opts),'role':int(opts[best][0]>0)}
 return names,info
def run_row(d,iid,s,decide=choose,armnames=DUAL):
 rec=base_repr(s)
 fallback={name:rec['interval' if name=='two_interval' else 'near'] for name in armnames}
 if not rec['near']['swaps']:return {**rec,**fallback},{'reason':'S inactive'}
 x=Context(d,iid);n=second(x,s['seat']);assert x.active
 if n is None:return {**rec,**fallback},{'reason':'no second seat'}
 at(x,n);original=old_choices(s)
 first={name:tuple(original['interval' if name=='two_interval' else 'near']['key']) for name in armnames}
 z,meta=decide(x,iid,first)
 if not z:return {**rec,**fallback},meta
 meter={};extra={}
 for name in armnames:
  a=original['interval' if name=='two_interval' else 'near'];idx=x.feasible(z[name])[0]
  swaps=[[a['seat'],a['index']],[n,idx]]
  identity=(a['index'],idx)
  if identity not in meter:
   t=x.table.copy()
   for pos,j in swaps:t[pos]=j
   assert a['seat']!=n and len(set(x.keys[j] for j in t))==len(x.base)
   meter[identity]=d.m.meter(iid,x.p['issue'],x.lib,t)
  h,cost=meter[identity]
  if cost>s['cost']:return {**rec,**fallback},{'reason':'prompt cap'}
  extra[name]=dict(swaps=swaps,hash=h,tokens=cost)
 return {**rec,**extra},meta
def run_label(label,decide=choose,armnames=DUAL):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 S=readmap(DATA);d=Data();rows=[];diag=Counter();start=time.time()
 for iid,s in sorted(S.items()):
  if s['excluded'] or is_prior(iid):continue
  rec,meta=run_row(d,iid,s,decide,armnames)
  diag[meta.get('reason','two seats')]+=1
  rows.append(dict(iid=iid,split=s['split'],repo=iid.split('__')[0],arms=rec,meta=meta))
  if len(rows)%50==0:print(len(rows),dict(diag),round(time.time()-start,1),flush=True)
 assert len(rows)==263
 path=Path('results/'+label+'.jsonl')
 path.write_text(''.join(compact(r)+'\n' for r in rows),encoding='utf8')
 h=filehash(path);print(h,dict(diag),flush=True)
 Path('results/'+label+'.sha256').write_text(h+'  '+str(path)+'\n')
if __name__=='__main__':run_label('Q')
