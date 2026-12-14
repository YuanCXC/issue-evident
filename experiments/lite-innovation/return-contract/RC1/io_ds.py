"""DS1. Input and cost checks derived from the prior local B1 (reviewed helpers only). Offline static retrieval only; no target imports, network or labels."""
from __future__ import annotations
import ast, concurrent.futures, gzip, hashlib, io, json, keyword, math, os
from pathlib import Path
import random, re, sys, tarfile, tokenize, warnings
from collections import Counter, defaultdict
warnings.simplefilter('ignore',SyntaxWarning)
REV='e136f62d289b4b92af3a233667f77d8f6e83e987'
COHORT='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
TREE='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
QHASH='e1ac59a6d9f786e5d29324f23ea0182b4668b47bd8e6ad6f7b1af92dd9219d48'
ACHASH='1e5dc94ed33b1e39d41b0309914cece173d74141c23d339d713a888014294c9e'
THASH='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
S3='runs/s3-function-locator/'
D=S3+'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
E=S3+'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P=S3+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
INT=S3+'168-s3-string-ids/20261203T143256-pilot/interface.json'
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def h(b):return hashlib.sha256(b).hexdigest()
def check(p,digest):
 b=p.read_bytes()
 assert h(b)==digest
 return b
def blob(p,digest):
 b=p.read_bytes()
 assert hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()==digest
 return b
def provenance(cohort,tree):
 cases=json.loads(check(cohort,COHORT))
 assert Counter(x['split']for x in cases.values())==dict(discovery=177,audit=86)
 t=json.loads(tree.read_bytes())
 assert t['sha']==REV and not t['truncated']
 pins={q['path']:q['sha']for q in t['tree'] if q['type']=='blob'}
 assert h(js(sorted(pins.items())).encode())==TREE
 return cases,pins
def table(b,cases,fn):
 out={}
 for ln in b.splitlines():
  m=re.search(rb'"iid"\s*:\s*"([A-Za-z0-9_\-]+)"',ln)
  assert m
  if m[1].decode() in cases:
   x=json.loads(ln)
   assert x['iid']==m[1].decode()
   assert x['iid'] not in out
   out[x['iid']]=fn(x)
 assert cases.keys()==out.keys()
 return out
def cohort_order(cases):return sorted(cases,key=lambda i:h(('b1rows/'+i).encode()))
def hide_order(iid,n):
 perm=list(range(n));random.Random('b1-local/'+iid).shuffle(perm)
 return perm
def root_group(cases,iid):
 return sorted({x['repo'] for x in cases.values()},key=lambda r:h(('b1group/'+r).encode())).index(cases[iid]['repo'])

# Q's normalization policy. Each matching source identifier is counted once per occurrence.
RX=re.compile(r'[A-Za-z_]\w*',re.ASCII)
STOP=set(keyword.kwlist)|set('self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following'.split())
def words(s):
 return {a for w in RX.findall(s.lower().replace('-','_')) if len(a:=w.strip('_'))>=3 and a not in STOP}
SKIP=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)')
def safe(p):
 return not re.search(r"(?i)(authenticat|password|vulnerab|credential|security|injection|crypto|secrets|signing|sqli|xss|session|token|backdoor|malicious)",p) and p.endswith('.py') and not SKIP.search(p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def render(c,pos):
 rows=[(int(m[1]),m[2])for line in c['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',line))]
 assert c['source_lines']==[r[0]for r in rows] and rows
 return dict(id='LOC_'+chr(65+pos),path=c['key'][0],qname=c['key'][1],lines=c['source_lines'],source='\n'.join(r[1]for r in rows))
def count(s):return len(TOK.encode(s,add_special_tokens=False).ids)
def costs(c):return [len(c['lines']),count(c['source']),count(js(c))]
def meter(iid,issue,lib,tab):
 cards=[render(lib[j],i)for i,j in enumerate(tab)]
 random.Random('198-source-final-'+iid).shuffle(cards)
 m=IFACE['instruction']+js(dict(issue=issue,candidates=cards))
 return h(m.encode()),count(HEADER+m+END)
def batches(lib,n,q):
 keys=[tuple(v['key'])for v in lib]
 index={k:j for j,k in enumerate(keys[:n])}
 assert len(index)==n and set(index)==set(keys)
 by=[[] for _ in index]
 for j,k in enumerate(keys):by[index[k]].append(j)
 union=[words(k[1])|words('\n'.join(lib[j]['text'].split('\n',1)[1]for j in by[i]))for i,k in enumerate(keys[:n])]
 freq=Counter(t for a in union for t in a&q)
 rare={t for t,v in freq.items()if v<=max(4,n//10)}
 lids=[index[k]for k in keys]
 return keys[:n],lids,by,union,rare
def legal(lib,jslots,seat,limit,rare):
 choices=[]
 for j in jslots:
  c=render(lib[j],seat)
  if len(c['lines'])>limit[0]:continue
  v=words(c['source'])|words(c['qname'])
  choices.append((-len(v&rare),-len(c['lines']),j,c,v))
 for _,_,j,c,v in sorted(choices):
  if count(js(c))<=limit[2] and count(c['source'])<=limit[1]:
   return j,v,frozenset(c['lines'])
 return None

FN=ast.FunctionDef,ast.AsyncFunctionDef
NESTED=(*FN,ast.ClassDef,ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)
def parse(src):
 text=src.decode(tokenize.detect_encoding(io.BytesIO(src).readline)[0])
 lines=text.replace('\r\n','\n').replace('\r','\n').split('\n')
 root=ast.parse(text);db=defaultdict(list)
 def walk(node,p):
  if isinstance(node,(*FN,ast.ClassDef)):
   p=(*p,node.name)
   if isinstance(node,FN):db[node.name].append(('.'.join(p),node))
  for ch in ast.iter_child_nodes(node):walk(ch,p)
 walk(root,())
 return lines,db
def bind(lines,db,k,cards):
 q=k[1];lo=10**8;hi=0
 for c in cards:
  lo=min(lo,min(c['source_lines']));hi=max(hi,max(c['source_lines']))
  for s in c['text'].split('\n'):
   m=re.fullmatch(r'(\d+): (.*)',s)
   if m and not (1<=int(m[1])<=len(lines) and lines[int(m[1])-1]==m[2]):return
 found=[f for name,f in db[q.split('.')[-1]] if (name==q or name.endswith('.'+q))and f.lineno<=lo<=hi<=f.end_lineno]
 if len(found)==1:return found[0]
def index(iid,meta,keys,by,lib,q,ct):
 target=ARCH/(iid+'.tgz');assert target.stat().st_size<80000000
 raw=check(target,meta['archive']);ct['archives']+=1
 files=defaultdict(list);db={}
 for r,k in enumerate(keys):
  if safe(k[0]) and not re.search(r"(?i)(authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious)",k[1]):files[k[0]].append(r)
  else:ct['filtered']+=1
 seen=set();size=0
 with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as tar:
  for o in tar:
   root,_,p=o.name.partition('/')
   assert root==meta['repo'].split('/')[-1]+'-'+meta['commit'] and '..' not in p.split('/')and not p.startswith('/')
   if p not in files or not o.isfile()or o.size>4000000:continue
   assert not o.issym() and not o.islnk() and p not in seen
   seen.add(p);size+=o.size;assert size<=180000000
   try:lines,lookup=parse(tar.extractfile(o).read())
   except (SyntaxError,ValueError,LookupError,RecursionError,UnicodeError):
    ct['parse_skips']+=1;continue
   ct['files']+=1
   for r in files[p]:
    f=bind(lines,lookup,keys[r],[lib[j]for j in by[r]])
    if f is None:ct['ambiguous']+=1;continue
    db[r]=f
   if len(seen)==len(files):break
 ct['definitions']+=len(db);ct['length_gt8']+=sum(v.end_lineno-v.lineno>=8 for v in db.values())
 return db

def setup(args):
 global ROOT,ARCH,CASES,PINS,Q,AC,ORIG,EXTRA,IFACE,HEADER,END,TOK
 ROOT,ARCH,cohort,tree,q,ac,token,dev=map(Path,args)
 assert __debug__ and sys.version_info[:2]==(3,12)
 if str(dev)!='-':sys.path.insert(0,str(dev.resolve()))
 import tokenizers
 assert tokenizers.__version__=='0.22.1'
 check(token,THASH);TOK=tokenizers.Tokenizer.from_file(str(token))
 cases,PINS=provenance(cohort,tree)
 CASES={i:v for i,v in cases.items()if v['split']=='discovery'}
 Q=table(check(q,QHASH),CASES,lambda x:x['arms'])
 AC=table(check(ac,ACHASH),CASES,lambda x:x['arms'])
 ORIG=table(blob(ROOT/D,PINS[D]),CASES,lambda x:{k:x['arms']['D'][k]for k in ('table','estimate','sha256')})
 EXTRA=table(blob(ROOT/E,PINS[E]),CASES,lambda x:x['extra'])
 IFACE=json.loads(blob(ROOT/INT,PINS[INT]))
 HEADER='<|im_start|>system\n'+IFACE['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
 END='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 return cohort_order(CASES)
