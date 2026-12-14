"""Extract anonymous scores for the static class-hierarchy test. No target project execution."""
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
 count=Counter();nodes={};groups=defaultdict(list)
 for path,(src,t)in docs.items():
  for n in t.body:
   if isinstance(n,ast.ClassDef):
    cl=(path,n.name);nodes[cl]=n;count[cl]+=1;groups[n.name].append(cl)
 parents={};funcs={};freq=Counter()
 for (path,name),n in nodes.items():
  c=(path,name)
  if count[c]!=1:continue
  parents[c]=set()
  for a in n.bases:
   b=sym(a)
   if (path,b)in nodes:
    if count[path,b]==1:parents[c].add((path,b))
   elif len(groups[b])==1:parents[c].add(groups[b][0])
  for z in n.body:
   if isinstance(z,(ast.FunctionDef,ast.AsyncFunctionDef)):
    k=(path,name+'.'+z.name);funcs[k]=(c,z);freq[k]+=1
 def dist(a,b):
  if a==b:return 0
  if b in parents.get(a,set())or a in parents.get(b,set()):return 1
  if any(b in parents.get(z,set())for z in parents.get(a,set()))or any(a in parents.get(z,set())for z in parents.get(b,set())):return 2
  return 0
 anchors=[]
 for s,j in enumerate(y['D']):
  k=base[j]
  if freq[k]==1:
   b,z=funcs[k];anchors.append((s,b,z.name,z.lineno))
 features=[]
 for k,(a,z)in sorted(funcs.items()):
  if k in base or freq[k]!=1:continue
  matching=[v for v in anchors if v[2]==z.name]
  if not matching:continue
  d=[dist(a,b)for s,b,_,_ in matching]
  sib=any(parents.get(a,set())&parents.get(b,set())for s,b,_,_ in matching)
  same=any(a[0]==b[0]for s,b,_,_ in matching)
  close=min([abs(z.lineno-l)for s,b,_,l in matching if b[0]==a[0]]+[10**8])
  lexical=len(Q&terms(k[1]+' '+'\n'.join(docs[k[0]][0][z.lineno-1:z.end_lineno])))
  features.append([key(i,k),int(a[1]in words),min((v for v in d if v),default=0),lexical,min(q[0]for q in matching),int(sib),int(same),close])
 return features,len(docs),len(anchors),len(funcs)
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
 seal('inputs.jsonl',''.join(dump(x)+'\n'for x in Z))
 print('rows',len(Z),'with names',sum(bool(y['members'])for y in Z),'inherited',sum(any(x[2]for x in r['members'])for r in Z))
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
