"""I1/I2 same-slot proposals. No answers, no network, no target code imports."""
from indexer import *
from global_rank import pins,read_intake
def freeze():
 for ln in Path('lock.sha256').read_text().splitlines():
  h,p=ln.split();assert sha(Path(p).read_bytes())==h,p
def keyhash(k):return sha(json.dumps(k,separators=(',',':')).encode())
def run_case(pkt,A,row,F,W,rank,meter,q):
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
 caller=calls(q);agree=Counter();names=Counter()
 for k in order:
  u=D[k];shapes=caller.get(u[4])
  if shapes:
   names[k]=len(shapes);v=sum(compatible(u[5],s) for s in shapes)
   if v:agree[k]=v
 fg=[k for k in F if k not in B and k in D]
 i2=[k for k in fg if k[0] in W]
 i1=sorted((k for k in order if k in agree),key=lambda k:-agree[k])
 no=sorted((k for k in order if k in names),key=lambda k:-names[k])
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
 return dict(donor=donor,donors=len(avail),bound=len(B),cards=len(L),stats=stats,outside=len(order),distinct_calls=sum(map(len,caller.values())),global_bindable=len(fg),named=len(no),
 I1=experiment(i1,no),I2=experiment(i2,fg,local=[k for k in order if k[0] in W]))
def run(R,A,P,C,G,T,cores,idx):
 from tokenizers import Tokenizer
 freeze();assert sha(T.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
 lib=Tokenizer.from_file(str(T));meter=lambda text:len(lib.encode(text,add_special_tokens=False).ids)
 M=load(A/'cases.jl');L=load(R/'pool.jl');E=load(R/'imports.jl');H=pins(G)
 assert len(M)==263 and M.keys()==load(R/'cross.jl').keys()
 target=Path(f'stage-{idx}.jl');done=load(target) if target.exists() else {}
 for t,i in enumerate(sorted(M)):
  if t%cores!=idx or i in done:continue
  row={k:M[i][k] for k in ('iid','repo','commit','snapshot_id')};rank=L[i]['files']
  pkt=json.load(gzip.open(P/(i+'.json.gz')));assert pkt['snapshot_id']==row['snapshot_id'] and pkt['iid']==i and not L[i]['skip']
  q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue']
  W,F,src=read_intake(C,i,H[i],q,rank,E[i]['extra'],set(map(tuple,pkt['bound'])))
  y=dict(iid=i,snapshot_id=row['snapshot_id'],intake=src,**run_case(pkt,A,row,F,W,rank,meter,q))
  with target.open('a') as f:f.write(json.dumps(y,separators=(',',':'),sort_keys=True)+'\n')
  print(t,y['stats']['functions'],len(y['I1']['fit']),len(y['I2']['fit']),flush=True)
def seal(R):
 freeze();X={};L=load(R/'pool.jl')
 for p in sorted(Path('.').glob('stage-*.jl')):
  for r in map(json.loads,p.open()):
   i=r['iid'];assert i not in X;X[i]=r
 assert len(X)==263 and X.keys()==load(R/'cross.jl').keys()
 out=dict(n=263)
 for c in ('intake','stats'):
  out[c]={k:sum(x[c][k] for x in X.values()) for k in next(iter(X.values()))[c]}
 for c in ('bound','cards','donors','outside','distinct_calls','global_bindable','named'):
  out[c]=sum(x[c] for x in X.values())
 out['with_donor']=sum(x['donor'] is not None for x in X.values())
 out['inside_gap_cases']=sum(x['intake']['missing_inside']>0 for x in X.values())
 assert out['bound']==126574 and out['with_donor']==245 and out['intake']['untraced_outside']==0
 for m in ('I1','I2'):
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
 if sys.argv[1]=='run':run(*map(Path,sys.argv[2:8]),*map(int,sys.argv[8:]))
 else:seal(Path(sys.argv[2]))
