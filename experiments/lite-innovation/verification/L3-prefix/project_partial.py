"""L3: trusted parse geometry + local, three-valued snippets. No code execution."""
import sys,io,ast,tokenize,json,gzip,re
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from project import load,source,scan,verify,parse,sha,line,gid,func,P194,P200,P213,P214,PIN,BLOBS
VIEW=['bound','whole','positive','doc','negative','dual']
def vi(n):
 assert n>=0
 b=bytearray()
 while n>127:b.append(128+(n&127));n>>=7
 return bytes(b)+bytes([n])
def endpoints(s):
 try:return {t.end[0] for t in tokenize.generate_tokens(io.StringIO(s).readline) if t.type==tokenize.NEWLINE}
 except (tokenize.TokenError,IndentationError,SyntaxError):return set()
def displayed(c):
 return {int(m[1]):m[2] for l in c['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',l))}
def encode(c,d,lines,stops):
 # Producer only supplies binding, boundaries and exact-layout flag. No fact query or truth here.
 rows=sorted(set(c['source_lines']));q=c['key'][1].replace('.<locals>.','.')
 z=d.get(q,())
 if len(z)!=1:z=[node for node in z if rows and node.lineno<=rows[0]<=rows[-1]<=node.end_lineno]
 if len(z)!=1:return b'X'
 x=z[0];a,b=x.lineno,x.end_lineno;known=displayed(c)
 bound=vi(a)+vi(b-a)
 if not rows or rows!=sorted(known) or a!=rows[0] or rows[-1]>b or rows[-1]-a>64:return b'B'+bound
 if any(known.get(j,'')!=lines[j-1] for j in range(a,rows[-1]+1)):return b'B'+bound
 mask=sum(1<<(j-a) for j in range(a,rows[-1]+1) if j in stops)
 return b'P'+bound+vi(mask)
def decode(buf):
 if len(buf)==1:return buf,None,None,None
 j=1
 def get():
  nonlocal j
  a=0;k=1
  while True:
   b=buf[j];j+=1;a+=(b%128)*k
   if b<128:return a
   k*=128
 lo=get();hi=lo+get();mask=get() if buf[0:1]==b'P' else None
 assert j==len(buf)
 return buf[0:1],lo,hi,mask
def prefix(c,lo,seq,mask):
 # Only real Python logical boundaries. The dummy pass is outside the accepted prefix.
 for n in range(len(seq),0,-1):
  if not mask&(1<<(n-1)):continue
  block='\n'.join(seq[:n])+'\n';wrap=block.startswith((' ','\t'));lead='if 1:\n' if wrap else ''
  suffix=['']
  if block.rstrip().endswith(':'):
   last=seq[n-1];suffix.append(last[:len(last)-len(last.lstrip())]+'    pass\n')
  for extra in suffix:
   try:
    tree=ast.parse(lead+block+extra);body=tree.body[0].body if wrap else tree.body
    if len(body)!=1 or not isinstance(body[0],func):continue
    node=ast.increment_lineno(body[0],lo-1-int(wrap))
    if node.lineno!=lo:continue
    k=c['key'][1].replace('.<locals>.','.')
    attrs=scan({k:[node]},c)
    if attrs[0] is None:continue
    return n,attrs,bool(extra and len(node.body)==1 and isinstance(node.body[0],ast.Pass))
   except (SyntaxError,ValueError,RecursionError,IndexError,AttributeError):pass
 return 0,None,False
def partial(c,queries,buf):
 ty,lo,hi,mask=decode(buf)
 if ty==b'?':return [[-1]*len(VIEW) for _ in queries]
 if ty==b'X':return [[0]*len(VIEW) for _ in queries]
 assert ty in (b'B',b'P')
 rows=set(c['source_lines']);name=c['key'][1];out=[]
 n=0;attrs=None;head=whole=opaque=bare=False
 if mask is not None:
  known=displayed(c);seq=[known.get(j,'') for j in range(lo,max(rows)+1)]
  n,attrs,head=prefix(c,lo,seq,mask);tail='\n'.join(seq[n:]).lstrip()
  # A non-f triple beginning a statement with no subsequent closer in the visible suffix.
  whole=n==len(seq);bare=not ('"' in tail or "'" in tail)
  for quote in (chr(34)*3,chr(39)*3):
   for mark in ('','r','R','u','U'):
    intro=mark+quote
    if tail.startswith(intro) and quote not in tail[len(intro):]:opaque=True
 for f in queries:
  k,v=f[:2]
  if k=='frame':z=int(lo<=f[2]<=hi)
  elif k=='symbol' and lo in rows and (name==v or name.endswith('.'+v)):z=1
  else:z=-1
  local=int(bool(attrs and verify(attrs,f)))
  full=local if whole else z
  p=1 if local else full
  doc=local if opaque and head else p
  final=local if opaque or (bare and k in ('literal','diagnostic','message')) else p
  if z>=0:final=p=doc=full=z
  no_partial=final if final==0 or full>=0 or opaque else -1
  out.append([z,full,p,doc,no_partial,final])
 return out
def run(runs,down,docs,pool,l1,out):
 src=load(down/'cases.jl',('repo','commit','snapshot_id'));spl=load(pool,('split','skip'),src)
 dig={}
 for p in sorted(docs.glob('doc-*.jl')):dig.update(load(p,('sha256',),src))
 assert len(src)==263 and src.keys()==dig.keys()==spl.keys()
 for path,h in BLOBS.items():assert gid(runs/path)==h
 ix=load(runs/P200,('extra',),src);audit=load(runs/P214,('facts',),src);adm=load(runs/P213,('reference','with_evidence'),src)
 rawl=l1.read_bytes();assert sha(rawl)=='c5fddcfa7d8718fe4a73b1ac35fe878a74f452e86fc242af0f41b0c29b3aa812'
 refs={x['id']:x for x in map(json.loads,rawl.splitlines())}
 rows=[];witness=[];stats=Counter()
 for no,i in enumerate(sorted(src)):
  if no%40==0:print('task',no,flush=True)
  r=src[i];assert not spl[i]['skip'] and re.fullmatch('[a-zA-Z0-9_.-]+',i)
  blob=(runs/P194/(i+'.json.gz')).read_bytes();z=json.loads(gzip.decompress(blob)); assert z['snapshot_id']==r['snapshot_id'] and z['iid']==i
  lib=z['library']+ix[i]['extra'];facts=audit[i]['facts']
  paths={lib[int(j)]['key'][0] for j in facts}
  lengths,sources=source(down/(i+'.tgz'),r['commit'],dig[i]['sha256'],paths)
  ds={k:parse(v) for k,v in sources.items()};stops={k:endpoints(v) for k,v in sources.items()};lns={k:v.splitlines() for k,v in sources.items()}
  key=sha(i.encode())[:16];ref=refs[key];bits=[];meta=[];results=[]
  assert ref['bytes']==[lengths[p] for p in sorted(paths)] and ref['split']==spl[i]['split']
  for a in ('reference','with_evidence'):
   for j in adm[i][a]:
    if str(j) not in facts:continue
    fs=facts[str(j)];c=lib[j];p=c['key'][0]
    buf=encode(c,ds[p],lns[p],stops[p]) if p in ds else b'?'
    pred=partial(c,[tuple(f['fact']) for f in fs],buf)
    if p in ds:
     attrs=scan(ds[p],c)
     for f in fs:assert verify(attrs,tuple(f['fact']))==f['lines']
     stats['source_atoms']+=len(fs)
    else:stats['metadata_atoms']+=len(fs)
    meta.append(buf.hex());stats[buf[:1].decode()]+=1
    results.extend(pred);bits.extend(int(bool(f['lines'])) for f in fs)
  assert bits==ref['bits'] and len(results)==len(bits)
  for idx,(bit,pred) in enumerate(zip(bits,results)):
   assert all(x in (-1,bit) for x in pred),(no,idx,pred,bit)
  witness.append([key,sha(blob),dig[i]['sha256']])
  rows.append(dict(id=key,meta=meta,pre=results))
 out.mkdir(parents=True,exist_ok=True)
 raw=''.join(map(line,rows)).encode()
 record=dict(commit=PIN,stats=dict(stats),views=VIEW,packets_sha256=sha(line(witness).encode()),atoms_sha256=sha(rawl),partial_sha256=sha(raw))
 (out/'partial.jsonl').write_bytes(raw);(out/'projection.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
 print(record)
if __name__=='__main__':run(*map(Path,sys.argv[1:]))
