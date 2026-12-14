"""Independent physical file removal (development only). No labels or stored responses."""
from engine import *
import time
def check(r,A,P,commit):
 i=r['iid'];pkt=json.load(gzip.open(P/(i+'.json.gz')))
 q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue'];w=list(dict.fromkeys(words(q)));Q=set(w[:48]);query=set(w)
 D=source(A,dict(iid=i,commit=commit));evaluate,stats=learn(D,Q,query);assert stats==r['stats']
 k=tuple(r['I5']['arms']['full']['key']);cand=D[k];ys=cand[7]-query;xs=Q-cand[9]
 # Count templates independently. Mark duplicate groups; remove candidate file before fitting.
 seen=set();banned=set()
 for a in D.values():
  sig=a[6]
  if not sig:continue
  banned.update(seen.intersection(sig));seen.update(sig)
 train=defaultdict(list);excluded=set()
 for (p,name),a in sorted(D.items()):
  if p==k[0]:
   if a[6]:excluded.update(a[6])
   continue
  if a[6] and a[7] and a[8] and not banned.intersection(a[6]):train[p].append((a[8]&xs,a[7]-query,a[6]))
 pairs=Counter();wrong=Counter();topic=Counter();paired=Counter();shuffled=Counter();raw=Counter();scope=Counter();freq=Counter();N=0;files=0
 for p,v in train.items():
  if len(v)<2:continue
  assert p!=k[0] and all(not excluded.intersection(row[2]) for row in v)
  files+=1;N+=len(v)
  left=defaultdict(set);right=defaultdict(set)
  for j,(a,b,_) in enumerate(v):
   for x in a:left[x].add(j)
   for y in b&ys:right[y].add(j);freq[y]+=1
  for x,u in left.items():
   for y,t in right.items():
    n=len(v);count=len(t&u);rot=len(t&{(j+1)%n for j in u});prod=len(t)*len(u)
    pairs[x,y]+=count;wrong[x,y]+=rot
    topic[x,y]+=(prod*UNIT+n//2)//n
    paired[x,y]+=count*n>prod;shuffled[x,y]+=rot*n>prod;raw[x,y]+=count>0;scope[x,y]+=1
 maxima=[0.,0.,0.,0.]
 for key,s in scope.items():
  if s<2:continue
  x,y=key;assert x not in cand[9] and y not in query and y in cand[7]
  u=math.log((N+1)/(freq[y]+.5));a=pairs[key];b=wrong[key];e=topic[key]/UNIT
  if paired[key]>=2 and a>e:maxima[0]=max(maxima[0],math.log((1+a)/(1+e))*u)
  maxima[1]=max(maxima[1],math.log1p(e)*u)
  if shuffled[key]>=2 and b>e:maxima[2]=max(maxima[2],math.log((1+b)/(1+e))*u)
  if raw[key]>=2:maxima[3]=max(maxima[3],math.log1p(a)*u)
 assert maxima[0]>0 and tuple(maxima)==evaluate(k)
 return dict(verified=1,files=files,retained=N)
def run(R,A,P):
 frozen();chosen=sorted(selected(R));check_ids=chosen[::12]
 M={r['iid']:r['commit'] for r in chosen_lines(A/'cases.jl',set(check_ids))}
 data=Counter();snapshot={}
 for i in check_ids:
  x=None
  for attempt in range(240):
   for p in sorted(Path('.').glob('stage-*.jl')):
    with p.open() as f:
     for ln in f:
      if i in ln and ln.endswith('\n'):
       obj=json.loads(ln)
       if obj['iid']==i:x=obj;break
    if x:break
   if x:break
   time.sleep(2)
  assert x
  snapshot[i]=sha(json.dumps(x,sort_keys=True).encode());data['sample']+=1
  if not x['I5']['arms']['full']:data['unchanged']+=1;continue
  data.update(check(x,A,P,M[i]))
 for attempt in range(240):
  if Path('sealed.json').exists():break
  time.sleep(2)
 s=json.load(open('sealed.json'));assert sha(Path('decisions.jl').read_bytes())==s['digest']
 X=load('decisions.jl')
 assert all(sha(json.dumps(X[i],sort_keys=True).encode())==h for i,h in snapshot.items())
 return dict(data)
if __name__=='__main__':print(json.dumps(run(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
