"""Pre-fix lexical index and history projection. No target imports, models or network access."""
from lineage import integration
from offline import history,words,eligible,load,sha,frozen
from localmeta import batches
from pathlib import Path
from collections import Counter,defaultdict
import re,json,tarfile,math,gzip,sys,hashlib,functools
decl=re.compile(r'(?m)^[ \t]*(?:async\s+)?(?:class|def)\s+([a-zA-Z_]\w{1,120})')
mention=re.compile(r'(?<!\w)([a-zA-Z_]\w{1,120})[ \t]*\(')
identifier=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*')
@functools.lru_cache(250000)
def pieces(w):return frozenset(words(w))
def scan(b):
 txt=b.decode('utf8',errors='replace')
 D={w for w in decl.findall(txt) if pieces(w)}
 calls={w for w in mention.findall(decl.sub('',txt)) if pieces(w)}
 tf=Counter(w.lower() for w in identifier.findall(txt) if 3<=len(w)<=80)
 return D,calls,tf
cache={}
def archive(A,r):
 t={};size=0
 with tarfile.open(A/(r['iid']+'.tgz'),'r:gz') as z:
  for obj in z:
   prefix,_,path=obj.name.partition('/');assert prefix.endswith('-'+r['commit']) and not path.startswith('/') and '..' not in path.split('/')
   if not obj.isfile() or not eligible(path) or obj.size>3000000:continue
   size+=obj.size;assert size<=180000000
   b=z.extractfile(obj).read();h=hashlib.sha256(b).digest()
   if h not in cache:cache[h]=scan(b)
   t[path]=cache[h]
 return t
def select(t,O,P,events,q):
 Q=words(q);raw={w.lower() for w in identifier.findall(q) if 3<=len(w)<=80};n=len(events);df=Counter(k for j,w,b in events for k in w)
 mass=[sum(math.log((n+1)/(df[k]+.5)) for k in sorted(w&Q)) for j,w,b in events]
 old=set(O);visited=set().union(*(b for _,_,b in events));R={p:j for j,p in enumerate(P)}
 poolset=set(t)-old-visited;assert poolset
 defs=defaultdict(set);occ=Counter();N=len(t)
 tokens=Counter(w for d,c,tf in t.values() for w in raw&tf.keys());idf={w:math.log((N+1)/(k+.5)) for w,k in tokens.items()}
 length={p:max(1,sum(u[2].values())) for p,u in t.items()};avg=sum(length.values())/N
 bm={}
 for p,(d,c,tf) in t.items():
  occ.update(d)
  if p not in poolset:continue
  for w in d:defs[w].add(p)
  k=1.2*(.25+.75*length[p]/avg)
  bm[p]=sum(idf[w]*tf[w]*2.2/(tf[w]+k) for w in sorted(raw&tf.keys()))
 order=sorted(poolset,key=lambda p:(-bm[p],R.get(p,99999),p));rankorder=sorted(order,key=lambda p:R.get(p,99999));weights={s:math.log((N+1)/(occ[s]+.5)) for s in defs}
 v={key:Counter() for key in ('query','H5','drop_call','drop_bridge','any_bridge','H6','single','all_edges','any_pair')}
 index=defaultdict(set)
 for s,paths in defs.items():
  for w in pieces(s):index[w].add(s)
  if pieces(s)&Q:
   for p in paths:v['query'][p]=max(v['query'][p],weights[s])
 good=defaultdict(lambda:defaultdict(dict));allw=defaultdict(lambda:defaultdict(dict))
 for event,(j,title,files) in enumerate(events):
  residue=title-Q;bridge=set().union(*(index[w] for w in residue))
  if mass[event]>0:
   for s in bridge:
    for p in defs[s]:v['drop_call'][p]=max(v['drop_call'][p],mass[event]*weights[s])
  for src in sorted(files&t.keys()):
   for s in t[src][1]&defs.keys():
    for p in defs[s]:
     wt=weights[s];amount=mass[event]*wt
     if s in bridge:
      v['any_bridge'][p]=max(v['any_bridge'][p],wt)
      if amount>0:v['H5'][p]=max(v['H5'][p],amount)
     allw[p][src][event]=max(allw[p][src].get(event,0.),wt)
     if amount<=0:continue
     v['drop_bridge'][p]=max(v['drop_bridge'][p],amount)
     good[p][src][event]=max(good[p][src].get(event,0.),amount)
 def diverse(witness):
  return len(witness)>=2 and len(set().union(*(set(e) for e in witness.values())))>=2
 def total(witness):return sum(max(witness[k].values()) for k in sorted(witness))
 for p,U in good.items():
  v['single'][p]=total(U)
  if diverse(U):v['H6'][p]=v['single'][p]
  v['all_edges'][p]=sum(U[k][j] for k in sorted(U) for j in sorted(U[k]))
 for p,U in allw.items():
  if diverse(U):v['any_pair'][p]=total(U)
 def arm(m,d,a,k):
  n=int(bool(v[m]));choice={name:sorted(order,key=lambda p:-v[key][p])[:n] for name,key in [('full',m),('minus',d),('alt',a),('unconditioned',k),('query','query')]}
  choice['bm25']=order[:n];choice['rank']=rankorder[:n]
  return dict(n=n,arms=choice,supported=sorted(v[m]))
 return dict(pool=sorted(poolset),npy=N,H5=arm('H5','drop_call','drop_bridge','any_bridge'),H6=arm('H6','single','all_edges','any_pair'))
def run(R,A,G,P,cores,idx):
 frozen();meta=A/'cases.jl';cases=load(meta);ranks=load(R/'pool.jl');extra=load(R/'imports.jl')
 assert len(cases)==263 and cases.keys()==load(R/'cross.jl').keys()
 origin={(repo,sha):G/name for repo,roots,name in batches(meta) for sha in roots}
 output=Path(f'stage-{idx}.jl');done=load(output) if output.exists() else {}
 for k,i in enumerate(sorted(cases)):
  if k%cores!=idx or i in done:continue
  if len(cache)>6000:cache.clear()
  row={j:cases[i][j] for j in ('iid','repo','commit','snapshot_id')};root=row['commit'];d=origin[row['repo'],root]
  assert not ranks[i]['skip']
  earlier,cu=history(d,root,i.rsplit('-',1)[1]);merges,cm=integration(d,root,i.rsplit('-',1)[1])
  events=sorted(earlier+[(j,w,b) for j,w,b,*_ in merges]);assert len({e[0] for e in events})==len(events)
  packet=json.load(gzip.open(P/(i+'.json.gz')));assert packet['snapshot_id']==row['snapshot_id'] and packet['iid']==i
  q=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue']
  idxfiles=archive(A,row);r=ranks[i]['files'];O=r[:10]+extra[i]['extra']
  y=dict(iid=i,events=len(events),**select(idxfiles,O,r,events,q))
  with output.open('a') as fp:fp.write(json.dumps(y,sort_keys=True,separators=(',',':'))+'\n')
  print(k,y['H5']['n'],y['H6']['n'],flush=True)
def seal(R):
 frozen();meta=load(R/'pool.jl');extra=load(R/'imports.jl');data={}
 for f in sorted(Path('.').glob('stage-*.jl')):
  for x in map(json.loads,f.read_text().splitlines()):
   i=x['iid'];assert i not in data;data[i]=x
 assert data.keys()==load(R/'cross.jl').keys() and len(data)==263
 report=dict(events=sum(v['events'] for v in data.values()),files=sum(v['npy'] for v in data.values()),pool=sum(len(v['pool']) for v in data.values()),n=263)
 assert report['events']==3823+5686
 for m in ('H5','H6'):
  diff=Counter();act=0
  for i,t in data.items():
   o=meta[i]['files'][:10]+extra[i]['extra'];u=t[m];n=u['n'];p=set(t['pool']);assert not p&set(o) and n==int(bool(u['supported']))
   assert all(len(x)==n and set(x)<=p for x in u['arms'].values())
   if n:assert u['arms']['full'][0] in u['supported']
   act+=n
   if u['arms']['full']!=u['arms']['minus']:diff[meta[i]['split']]+=1
  report[m]=dict(active=act,different=sum(diff.values()),partitions=dict(diff),informative=act>=8 and sum(diff.values())>=4 and len(diff)==2)
 b=''.join(json.dumps(data[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(data)).encode()
 report['digest']=sha(b);Path('decisions.jl').write_bytes(b);Path('sealed.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(report)
if __name__=='__main__':
 if sys.argv[1]=='run':run(*map(Path,sys.argv[2:6]),*map(int,sys.argv[6:]))
 else:seal(Path(sys.argv[2]))
