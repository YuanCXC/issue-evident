"""Read pre-fix project files solely as bounded, verified data."""
import ast,gzip,hashlib,json,math,re,sys,tarfile,warnings
from pathlib import Path
from collections import Counter,defaultdict
warnings.filterwarnings('ignore',category=SyntaxWarning)
rev='e136f62d289b4b92af3a233667f77d8f6e83e987'
def sha(raw):return hashlib.sha256(raw).hexdigest()
def load(f):return {x['iid']:x for x in map(json.loads,Path(f).read_text().splitlines())}
def compact(z):return json.dumps(z,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def write(f,z):Path(f).write_text(compact(z)+'\n')
def data(retrieval,phase):
 assert phase in ('discovery','audit')
 r=retrieval/'retrieval';cohort=load(r/'cross.jl')
 s={i:d['split'] for i,d in load(r/'pool.jl').items() if i in cohort and not d['skip']}
 assert len(cohort)==263 and Counter(s.values())=={'discovery':177,'audit':86}
 # Explicit field selection. Never use covered/missing flags from legacy caches.
 cases={k:{t:v[t] for t in ('commit','snapshot_id','rank')} for k,v in load(retrieval/'downstream'/'cases.jl').items() if s.get(k)==phase}
 assert len(cases)==sum(t==phase for t in s.values())
 blobs=json.loads((r/'lineage.json').read_text())
 assert blobs['commit']==rev
 expected={x.rsplit('/',1)[1].split('.')[0]:h for x,h in blobs['inputs'].items() if x.endswith('.json.gz')}
 archives={k:r['sha256'] for p in (retrieval/'docs-index').glob('doc-*.jl') for k,r in load(p).items() if k in cases}
 for i,case in sorted(cases.items()):
  assert re.fullmatch(r'[\w-]+',i,re.ASCII) and len(set(case['rank']))==len(case['rank']) and 10<=len(case['rank'])<=50
  case.update(blob=expected[i],archive=archives[i],iid=i)
  yield case
def issue(case,packets):
 raw=(packets/(case['iid']+'.json.gz')).read_bytes()
 assert hashlib.sha1(b'blob %d\0'%len(raw)+raw).hexdigest()==case['blob']
 pkt=json.loads(gzip.decompress(raw))
 assert pkt['snapshot_id']==case['snapshot_id'] and pkt['iid']==case['iid']
 return json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue']
skip=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?|sample[s]?)(?:/|[.\-_]|$)')
def exclude(p):
 b=p.rsplit('/',1)[-1]
 return skip.search(p) or b.startswith(('test_','conftest')) or b.endswith('_test.py') or b.startswith('.') 
def tree(case,retrieval):
 archive=retrieval/'downstream'/(case['iid']+'.tgz')
 assert archive.stat().st_size<=80000000 and sha(archive.read_bytes())==case['archive']
 seen=set();size=0
 with tarfile.open(archive,'r:gz') as tar:
  for f in tar:
   prefix,_,p=f.name.partition('/')
   assert prefix.endswith('-'+case['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not f.isfile() or f.size>3000000 or exclude(p):continue
   if not (p.endswith('.py') or p in ('setup.cfg','pyproject.toml')):continue
   assert p not in seen;seen.add(p);size+=f.size;assert size<=180000000
   yield p,tar.extractfile(f).read()
def parse(s):
 try:return ast.parse(s)
 except (RecursionError,SyntaxError,ValueError,OverflowError):return None
def key(x):return x.lstrip('-').replace('-','_')
stop=set('the and that this now more than before not you are for our then new was have should had such same after like would will does but with out can from contains all into most let here use get set got find occurs may code import print def class true false raise self none return pass try while except elif else when which has isinstance any method type name index value values other example only object python line example data one file'.split())
words=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]{2,80}')
def lex(s):return (w for w in words.findall(s.lower()) if w not in stop)
def bm(q,tf):
 query=set(lex(q));n=len(tf);df=Counter(w for t in tf for w in query&t.keys())
 lengths=[sum(t.values()) for t in tf];avg=sum(lengths)/n or 1
 return [round(sum(math.log((n+1)/(.5+df[w]))*2.2*t[w]/(t[w]+1.2*(.25+.75*L/avg)) for w in sorted(query&t.keys())),5) for t,L in zip(tf,lengths)]
