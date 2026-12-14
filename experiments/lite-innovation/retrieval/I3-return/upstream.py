"""I3 same-slot proposals. No answers, no network, no target code imports."""
from indexer import *
from flow import evidence
def freeze():
 for ln in Path('lock.sha256').read_text().splitlines():
  h,p=ln.split();assert sha(Path(p).read_bytes())==h,p
def keyhash(k):return sha(json.dumps(k,separators=(',',':')).encode())
def run_case(pkt,A,row,rank,meter,q):
 B,by,protected,ref,avail=history(pkt);L=pkt['library'];keys=list(map(tuple,pkt['bound']))
 assert all(len(by[tuple(L[j]['key'])])==1 for j in avail)
 j=max(avail,key=lambda j:(len(L[j]['source_lines']),L[j]['tokens'],j),default=None)
 old=L[j] if j is not None else None
 if old:
  k0=tuple(old['key']);pos=int(old['id'][1:])-1
  assert keys[pos]==k0 and j not in ref and k0 not in protected and meter(old['text'])==old['tokens']
  donor=dict(slot=j,bound_slot=pos,key=k0,id=old['id'],tokens=old['tokens'],lines=len(old['source_lines']),text_digest=sha(old['text'].encode()))
 else:donor=None
 D,stats=source(A,row)
 bm=lexical(D,q);order=sorted(D.keys()-B,key=lambda k:(-bm[k],k))
 fr={p:t for t,p in enumerate(rank)};ranks=sorted(order,key=lambda k:fr.get(k[0],100000))
 marks,degrees=evidence(D,order,B)
 supporting=sorted((k for k in order if k in marks),key=lambda k:-marks[k])
 co=sorted((k for k in order if degrees.get(k,0)>=2),key=lambda k:-degrees[k])
 anycall=sorted((k for k in order if k in degrees),key=lambda k:-degrees[k])
 # Global opportunity inventory sealed before any score. Line budget is only necessary, not sufficient.
 universe=bytearray()
 for k in order:
  universe.extend(bytes.fromhex(keyhash(k)[:32]))
  universe.append(int(bool(donor and len(D[k][2])<=donor['lines']))+2*min(2,degrees.get(k,0)))
 f=Path('inventory');f.mkdir(exist_ok=True);(f/(row['iid']+'.bin')).write_bytes(universe)
 @functools.lru_cache(None)
 def feasible(k):
  if old is None:return None
  u=D[k]
  if len(u[2])>len(old['source_lines']):return None
  c=render(D,k,old['id']);c['tokens']=meter(c['text'])
  if c['tokens']>old['tokens']:return None
  assert k not in B and k in D and 0<len(c['source_lines'])<=8
  # Materialize exactly one ID-preserving ledger replacement. Options and old plans are untouched.
  newkeys=keys[:pos]+[k]+keys[pos+1:];newlib=L[:j]+[c]+L[j+1:]
  assert newlib[j]['id']==old['id'] and tuple(newlib[j]['key'])==newkeys[pos]
  assert len(newkeys)==len(B)==len(set(newkeys)) and len(newlib)==len(L)
  assert all(newlib[v] is L[v] for v in ref)
  c['span']=[u[0],u[8]];c['text_digest']=sha(c.pop('text').encode());return c
 def choose(seq):
  return next((z for k in seq if (z:=feasible(k)) is not None),None)
 def experiment(s,minus,**controls):
  seq=dict(full=s,minus=minus,bm25=order,rank=ranks,**controls)
  fitting=[k for k in s if feasible(k) is not None]
  v={arm:choose(candidates) if fitting else None for arm,candidates in seq.items()}
  assert all(bool(w)==bool(fitting) for w in v.values())
  return dict(raw=sorted(map(keyhash,s)),fit=sorted(map(keyhash,fitting)),arms=v)
 return dict(donor=donor,donors=len(avail),bound=len(B),cards=len(L),stats=stats,outside=len(order),anycall=len(anycall),co=len(co),inventory=sha(universe),I3=experiment(supporting,co,anycall=anycall))
def run(R,A,P,T,cores,idx):
 from tokenizers import Tokenizer
 freeze();assert sha(T.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
 lib=Tokenizer.from_file(str(T));meter=lambda text:len(lib.encode(text,add_special_tokens=False).ids)
 M=load(A/'cases.jl');L=load(R/'pool.jl')
 assert len(M)==263 and M.keys()==load(R/'cross.jl').keys()
 target=Path(f'stage-{idx}.jl');done=load(target) if target.exists() else {}
 for t,i in enumerate(sorted(M)):
  if t%cores!=idx or i in done:continue
  row={k:M[i][k] for k in ('iid','repo','commit','snapshot_id')};rank=L[i]['files']
  pkt=json.load(gzip.open(P/(i+'.json.gz')));assert pkt['snapshot_id']==row['snapshot_id'] and pkt['iid']==i and not L[i]['skip']
  q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue']
  y=dict(iid=i,snapshot_id=row['snapshot_id'],**run_case(pkt,A,row,rank,meter,q))
  with target.open('a') as f:f.write(json.dumps(y,separators=(',',':'),sort_keys=True)+'\n')
  print(t,y['stats']['functions'],len(y['I3']['raw']),len(y['I3']['fit']),flush=True)
def seal(R):
 freeze();X={};L=load(R/'pool.jl')
 for p in sorted(Path('.').glob('stage-*.jl')):
  for r in map(json.loads,p.open()):
   i=r['iid'];assert i not in X;X[i]=r
 assert len(X)==263 and X.keys()==load(R/'cross.jl').keys()
 out=dict(n=263)
 for c in ('stats',):
  out[c]={k:sum(x[c][k] for x in X.values()) for k in next(iter(X.values()))[c]}
 for c in ('bound','cards','donors','outside','co','anycall'):
  out[c]=sum(x[c] for x in X.values())
 out['with_donor']=sum(x['donor'] is not None for x in X.values())
 for i,r in X.items():assert sha((Path('inventory')/(i+'.bin')).read_bytes())==r['inventory']
 assert out['bound']==126574 and out['with_donor']==245 and out['outside']==2610233 and out['stats']['functions']==2729437
 for m in ('I3',):
  act=Counter();diff=Counter();count=Counter()
  for i,r in X.items():
   s=L[i]['split'];d=r['donor'];v=r[m];U=v['arms']
   assert set(v['fit'])<=set(v['raw'])
   count.update(dict(raw=len(v['raw']),raw_cases=int(bool(v['raw'])),fit=len(v['fit']),fit_cases=int(bool(v['fit']))))
   if not v['fit']:assert not any(U.values());continue
   act[s]+=1;assert keyhash(U['full']['key']) in v['fit']
   for k,c in U.items():
    assert c['id']==d['id'] and c['tokens']<=d['tokens'] and len(c['source_lines'])<=d['lines']
    assert c['ranges']==[[c['span'][0],min(c['span'][0]+7,c['span'][1])]]
   if U['full']['key']!=U['minus']['key']:diff[s]+=1
  out[m]=dict(**count,different=sum(diff.values()),partitions=dict(diff),active=dict(act),informative=sum(act.values())>=8 and sum(diff.values())>=4 and len(diff)==2)
 b=''.join(json.dumps(X[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(X)).encode()
 out['digest']=sha(b);Path('decisions.jl').write_bytes(b);Path('sealed.json').write_text(json.dumps(out,sort_keys=True,indent=2)+'\n');print(out)
if __name__=='__main__':
 if sys.argv[1]=='run':run(*map(Path,sys.argv[2:6]),*map(int,sys.argv[6:]))
 else:seal(Path(sys.argv[2]))
