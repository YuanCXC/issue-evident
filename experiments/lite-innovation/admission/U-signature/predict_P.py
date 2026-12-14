from bench import *
RANKS=json.loads(Path('ranks_P.json').read_text())
ROLELINE=re.compile(r'^(?:async\s+def|def|if|elif|while|for|assert|return|raise|except|yield)\b')
def supported(c,ts):
 role=set()
 for line in c['source'].splitlines():
  s=line.split('#',1)[0].strip()
  if not s or s.startswith(('"""',"'''")):continue
  if ROLELINE.search(s):role.update(words(s))
  role.update(words(' '.join(CALL.findall(s))))
 return ts&role
ARM=('full','no_roles','count','order','prior_minus','fields','original045','first_missing','main_prior')
def action(d,iid,s,arms):
 near=arms['near'];extra={n:near for n in ARM};meta=Counter();pools={}
 if not near:return extra,meta,pools
 x=Context(d,iid);assert x.active and reseat(x) and x.seat==s['seat']
 paths=sorted({k[0] for k in x.by})
 files={name:[paths[t] if t>=0 else None for t in indices] for name,indices in RANKS[iid].items()}
 cache={}
 def choices(f):
  if not f or f in x.paths:return {}
  if f not in cache:
   vals={}
   for k in x.by:
    if k[0]!=f:continue
    q=x.feasible(k)
    if not q:continue
    _,card,ts=q;role=supported(card,ts)
    vals[k]=(x.info(role),x.info(ts),len(ts),-x.rank[k])
   cache[f]=vals
  return cache[f]
 for name in ARM:
  source={'prior_minus':'P5minus','fields':'fields','original045':'045','main_prior':'main'}.get(name,'P5')
  fs=files[source] if name=='first_missing' else files[source][:1]
  opts={}
  for f in fs:
   opts=choices(f)
   if opts:break
  if not opts:continue
  pools[name]=sorted(x.rank[k] for k in opts);meta[name+'_activated']+=1
  def score(k):
   typed,raw,count,idx=opts[k]
   if name=='no_roles':return (raw,idx)
   if name=='count':return (count,idx)
   if name=='order':return (idx,)
   return (typed,raw,idx)
  key=max(opts,key=score);assert key[0] not in x.paths
  if name=='full':
   meta['role_evidence']+=int(opts[key][0]>0);meta['alternatives']+=len(opts)
  extra[name]=row(x,key)
 return extra,dict(meta),pools
if __name__=='__main__':main('P',action)
