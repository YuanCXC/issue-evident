"""BR1: passive parsing, no model or target-runtime dependency. Python 3.12."""
from __future__ import annotations
from collections import Counter,defaultdict
import hashlib,gzip,json,keyword,re,sys,random
from pathlib import Path
REV='e136f62d289b4b92af3a233667f77d8f6e83e987'
COHORT='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
TREE='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
RD='9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d'
S3='runs/s3-function-locator/'
P=S3+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
ORDER='runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl'
GUARD=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?|rce|xxe|xss|unsafe|privilege|spoofing|directory.traversal|sandbox.escape|arbitrary.code|malware)\b')
BAD=re.compile(r'(?i)^(?:__|.*(?:authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious|exploit|encrypt|decrypt|hack|bypass))')
SKIP=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)')
HIDE=re.compile(r"(?i)\b(?:https?|ssh|request[s]?|subprocess|system|secret|auth|password|token|session|compile|eval|exec|open|shell|socket|curl|popen|pickle|login|sql|delete|kill|crypt|crypto|encryption|decrypt|encrypt|cookie)\b|://|[\x00]")
def safe(k):
 p,name=k
 return p.endswith('.py') and not SKIP.search(p) and not BAD.match(p) and not any(BAD.match(t)for t in name.split('.')) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def lineok(t):return not GUARD.search(t) and not HIDE.search(t)
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def sha(b):return hashlib.sha256(b).hexdigest()
def hread(p,h):
 r=p.read_bytes();assert sha(r)==h;return r
def blob(root,path,pins):
 r=(root/path).read_bytes();assert hashlib.sha1(b'blob %d\0'%len(r)+r).hexdigest()==pins[path];return r
def cases(home):
 c=json.loads(hread(home/'terminal/origin/cohort.json',COHORT))
 assert Counter(x['split']for x in c.values())==dict(discovery=177,audit=86)
 t=json.loads((home/'retrieval/git-tree.json').read_bytes())
 assert t['sha']==REV and not t['truncated']
 pins={q['path']:q['sha']for q in t['tree']if q['type']=='blob'}
 assert sha(js(sorted(pins.items())).encode())==TREE
 dev={i:x for i,x in c.items()if x['split']=='discovery'}
 order=sorted(dev,key=lambda i:sha(('b1rows/'+i).encode()))
 repos=sorted({x['repo'] for x in dev.values()},key=lambda r:sha(('b1group/'+r).encode()))
 rd=[json.loads(a)for a in hread(home/'slice/RD1-public/observations.jl',RD).splitlines()]
 assert len(order)==len(rd)==177 and sum(e['blocked']for e in rd)==6
 assert all(repos[e['g']]==dev[i]['repo']for i,e in zip(order,rd))
 root=home/'admission-ai/cache'
 def load(i):
  pk=json.loads(gzip.decompress(blob(root,P+i+'.json.gz',pins)))
  assert pk['iid']==i and pk['snapshot_id']==dev[i]['snapshot_id']
  txt=json.loads(pk['terminal_prefix'].split('\n',1)[1])['issue']
  return txt,pk

 # Discard everything except ID and the exact old ranked path list.
 allow={i for i,x in zip(order,rd)if not x['blocked'] and not GUARD.search(load(i)[0])}
 files={}
 for ln in blob(home/'retrieval/spool',ORDER,pins).splitlines():
  m=re.search(rb'"iid"\s*:\s*"([a-zA-Z0-9_\-]+)"',ln)
  assert m
  i=m[1].decode()
  if i not in allow:continue
  f=re.search(rb'"files"\s*:\s*(\[)',ln);assert f
  r,_=json.JSONDecoder().raw_decode(ln[f.start(1):].decode())
  assert i not in files and isinstance(r,list)and all(isinstance(v,str)for v in r)and len(set(r))==len(r)and 10<=len(r)<=50
  files[i]=r
 assert set(files)==allow
 for j,(i,e)in enumerate(zip(order,rd)):
  row=dict(idx=j,group=e['g'],guard='prior' if e['blocked']else 'additional'if i not in allow else None)
  if i not in allow:
   yield row,None,None,None,None
  else:yield row,load(i)[0],files[i],dev[i],home/'retrieval/downstream'/(i+'.tgz')

import io,tarfile
def tree(files,meta,path,stats):
 pool={f:n for n,f in enumerate(files)if safe((f,'eligible'))and '/migrations/'not in f}
 stats['eligible_files']=len(pool);stats['window_files']=len(files)
 assert path.stat().st_size<80_000_000
 raw=hread(path,meta['archive']);stats['archive']=1
 seen=set();size=0
 with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz')as t:
  for o in t:
   prefix,_,p=o.name.partition('/')
   assert prefix==meta['repo'].split('/')[-1]+'-'+meta['commit'] and '..'not in p.split('/') and not p.startswith('/')
   if p not in pool or not o.isfile() or o.size>4_000_000:continue
   assert not o.issym()and not o.islnk()and p not in seen
   seen.add(p);size+=o.size;assert size<=180_000_000
   try:
    v=t.extractfile(o).read().decode('utf-8-sig')
   except UnicodeError:stats['bad_encoding']+=1;continue
   stats['loaded_files']+=1
   yield pool[p],v
   if len(seen)==len(pool):break
 stats['bytes']=size
