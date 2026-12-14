"""Discovery-only paired-word hypotheses. Never opens the gold file."""
from link import *
def frozen():
 for l in Path('lock.sha256').read_text().splitlines():
  h,p=l.split();assert sha(Path(p).read_bytes())==h
def selected(R):
 allowed={x['iid'] for x in map(json.loads,(R/'cross.jl').open())}
 ids={x['iid'] for x in map(json.loads,(R/'pool.jl').open()) if x['iid'] in allowed and x['split']=='discovery' and not x['skip']}
 assert len(ids)==177
 return ids
def chosen_lines(p,ids):
 for b in p.open('rb'):
  m=re.search(br'"iid"\s*:\s*"([^"]+)"',b);assert m
  if m.group(1).decode() in ids:yield json.loads(b)
def hashkey(k):return sha(json.dumps(k,separators=(',',':')).encode())[:32]
def hashes(R,D,ids):
 src={x['iid']:x['sha256'] for p in D.glob('doc-*.jl') for x in chosen_lines(p,ids)}
 J=json.load((R/'lineage.json').open());assert J['commit']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
 pkt={Path(p).name:v for p,v in J['inputs'].items() if '194-s3-behavior-evidence-planning/' in p and '/packets/' in p}
 return src,pkt
def plan(pkt,D,query,meter):
 B,by,protected,ref,avail=history(pkt);L=pkt['library'];assert all(len(by[tuple(L[j]['key'])])==1 for j in avail)
 j=max(avail,key=lambda j:(len(L[j]['source_lines']),L[j]['tokens'],j),default=None);old=L[j] if j is not None else None
 if old:
  pos=int(old['id'][1:])-1
  assert pkt['bound'][pos]==old['key'] and meter(old['text'])==old['tokens'] and j not in ref
  donor=dict(id=old['id'],slot=j,bound_slot=pos,key=old['key'],tokens=old['tokens'],lines=len(old['source_lines']),text_digest=sha(old['text'].encode()))
 else:donor=None
 ws=list(dict.fromkeys(words(query)));Q=set(ws[:48]);allw=set(ws);lex,rare,impl=scores(D,allw)
 score,stats=learn(D,Q,allw);order=sorted(D.keys()-B,key=lambda k:(-lex[k],k));v={k:score(k) for k in order}
 keep=[k for k in order if v[k][0]>0];visible=[k for k in keep if donor and len(D[k][2])<=donor['lines']]
 @functools.lru_cache(None)
 def materialize(k):
  if not old:return None
  (lo,hi,ns,txt)=D[k][:4]
  if len(ns)>donor['lines']:return None
  body=f"{old['id']} {k[0]}::{k[1]}\n{txt}\n\n";n=meter(body)
  if n>donor['tokens']:return None
  c=dict(key=k,id=old['id'],span=[lo,hi],source_lines=list(ns),ranges=[[lo,min(lo+7,hi)]],text_digest=sha(body.encode()),tokens=n)
  assert k not in B and j not in ref and tuple(old['key']) not in protected
  keys=list(map(tuple,pkt['bound']));keys[pos]=k;cards=L[:j]+[c]+L[j+1:]
  assert len(set(keys))==len(B) and len(cards)==len(L) and cards[j]['id']==old['id'] and all(cards[z] is L[z] for z in ref)
  return c
 def choose(seq):
  return next((c for k in seq if (c:=materialize(k)) is not None),None)
 arms=dict(full=choose(sorted(visible,key=lambda k:-v[k][0])))
 for z,name in enumerate(('minus','rotation','raw_pair'),1):
  arms[name]=choose(sorted(order,key=lambda k:-v[k][z])) if arms['full'] else None
 for name,vals in (('rare',rare),('code_bm25',impl),('bm25',lex)):
  arms[name]=choose(sorted(order,key=lambda k:-vals[k])) if arms['full'] else None
 assert all(bool(c)==bool(arms['full']) for c in arms.values())
 return dict(bound=len(B),donor=donor,stats=stats,n=len(order),I5=dict(raw=sorted(map(hashkey,keep)),line=sorted(map(hashkey,visible)),arms=arms))
def run(R,D,A,P,T,n,j):
 from tokenizers import Tokenizer
 frozen();assert sha(T.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
 meter=Tokenizer.from_file(str(T))
 ids=selected(R);M={z['iid']:z['commit'] for z in chosen_lines(A/'cases.jl',ids)};assert M.keys()==ids
 src,packet=hashes(R,D,ids);target=Path(f'stage-{j}.jl');done=load(target) if target.exists() else {}
 for a,i in enumerate(sorted(ids)):
  if a%n!=j or i in done:continue
  path=i+'.json.gz';b=(P/path).read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==packet[path]
  assert sha((A/(i+'.tgz')).read_bytes())==src[i]
  pkt=json.loads(gzip.decompress(b));assert pkt['iid']==i
  q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue']
  x=dict(iid=i,snapshot_id=pkt['snapshot_id'],source=src[i],packet=packet[path],**plan(pkt,source(A,dict(iid=i,commit=M[i])),q,lambda text:len(meter.encode(text,add_special_tokens=False).ids)))
  with target.open('a') as f:f.write(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n')
  print(a,x['n'],len(x['I5']['raw']),int(bool(x['I5']['arms']['full'])),flush=True)
def seal(R):
 frozen();X={}
 for f in sorted(Path('.').glob('stage-*.jl')):
  for x in map(json.loads,f.open()):
   assert x['iid'] not in X;X[x['iid']]=x
 assert X.keys()==selected(R)
 n=Counter();different=Counter();metadata=[]
 for i,x in sorted(X.items()):
  v=x['I5'];s=x['donor'];a=v['arms'];assert set(v['line'])<=set(v['raw'])
  n.update(dict(cases=1,donors=int(bool(s)),bound=x['bound'],unseen=x['n'],supported=len(v['raw']),line=len(v['line']),active=int(bool(a['full']))));n.update(x['stats']);metadata.append([i,x['source'],x['packet']])
  if not a['full']:assert not any(a.values());continue
  assert hashkey(a['full']['key']) in v['line']
  for k,c in a.items():
   assert c['id']==s['id'] and len(c['source_lines'])<=s['lines'] and c['tokens']<=s['tokens']
   different[k]+=c['key']!=a['full']['key']
 b=''.join(json.dumps(X[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(X)).encode()
 S=dict(digest=sha(b),input_digest=sha(json.dumps(metadata,separators=(',',':')).encode()),totals=dict(n),different=dict(different),informative=n['active']>=8 and different['minus']>=4)
 Path('decisions.jl').write_bytes(b);Path('sealed.json').write_text(json.dumps(S,indent=2,sort_keys=True)+'\n');print(S)
if __name__=='__main__':
 if sys.argv[1]=='run':run(*map(Path,sys.argv[2:7]),*map(int,sys.argv[7:]))
 else:seal(Path(sys.argv[2]))
