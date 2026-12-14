"""Only needed where 045 rank 50 is insufficient. Rebuild lexical ranking from static .py using 045 constants."""
from graph import *
import math,re,functools,gzip,time
stop=set('the a an and or of to in is it for on be with this that as at by from but not are was were when which would should could can will if then than there these those we you i my our its have has had do does did so such also only some any all no self none true false return def class import print elif else while try except finally lambda yield pass raise assert global nonlocal del'.split())
word=re.compile('[A-Za-z_][A-Za-z_0-9]*')
camel=re.compile('[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+')
@functools.lru_cache(maxsize=100000)
def split(w):return tuple(t.lower() for p in w.split('_') for t in camel.findall(p) if len(t)>=2 and t.lower() not in stop)
def tok(s):return [w for v in word.findall(s) for w in split(v)]
def no_test(p):
 *dirs,b=p.split('/')
 return not(set(dirs)&{'tests','testing','test'} or b.startswith(('test_','conftest')) or b=='test.py' or b.endswith('_test.py'))
def symbols(txt):
 names=[];seen=set()
 def visit(seq,prefix):
  for u in seq:
   if isinstance(u,(ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef)):
    q=prefix+u.name;names.append(q);seen.add(q);visit(u.body,q+'.')
   elif not prefix and isinstance(u,(ast.Assign,ast.AnnAssign)):
    for t in (u.targets if isinstance(u,ast.Assign) else [u.target]):
     if isinstance(t,ast.Name) and t.id not in seen:names.append(t.id);seen.add(t.id)
 try:visit(ast.parse(txt).body,'')
 except (ValueError,SyntaxError):return []
 return names
cache={}
def features(txt):
 key=hashlib.sha1(txt.encode()).digest()
 if key not in cache:cache[key]=(Counter(tok(txt)),Counter(w for n in symbols(txt) for w in sorted(set(tok(n)))))
 return cache[key]
def make_bm(docs,k=1.2,scale=1):
 lengths=[max(1,scale*sum(c.values())) for c in docs];avg=sum(lengths)/len(docs)
 df=Counter(w for d in docs for w in d);idf={w:math.log(1+(len(docs)-df[w]+.5)/(df[w]+.5)) for w in df}
 def order(q):
  scores=[]
  for i,c in enumerate(docs):
   v=0.
   for w in set(q):
    f=c.get(w)
    if f:v+=idf[w]*(f*(k+1))/(f+k*(.25+.75*lengths[i]/avg))
   scores.append(v)
  return sorted(range(len(docs)),key=lambda i:-scores[i])
 return order,idf
def rank(q,src,m):
 ps=sorted(src);C,S=zip(*(features(src[p]) for p in ps))
 bm,idf=make_bm(C);r1=bm(q)
 path=[Counter({w:3 for w in tok(p)}) for p in ps];r2=make_bm(path,scale=3)[0](q)
 Q=set(q);r3=sorted(range(len(ps)),key=lambda i:-sum(S[i][w] for w in Q))
 prf=Counter()
 for j in r1[:5]:
  for w,count in C[j].items():
   if w not in Q:prf[w]+=idf[w]*count
 r4=bm(q+[w for w,n in prf.most_common(10)])
 fusion=Counter()
 for listing in [[ps[i] for i in r if no_test(ps[i])] for r in (r1,r2,r3,r4)]+[[p for p in m if no_test(p)]]:
  for pos,p in enumerate(listing,1):fusion[p]+=1/(60+pos)
 return [p for p,w in fusion.most_common(300)]
def run():
 R=read('cases.jl');X=read('graph.jl');existing=read('expand.jl') if Path('expand.jl').exists() else {}
 packets=Path(sys.argv[1])
 for i,x in X.items():
  if not x['short'] or i in existing:continue
  st=time.time();r=R[i];sha,seen,src=snapshot(r,True)
  assert sha==x['sha256']
  packet=json.load(gzip.open(packets/(i+'.json.gz')));assert packet['snapshot_id']==r['snapshot_id']
  q=tok(json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue'])
  new=rank(q,src,r['model']);mis=[j+1 for j,(a,b) in enumerate(zip(r['rank'],new)) if a!=b]
  test=calc(r,new,x['adj'])
  y=dict(iid=i,rank=new,first50_mismatch=mis,trial=test,frontier=test['old']['frontier']==r['frontier'],baseline=test['old']['imports']==r['extra'])
  print(i,len(src),'diffTop50',mis[:8],'frontier',test['old']['frontier'],r['frontier'],'extra',y['baseline'],round(time.time()-st,1),flush=True)
  with open('expand.jl','a') as f:f.write(json.dumps(y,sort_keys=True,separators=(',',':'))+'\n')
if __name__=='__main__':run()
