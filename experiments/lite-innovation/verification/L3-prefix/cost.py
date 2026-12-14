"""On-demand production-side ledger, Python 3.12 only. Does not output any source-bearing records."""
import os,sys,io,collections,ast,struct,hashlib,tokenize,zlib,platform,time,json,gzip
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
from project_partial import *
def binary(a,c):
 fn,names,strings=a
 if fn is None:return b'X'
 obj=[fn.lineno,fn.end_lineno,{k:sorted(x) for k,x in names.items()},[(s,sorted(r)) for s,r in strings]]
 return b'A'+line(obj).encode()
def restore(raw):
 if raw[:1]==b'X':return None,{},[]
 a,b,n,s=json.loads(raw[1:]);z=ast.FunctionDef(name='_',args=None,body=[],decorator_list=[],lineno=a,end_lineno=b)
 return z,n,s
def packing(vec):
 payload=b''.join(vec);offsets=[];off=0
 for t in vec:
  offsets.append(off);off+=len(t)
 offsets.append(off);h=struct.pack('<'+'I'*len(offsets),*offsets)
 packed=h+payload
 for k,s in enumerate(vec):assert payload[offsets[k]:offsets[k+1]]==s
 return dict(payload=len(payload),offset4=len(packed),fixed=len(vec)*max(map(len,vec),default=0),
  maximum=max(map(len,vec),default=0),zlib_offset4=len(zlib.compress(packed,9)))
def measure(runs,down,docs,projection,out):
 src=load(down/'cases.jl',('repo','commit','snapshot_id'));dig={}
 for p in sorted(docs.glob('doc-*.jl')):dig.update(load(p,('sha256',),src))
 assert len(src)==263 and src.keys()==dig.keys()
 for k,h in BLOBS.items():assert gid(runs/k)==h
 ix=load(runs/P200,('extra',),src);audit=load(runs/P214,('facts',),src);adm=load(runs/P213,('reference','with_evidence'),src)
 mm=projection.read_bytes();assert sha(mm)=='f7f52e230dbc26948a01594c7092066a2d8bd36bd563df553ff592b36137dca4'
 frozen={r['id']:r['meta'] for r in map(json.loads,mm.splitlines())}
 timebook=Counter();issuer=[];t0=None
 def tic():
  nonlocal t0
  t0=time.process_time_ns()
 def toc(k):
  timebook[k]+=time.process_time_ns()-t0
 total=Counter();mt=[];maps=[];rows=[]
 for no,i in enumerate(sorted(src)):
  if no%40==0:print(no,flush=True)
  r=src[i];assert re.fullmatch('[a-zA-Z0-9_.-]+',i)
  blob=(runs/P194/(i+'.json.gz')).read_bytes();z=json.loads(gzip.decompress(blob)); assert z['snapshot_id']==r['snapshot_id'] and z['iid']==i
  lib=z['library']+ix[i]['extra'];facts=audit[i]['facts']
  paths={lib[int(j)]['key'][0] for j in facts}
  held={a[0] for a in z['bound']};wanted=[j for a in ('reference','with_evidence') for j in adm[i][a] if str(j) in facts]
  lengths,sources=source(down/(i+'.tgz'),r['commit'],dig[i]['sha256'],paths)
  tic();ds={k:parse(v) for k,v in sources.items()};toc('declarations_ns')
  tic();stops={k:endpoints(v) for k,v in sources.items()};lns={k:v.splitlines() for k,v in sources.items()};toc('boundaries_ns')
  k=sha(i.encode())[:16];meta=[];pro=[];verified=0
  for j in wanted:
   c=lib[j];p=c['key'][0]
   if p not in ds:
    meta.append(b'?');continue
   tic();meta.append(encode(c,ds[p],lns[p],stops[p]));toc('encode_ns')
   tic();m=binary(scan(ds[p],c),c);toc('encoded_full_syntax_ns')
   pro.append(m);covered=restore(m)
   for f in facts[str(j)]:
    assert verify(covered,tuple(f['fact']))==f['lines']
    verified+=1
  assert [m.hex() for m in meta]==frozen[k]
  tic();rr=[decode(m) for m in meta];toc('decode_only_ns')
  n=Counter(all_paths=len(paths),warm_194=len(paths&held),materialized=len(sources),historical_only=len(paths-set(sources)),
   logical_bytes=sum(lengths.values()),materialized_bytes=sum(lengths[p] for p in sources),
   historical_only_bytes=sum(lengths[p] for p in paths-set(sources)),metadata=sum(map(len,meta)),records=len(meta),
   verified_atoms=verified,projection_plain=sum(map(len,pro)),projection_zlib=sum(len(zlib.compress(b,9)) for b in pro))
  mt.extend(meta);maps.extend(pro);total.update(n);rows.append(dict(id=k,**n))
 out.mkdir(exist_ok=True,parents=True)
 packed=packing(mt);alternate=packing(maps)
 raw=''.join(map(line,rows)).encode();(out/'cost_rows.jsonl').write_bytes(raw)
 costs=dict(totals=dict(total),boundary=packed,syntax=alternate,sha=sha(raw))
 (out/'cost.json').write_text(json.dumps(costs,indent=2,sort_keys=True)+'\n')
 (out/'time.json').write_text(json.dumps(dict(python=platform.python_version(),cpu_ns=dict(timebook),scope='one CPU replay; source already decoded; excludes archive, verification, serialization container, I/O; not wall time'),sort_keys=True,indent=2)+'\n')
 print(dict(timebook));print(costs)
if __name__=='__main__':measure(*map(Path,sys.argv[1:]))
