"""Local, static reader for E1. No repository code is imported or run."""
import ast,collections,gzip,hashlib,io,json,re,tarfile,tokenize,warnings
from pathlib import Path as P
warnings.filterwarnings('ignore',category=SyntaxWarning)
PIN='e136f62d289b4b92af3a233667f77d8f6e83e987'
P194='194-s3-behavior-evidence-planning/20261206-bound-verified/packets'
P200='200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P214='214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
DENY=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:ing|s)?|vendor|external)(?:/|[.\-_]|$)')
def sha(b):return hashlib.sha256(b).hexdigest()
def j(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'),sort_keys=True)
def encode(rows):return ''.join(j(r)+'\n' for r in rows).encode()
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def rows(p,fields,keep=None,h=None):
 b=P(p).read_bytes()
 if h:assert blob(b)==h
 out={}
 for x in map(json.loads,b.splitlines()):
  k=x['iid']
  if keep is not None and k not in keep:continue
  assert k not in out;out[k]={f:x[f] for f in fields}
 return out
def sources(folder,iid,r,expect,paths):
 f=folder/(iid+'.tgz')
 assert f.stat().st_size<=80000000 and sha(f.read_bytes())==expect
 src={};cost=0
 if paths:
  with tarfile.open(f,'r:gz') as tar:
   for m in tar:
    root,_,p=m.name.partition('/')
    assert root==r['repo'].split('/')[-1]+'-'+r['commit']
    if p not in paths:continue
    assert p.endswith('.py') and p not in src and not DENY.search(p) and not p.startswith('/') and '..' not in p.split('/')
    assert m.isfile() and 0<m.size<4000000
    b=tar.extractfile(m).read();cost+=len(b);assert cost<=70000000
    enc=tokenize.detect_encoding(io.BytesIO(b).readline)[0]
    assert enc.lower().replace('_','-') in ('utf-8','utf-8-sig','iso-8859-1','ascii')
    s=b.decode(enc);src[p]=s
    if len(src)==len(paths):break
 assert src.keys()==paths
 return src,cost
def records(runs,plan,tree,folder,pool,digests):
 meta=rows(folder/'cases.jl',['repo','commit','snapshot_id'])
 split=rows(pool,['skip','split'],meta)
 manifest={}
 for p in sorted(digests.glob('doc-*.jl')):
  group=rows(p,['sha256'],meta);assert not group.keys()&manifest.keys();manifest.update(group)
 assert meta.keys()==split.keys()==manifest.keys() and len(meta)==263
 assert collections.Counter(r['split'] for r in split.values() if not r['skip'])=={'discovery':177,'audit':86}
 graph=json.loads(tree.read_bytes());assert graph['sha']==PIN
 index={r['path']:r['sha'] for r in graph['tree'] if r.get('type')=='blob'}
 plans=rows(plan,['checks'],meta,'183191648c6b0c91a1767c533bac1eecf51ca07d')
 add=rows(runs/P200,['extra'],meta,'868879c47e439f49be842f94ff9ef5d317936a40')
 base=rows(runs/P214,['arms'],meta,'149d0b8d94910395e5d500837f41fc40c84a82d2')
 assert plans.keys()==add.keys()==base.keys()==meta.keys()
 for idx,i in enumerate(sorted(meta)):
  if idx%50==0:print('input',idx,flush=True)
  r=meta[i];s=split[i]['split'];h=manifest[i]['sha256']
  assert re.fullmatch(r'[a-zA-Z0-9_.-]+',i) and re.fullmatch(r'[0-9a-f]{40}',r['commit'])
  rel=P194+'/'+i+'.json.gz';data=(runs/rel).read_bytes()
  assert blob(data)==index['runs/s3-function-locator/'+rel]
  packet=json.loads(gzip.decompress(data));assert packet['iid']==i and packet['snapshot_id']==r['snapshot_id']
  lib=packet['library']+add[i]['extra'];d=base[i]['arms']['D']
  cards=[lib[k] for k in d['table']];keys=[tuple(c['key']) for c in cards]
  assert len(set(keys))==len(cards) and len(cards) in (25,26)
  checks=plans[i]['checks'];assert len(checks)==3
  wanted={c['path'] for c in checks if (c['path'],c['symbol']) in keys and not DENY.search(c['path'])}
  texts,cost=sources(folder,i,r,h,wanted)
  lead=dict(id=sha(i.encode())[:16],split=s[0],repo=sha(r['repo'].encode())[:8],
            cost=[len(cards),sum(len(c['source_lines']) for c in cards),d['estimate'],len(texts),cost])
  sig=[lead['id'],s,h,sha(data),d['sha256'],lead['cost'],sha(j(checks).encode())]
  yield i,lead,sig,keys,cards,checks,texts
def visible(c,src):
 z={int(m[1]):m[2] for line in c['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',line))}
 assert list(z)==c['source_lines'] and z
 lines=src.splitlines()
 assert all(0<n<=len(lines) and lines[n-1]==txt for n,txt in z.items())
 return z
