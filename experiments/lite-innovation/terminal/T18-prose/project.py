"""Extract anonymous scores for the static prose test. No target project execution."""
from base import *
from observe import *
import ast,tarfile,tokenize,io,re,gzip,sys,warnings
from concurrent.futures import ProcessPoolExecutor
warnings.filterwarnings('ignore',category=SyntaxWarning)
def getdocs(i,root,cohort,paths):
 z=Path(root)/(i+'.tgz')
 assert re.fullmatch(r'[\w.-]+',i) and z.stat().st_size<80000000 and sha(z)==cohort['archive']
 docs={};paths=set(paths)
 with tarfile.open(z,'r:gz') as f:
  for m in f:
   name,_,path=m.name.partition('/')
   assert name==cohort['repo'].split('/')[-1]+'-'+cohort['commit']
   if path not in paths:continue
   assert not path.startswith('/') and '..'not in path.split('/') and path.endswith('.py')
   assert m.isfile()and not m.islnk()and not m.issym()and m.size<=4000000
   b=f.extractfile(m).read();paths.remove(path)
   try:
    s=b.decode(tokenize.detect_encoding(io.BytesIO(b).readline)[0]);docs[path]=(s.splitlines(),ast.parse(s))
   except (LookupError,RecursionError,SyntaxError,UnicodeError,ValueError):pass
   if not paths:break
 return docs
def sym(n):
 if isinstance(n,ast.Name):return n.id
 if isinstance(n,ast.Attribute):return n.attr
 if isinstance(n,ast.Subscript):return sym(n.value)
 return ''
def key(i,p):return digest(dump([i,*p]).encode())
def extract(inputs):
 i,y,c,m,root,packets=inputs
 f=Path(packets)/(i+'.json.gz');b=f.read_bytes();assert digest(b)==m[0]
 p=json.loads(gzip.decompress(b));assert p['iid']==i and c['snapshot_id']==p['snapshot_id']==m[3]
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'];Q=terms(issue);words=set(ident.findall(issue))
 K=m[1];L=p['library'];base=[tuple(L[j]['key'])for j in K]
 assert digest(dump([key(i,t)for t in base]).encode())==m[4]
 docs=getdocs(i,root,c,[v[0]for v in base])
 candidates=[];freq=Counter();matching=Counter()
 def words(s):return re.findall(r'[a-zA-Z]{2,}',s.lower())
 def grams(seq):return {g for g in zip(seq,seq[1:],seq[2:],seq[3:])if len(set(g)-nons)>=2}
 u=words(issue);seq=grams(u);bag=set(u)-nons
 A={}
 for path,(src,t)in docs.items():
  comments={}
  try:
   for token in tokenize.generate_tokens(io.StringIO(chr(10).join(src)).readline):
    if token.type==tokenize.COMMENT:comments[token.start[0]]=token.string
  except (SyntaxError,tokenize.TokenError,ValueError,IndentationError):comments={}
  for unit in t.body:
   nodes=[(unit,'')]if not isinstance(unit,ast.ClassDef)else [(n,unit.name+'.')for n in unit.body]
   for n,prefix in nodes:
    if not isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):continue
    k=path,prefix+n.name;freq[k]+=1
    if k in base:A[k]=n.lineno
    desc=ast.get_docstring(n,clean=False)or ''
    ts=words(desc);l=len(ts);hits=seq&grams(ts);pool=set(ts)
    seen=set()
    for line in range(n.lineno,n.end_lineno+1):
     if line not in comments:continue
     part=words(comments[line]);l+=len(part);hits.update(seq&grams(part));pool.update(part)
    if not l:continue
    # At most one matching four-gram per distinct function, not per occurrence.
    matching.update(hits)
    if k not in base:candidates.append((k,n.lineno,l,hits,len(bag&pool)))
 anchors=[(base[t][0],A[base[t]])for t in y['D'] if base[t]in A]
 features=[]
 for k,line,l,hits,lex in candidates:
  if freq[k]!=1:continue
  dist=min([abs(v-line)for f,v in anchors if f==k[0]]+[10**8])
  unique=sum(matching[g]==1 for g in hits)
  features.append([key(i,k),unique,len(hits),lex,l,dist])
 return features,len(docs),len(anchors),len(candidates)
def main(archive,packets,t14):
 assert sha(t14/'input.jsonl')=='f5064202646c08cf43a6b7961678eba6c915c51bf12bb06c91f55ea5d60ddae8'and sha(t14/'offer.jsonl')=='47a61b1f8463cd9c8487e3c22b9abc645f74a1dffb43f535c6cb199ded4e5395'
 R=rows(t14/'input.jsonl');A=rows(t14/'offer.jsonl')
 M=json.loads(Path('metadata.json').read_bytes());C=json.loads(Path('cohort.json').read_bytes())
 jobs=[];Z=[]
 for r,a in zip(R,A):
  i=r['iid'];assert a['iid']==i
  y={k:r[k]for k in ('iid','repo','audit','transfer','T7','D','n','pos')};y['prev']=a['arms']['full'];y['members']=[]
  if y['prev']is None:jobs.append((i,y,C[i],M[i],archive,packets))
  Z.append(y)
 assert len(jobs)==237 and len(Z)==263
 with ProcessPoolExecutor(3)as ex:
  for j,(features,n,b,m) in enumerate(ex.map(extract,jobs)):
   y=jobs[j][1];y['members']=features;y['stats']=[n,b,m]
 for y in Z:
  keys=sorted(v[0]for v in y['members']);rank={t:j for j,t in enumerate(keys)}
  assert len(keys)==len(rank)
  for v in y['members']:v[0]=rank[v[0]]
 seal('inputs.jsonl',''.join(dump(x)+'\n'for x in Z))
 print('rows',len(Z),'with names',sum(bool(y['members'])for y in Z),'unique',sum(any(x[1]for x in r['members'])for r in Z))
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
