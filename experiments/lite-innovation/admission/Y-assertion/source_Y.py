"""Pre-fix benign test observation as static syntax only. No import, execution, extraction or patch input."""
from bench import *
import ast,tarfile,textwrap,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
CACHE=Path(os.environ.get('PREFX_CACHE','snapshots'))
SPECS=json.loads(Path('static_manifest.json').read_text());HASH=json.loads(Path('source_digests.json').read_text())
TESTFILE=re.compile(r'(^|/)(?:tests?/|test[^/]*\.py$|[^/]*_test\.py$)')
BAD=re.compile(r'(?i)cve[-_ ]?\d|vulnerab|exploit|securit|inject|payload|xss|sqli|csrf|ssrf|smuggl|traversal|malici|passwd|password|authentic|authorization|access_token|secret_key|cryptogr|attack|malware|shellcode|bypass|privilege|denial.of.service|untrusted|dangerous')
DEF=re.compile(r'(?m)^([ \t]*)(?:async[ \t]+)?def[ \t]+(test\w*)[ \t]*\(')
def snippets(iid,spec):
 target=CACHE/(iid+'.tgz');assert filehash(target)==HASH[iid];seen=set()
 with tarfile.open(target,'r:gz') as tf:
  for m in tf:
   if not m.isfile():continue
   head,_,p=m.name.partition('/')
   if not p.endswith('.py') or not TESTFILE.search(p) or BAD.search(p) or m.size>3_000_000:continue
   assert head.endswith('-'+spec[1]) and not p.startswith('/') and '..' not in p.split('/') and p not in seen
   seen.add(p)
   b=tf.extractfile(m).read()
   if b'def test' not in b:continue
   text=b.decode('utf8','replace')
   matches=list(DEF.finditer(text))
   for j,start in enumerate(matches):
    stop=matches[j+1].start() if j+1<len(matches) else len(text)
    buf=text[start.start():min(start.start()+16001,stop)]
    lines=buf.splitlines();indent=start.group(1)
    if not lines or BAD.search(start.group(2)):continue
    end=1
    while end<len(lines):
     t=lines[end]
     if t.strip() and not t.lstrip().startswith('#') and not t.startswith((indent+' ',indent+'\t')):break
     end+=1
    fragment='\n'.join(lines[:end])
    if len(fragment)>16000 or BAD.search(fragment):continue
    yield p,start.start(),fragment
def calls(node):
 names=set()
 for t in ast.walk(node):
  if isinstance(t,ast.Call):
   v=t.func;name=v.id if isinstance(v,ast.Name) else v.attr if isinstance(v,ast.Attribute) else ''
   if name and not name.lower().startswith(('assert','test_')):names.add(name)
 return names
def assertion_sources(fragment):
 try:root=ast.parse(textwrap.dedent(fragment)).body[0]
 except (SyntaxError,IndexError,RecursionError,ValueError):return None
 if not isinstance(root,(ast.FunctionDef,ast.AsyncFunctionDef)):return None
 assignments=defaultdict(list);checks=[]
 for n in ast.walk(root):
  if isinstance(n,(ast.Assign,ast.AnnAssign)) and n.value is not None:
   for t in n.targets if isinstance(n,ast.Assign) else [n.target]:
    if isinstance(t,ast.Name):assignments[t.id].append((n.lineno,n.value))
  if isinstance(n,ast.Assert):checks.append(n.test)
  if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call):
   fn=n.value.func;name=fn.id if isinstance(fn,ast.Name) else fn.attr if isinstance(fn,ast.Attribute) else ''
   if name.startswith('assert'):checks.append(n.value)
 direct=set();carried=set()
 for n in checks:
  direct.update(calls(n))
  for t in ast.walk(n):
   if isinstance(t,ast.Name) and isinstance(t.ctx,ast.Load):
    before=[(j,v) for j,v in assignments[t.id] if j<n.lineno]
    if before:carried.update(calls(max(before,key=lambda z:z[0])[1]))
 return (direct|carried,direct,carried,calls(root),set(RX.findall(fragment)),len(checks))
def shortlist(x):
 spec=SPECS[x.iid];assert x.p['snapshot_id']==spec[2]
 q=words(x.p['issue']);stats=Counter();freq=Counter();docs=[]
 for path,off,fragment in snippets(x.iid,spec):
  stats['tests']+=1
  toks=words(fragment);hit=q&toks;freq.update(hit)
  if len(hit)>=2:docs.append((path,off,fragment,hit,len(toks)))
 stats['overlap']=len(docs);n=stats['tests']
 def order(rec):
  path,off,fragment,hit,size=rec
  return (-round(sum(math.log((n+1)/(freq[t]+1)) for t in sorted(hit))/math.log(2+size),9),path,off)
 kept=[]
 for doc in sorted(docs,key=order)[:10]:
  info=assertion_sources(doc[2])
  if info is None:stats['parse_skip']+=1;continue
  weight=-order(doc)[0]
  if weight<=0:continue
  kept.append((weight,info));stats['inspected']+=1;stats['checks']+=info[-1]
 return kept,stats
def feature(x):
 docs,stats=shortlist(x);result={}
 # Denominator is all P194 functions with that short name, including those already admitted.
 mentions=set(RX.findall(x.p['issue']));names=defaultdict(set)
 for k in x.by:
  nm=k[1].rsplit('.',1)[-1]
  if nm in ('__init__','__new__') and '.' in k[1]:nm=k[1].split('.')[-2]
  names[nm].add(k)
 counts=defaultdict(lambda:[0.0]*9)
 for j,(value,s) in enumerate(docs):
  dep,direct,carried,allcalls,raw,num=s
  rotated=docs[(j+1)%len(docs)][1][0] if len(docs)>1 else set()
  for code,aliases in enumerate((dep,direct,carried,allcalls,raw,rotated,dep,dep if num==1 else set(),dep)):
   for nm in aliases:
    if nm not in names or (code!=6 and nm in mentions):continue
    support=value/(1 if code==8 else len(names[nm]))
    for k in names[nm]:
     if k not in x.seen:counts[x.rank[k]][code]+=support
 for j,v in counts.items():result[j]=[round(a,9) for a in v]
 return result,dict(stats)
