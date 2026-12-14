"""Test headings and file designations; never use test bodies, assertions or imports as evidence."""
from source import *
import functools
BAD=re.compile(r'(?i)cve[-_ ]?\d|vulnerab|exploit|securit|inject|payload|xss|sqli|csrf|ssrf|smuggl|traversal|malici|passwd|password|authentic|authorization|access_token|secret_key|cryptogr|attack|malware|shellcode|bypass|privilege|denial.of.service|untrusted|dangerous|credentials?|private.key|login')
SKIP=re.compile(r'(?i)(?:^|/)(?:vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?|samples?|examples?|auth|secrets?)(?:/|[.\-_]|$)')
TESTFILE=re.compile(r'(^|/)(?:tests?/|testing/|test[^/]*\.py$|[^/]*_test\.py$)')
BLOCK=stop|set('test tests testing testcase cases case old assert pytest unittest class given actual expected example bug regression'.split())
DECL=re.compile(r'(?m)^(?P<indent>[ \t]*)(?:async[ \t]+)?(?P<kind>class|def)[ \t]+(?P<name>[a-zA-Z_]\w*)[(:\s]')
@functools.lru_cache(maxsize=110000)
def tokens(z):
 return frozenset(w for w in re.findall(r'[a-z][a-z0-9]{2,}',re.sub(r'([a-z0-9])([A-Z])',r'\1 \2',z).lower()) if w not in BLOCK)
def norm(z):
 z=re.sub(r'[^a-z0-9]','',z.lower())
 return re.sub('^(?:testcase|tests|test)|(?:testcase|tests|test)$','',z)
def module(p):
 parts=p[:-3].split('/');leaf=parts.pop();k=norm(leaf)
 return k if k else next((norm(x) for x in reversed(parts) if norm(x)),'')
def headings(s):
 # Static lexemes only; use top-level test funcs or indented methods under a top-level class.
 out=[];cls=''
 for m in DECL.finditer(s):
  name=m['name']
  if not m['indent']:cls=name if m['kind']=='class' else ''
  if m['kind']!='def' or not name.startswith('test') or BAD.search(cls+' '+name):continue
  if m['indent'] and not cls:continue
  out.append((cls,name))
 return out
def production(s):
 return {norm(m['name']) for m in DECL.finditer(s) if not m['indent'] and not BAD.search(m['name'])}
cache={}
def project(case,R,P):
 q=issue(case,P);Q=tokens(q);F=case['rank'];K=set(F);cls=defaultdict(set);mods=defaultdict(set);tf={};events=[];size=0
 a=R/'downstream'/(case['iid']+'.tgz')
 assert a.stat().st_size<=80000000 and sha(a.read_bytes())==case['archive']
 with tarfile.open(a,'r:gz') as tar:
  for f in tar:
   prefix,_,p=f.name.partition('/')
   assert prefix.endswith('-'+case['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not f.isfile() or f.size>3000000 or not p.endswith('.py') or SKIP.search(p) or BAD.search(p):continue
   test=bool(TESTFILE.search(p))
   if not test and (p not in K or exclude(p)):continue
   size+=f.size;assert size<=200000000
   b=tar.extractfile(f).read();k=(test,hashlib.sha256(b).digest())
   if k not in cache:
    if len(cache)>24000:cache.clear()
    s=b.decode('utf8',errors='replace')
    cache[k]=headings(s) if test else (production(s),Counter(lex(s)))
   if test:
    leaf=module(p);basename=Path(p).stem;owner=tokens(basename if norm(basename) else leaf)
    for c,fn in cache[k]:events.append((leaf,norm(c),owner|tokens(c),tokens(fn)))
   else:
    names,tf[p]=cache[k]
    for n in names:
     if len(n)>=3:cls[n].add(F.index(p))
    if len(module(p))>=3:mods[module(p)].add(F.index(p))
 n=len(events);df=Counter(t for _,_,A,B in events for t in (A|B)&Q)
 idf={w:math.log((n+1)/(.5+z)) for w,z in df.items()}
 def mass(a):return sum(idf[t] for t in sorted(a&Q))
 ranked=[];matched=0
 for p,c,A,B in events:
  cand=mods.get(p,set())|cls.get(c,set())
  if cand:ranked.append((sorted(cand),A,B))
 votes={k:[0.]*len(F) for k in ('full','direct','flat','owner','behavior','rotate')}
 candidates={k:[] for k in votes}
 for j,(target,a,b) in enumerate(ranked):
  x=mass(a);y=mass(b);m=mass(b-a)
  z=mass(ranked[(j+1)%len(ranked)][2]-a)
  vals=[math.sqrt(x*m),math.sqrt(x*y),x+m,x,y,math.sqrt(x*z)]
  for name,v in zip(votes,vals):
   if v>0:candidates[name].append((round(v,7),j,target))
 for name,v in candidates.items():
  for w,j,target in sorted(v,key=lambda row:(-row[0],row[1]))[:24]:
   for t in target:votes[name][t]+=w/len(target)
 votes['bm25']=bm(q,[tf.get(p,Counter()) for p in F])
 return dict(n=len(F),files=len(tf),events=n,bound=len(ranked),matched=min(24,len(candidates['full'])),active=any(votes['full']),vote={k:[round(z,7) for z in v] for k,v in votes.items()})
if __name__=='__main__':
 R,P=map(Path,sys.argv[1:3]);phase=sys.argv[3];m,j=map(int,sys.argv[4:6]);out={}
 for k,r in enumerate(data(R,phase)):
  if k%m!=j:continue
  out[r['iid']]=project(r,R,P)
  if len(out)%15==0:print(j,len(out),sum(z['active'] for z in out.values()),flush=True)
 write(f'suite-{phase}-{j}.local',out)
