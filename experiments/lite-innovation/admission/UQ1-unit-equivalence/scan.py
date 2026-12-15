"""UQ1: passive parsing, no model or target-runtime dependency. Python 3.12."""
from __future__ import annotations
from collections import Counter,defaultdict
from fractions import Fraction as F
import hashlib,gzip,json,keyword,re,sys,random
from pathlib import Path
REV='e136f62d289b4b92af3a233667f77d8f6e83e987'
COHORT='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
TREE='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
RD='9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d'
S3='runs/s3-function-locator/'
P=S3+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
E=S3+'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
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
 allowed={i for i,e in zip(order,rd) if not e['blocked'] and not GUARD.search(load(i)[0])}
 extra={}
 for ln in blob(root,E,pins).splitlines():
  m=re.search(rb'"iid"\s*:\s*"([A-Za-z0-9_\-]+)"',ln)
  assert m
  if m[1].decode() in allowed:
   x=json.loads(ln);i=x['iid'];assert i==m[1].decode() and i not in extra;extra[i]=x['extra']
 assert extra.keys()==allowed
 for j,(i,e)in enumerate(zip(order,rd)):
  row=dict(idx=j,group=e['g'],guard='prior' if e['blocked']else 'additional' if i not in allowed else None)
  if i not in allowed:
   yield row,None,None,None
   continue
  txt,pk=load(i);assert not GUARD.search(txt)
  lib=pk['library']+extra[i];n=len(pk['bound'])
  assert set(tuple(c['key'])for c in lib)==set(map(tuple,pk['bound']))==set(tuple(c['key'])for c in lib[:n])
  yield row,txt,lib,pk

UNITS={}
def add(dim,ratio,abbreviations,words=''):
 for word in abbreviations.split()+[w+tail for w in words.split()for tail in ('','s')]:
  assert word not in UNITS
  UNITS[word]=dim,F(ratio)
add('time',F(1,10**9),'ns','nanosecond')
add('time',F(1,10**6),'us µs μs','microsecond')
add('time',F(1,1000),'ms','millisecond')
add('time',1,'s','second')
add('time',60,'min','minute')
add('time',3600,'h','hour')
add('time',86400,'','day')
add('length',F(1,10**9),'nm','nanometer nanometre')
add('length',F(1,10**6),'um µm μm','micrometer micrometre')
add('length',F(1,1000),'mm','millimeter millimetre')
add('length',F(1,100),'cm','centimeter centimetre')
add('length',1,'m','meter metre')
add('length',1000,'km','kilometer kilometre')
inch=F(254,10000)
add('length',inch,'in inch inches')
add('length',inch*12,'ft foot feet')
add('length',inch*36,'yd','yard')
add('length',inch*36*1760,'mi','mile')
add('mass',F(1,1000),'mg','milligram')
add('mass',1,'g','gram')
add('mass',1000,'kg','kilogram')
for j,(s,u)in enumerate(zip(['Hz','kHz','MHz','GHz'],['hertz','kilohertz','megahertz','gigahertz'])):
 add('frequency',1000**j,s+' '+u)
add('capacity',F(1,1000),'mL','milliliter millilitre')
add('capacity',1,'L','liter litre')
add('angle',1,'arcsec','arcsecond')
add('angle',60,'arcmin','arcminute')
add('angle',3600,'° deg','degree')
add('bytes',1,'B','byte')
for j,prefix in enumerate(['kilo','mega','giga','tera'],1):
 add('bytes',1000**j,'kMGT'[j-1]+'B',prefix+'byte')
for j,prefix in enumerate(['kibi','mebi','gibi','tebi'],1):
 add('bytes',1024**j,'KMGT'[j-1]+'iB',prefix+'byte')
UR='(?:'+'|'.join(re.escape(t)for t in sorted(UNITS,key=lambda s:(-len(s),s)))+')'
NUMBER=r'(?P<num>[+-]?(?:\d{1,18}(?:\.\d{0,18})?|\.\d{1,18})(?:[eE][+-]?\d{1,2})?)'
FIELD=r"(?P<unit>"+UR+r")"
TERM=r'(?!\w)'
MUL=r'\s*(?:\*\s*(?:(?:u|units)\s*\.\s*)?|,\s*(?:unit\s*=\s*)?[\x22\x27]|(?:(?:u|units)\s*\.\s*)?)'
Q1=re.compile(r'(?<![\w.\-+])'+NUMBER+MUL+FIELD+TERM)
Q2=re.compile(r'(?<![\w])(?:[A-Za-z]\w*_)?'+FIELD+r'\s*=\s*'+NUMBER+r'(?![\w.]|\.\d)')
UWORD=re.compile(r'(?<![^\W_])('+UR+r')(?![^\W_])')
def quantities(t):
 out=[]
 for rx in Q1,Q2:
  for m in rx.finditer(t):
   num=m['num']
   if not num.isascii()or sum(c.isdigit()for c in num)>18:continue
   exponent=re.search('[eE]([+-]?[0-9]+)$',num)
   if exponent and abs(int(exponent[1]))>18:continue
   v=F(num);u=m['unit'];d,f=UNITS[u]
   out.append((d,(d,f),v,(d,f*v),u,m[0]))
 return out
REQUIRE=re.compile(r'(?i)\b(?:expected?|should|must|require[ds]?|desired|ought to|supposed to)\b')
SEEN=re.compile(r'(?i)\b(?:actual(?:\s+(?:output|result|value))?|observed(?:\s+(?:output|result|value))?)\s*[:=]')
CONSOLE=re.compile(r'^(?:>>>|In\s*\[(\d+)\]\s*:)\s*\S')
RETURN=re.compile(r'^Out\s*\[(\d+)\]\s*:')
def channel(t,prev):
 n=CONSOLE.match(prev);r=RETURN.match(t)
 if CONSOLE.match(t):return 'mention'
 explicit=bool(SEEN.search(t))
 expectation=bool(REQUIRE.search(t))
 shown=bool(n and (not n[1] and not r or r and n[1]==r[1]))
 if (explicit or shown)and expectation:return 'mixed'
 if explicit or shown:return 'seen'
 return 'need' if expectation else 'mention'
def project(row,txt,lib,pk):
 if lib is None:return row
 maps=[{}for _ in range(6)]
 def mask(q):return [m.setdefault(v,len(m))for m,v in zip(maps,q)]
 issue=[];prev='';excluded=0
 for line in txt.splitlines():
  t=line.strip()
  if not lineok(t):prev='';excluded+=1;continue
  for q in quantities(t):issue.append([channel(t,prev),int(q[2]!=0),*mask(q)])
  prev=t
 row.update(q=issue,hidden=excluded,nkeys=len(pk['bound']),ncards=len(lib))
 if not issue:return row
 fields=set(maps[4])
 idx=defaultdict(list);filtered=badlines=0
 for c in lib:
  k=tuple(c['key'])
  if not safe(k):filtered+=1;continue
  idx[k].append(c)
 result=[]
 for k,cs in idx.items():
  samples=set();u=set();done=set()
  for c in cs:
   rows=[(int(m[1]),m[2])for line in c['text'].split('\n')if(m:=re.fullmatch(r'(\d+): (.*)',line))]
   assert c['source_lines']==[i for i,t in rows]and rows
   for i,t in rows:
    if i in done:continue
    done.add(i)
    if not lineok(t):badlines+=1;continue
    for x in quantities(t):
     samples.add(tuple(mask(x)))
    u.update(fields.intersection(UWORD.findall(t)))
  u.update(fields.intersection(UWORD.findall(k[1])))
  if samples or u:result.append([sorted(maps[4][w]for w in u),sorted(samples)])
 row.update(checked=len(idx),filtered=filtered,hidden_source=badlines,support=sorted(result))
 row['dims']=list(maps[0])
 row['scales']=[[maps[0][d],f.numerator,f.denominator] for d,f in maps[1]]
 return row
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 for inputs in cases(Path(sys.argv[1]).resolve()):print(js(project(*inputs)),flush=True)
