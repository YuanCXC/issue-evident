"""EV1. Label-free feasibility only, no project imports or evaluators."""
from pathlib import Path
import sys,ast,io,re,json,gzip,os,hashlib,tokenize,tarfile,concurrent.futures
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parent))
import io_ds as b
from io_ds import js,h
ALERT=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?)\b')
SKIP_NAME=re.compile(r'(?i)(authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious)')
META={'setup.py','pyproject.toml','setup.cfg','requirements.txt','PKG-INFO'}
PY=re.compile(r'(?i)\bpython(?:\s+version)?[\s:=\-]*([23]\.\d{1,2})(?:\.\d+)?\b')
OS=re.compile(r'(?i)\b(?:darwin|macos|os x|windows|win32|linux|ubuntu|debian|fedora|centos)\b')
CPU=re.compile(r'(?i)\b(?:x86_64|64bit|amd64|arm64|i[36]86|aarch64)\b')
PACKAGES='numpy scipy pandas matplotlib sympy scikit-learn sklearn pytest sphinx django astropy xarray seaborn pillow ipython cython setuptools'.split()
PKG=re.compile(r'(?i)\b('+'|'.join(PACKAGES)+r')(?:\s+version)?[\s:=\-]+v?(\d{1,3}\.\d{1,3}(?:\.\d{1,3})?)\b')
def osnorm(s):
 t=s.lower()
 return 'linux'if t in ('linux','ubuntu','debian','fedora','centos')else 'windows'if t in ('windows','win32')else'darwin'
def cpunorm(s):
 t=s.lower()
 return {'amd64':'x86_64','aarch64':'arm64'}.get(t,t)
def claims(text):
 p=set(PY.findall(text));o=set(map(osnorm,OS.findall(text)));a=set(map(cpunorm,CPU.findall(text)))
 m=defaultdict(set)
 for name,ver in PKG.findall(text):m[name.lower()].add(ver)
 return p,o,a,m
def envstats(text,metadata):
 # Syntactic support only, never an inference that the project was actually run on a platform.
 p,o,a,m=claims(text)
 meta='\n'.join(metadata).lower()
 pyclass=set(re.findall(r'programming language\s*::\s*python\s*::\s*([23]\.\d{1,2})\b',meta))
 pyrequires=bool(re.search(r'\b(?:python_requires|requires-python)\s*[:=]',meta))
 plat=' '.join(re.findall(r'operating system\s*::[^\n]{0,70}',meta))
 platforms={osnorm(t)for t in OS.findall(plat)}
 cpus={cpunorm(t)for t in CPU.findall(meta)}
 mentioned={k for k,v in m.items()if re.search(r'(?<![\w-])'+re.escape(k)+r'\s*(?:[<=>!~]|@)',meta)}
 # Also allow an unparsed constraint for the structural, favourable screen.
 any_meta=bool((p and (p&pyclass or pyrequires)) or o&platforms or a&cpus or mentioned)
 single_py=len(p)==1 and bool(p&pyclass)
 single_plat=len(o)==1 and bool(o&platforms)
 single_arch=len(a)==1 and '64bit'not in a and bool(a&cpus)
 return dict(any_core=int(bool(p or o or a)),py=int(bool(p)),platform=int(bool(o)),arch=int(bool(a)),package=int(bool(m)),
             any_explicit=int(bool(p or o or a or m)),py_unique=int(len(p)==1),platform_unique=int(len(o)==1),
             arch_unique=int(len(a)==1 and '64bit'not in a),py_classifier=int(single_py),os_classifier=int(single_plat),
             cpu_tag=int(single_arch),possible_pkg_constraint=int(bool(mentioned)),py_metadata_exists=int(pyrequires),
             widening_metadata=int(any_meta))
def kind(node):
 # Never use strings as commands. Gather only broad syntax hints; not a reachability result.
 atoms=[]
 for n in ast.walk(node):
  if isinstance(n,ast.Name):atoms.append(n.id)
  if isinstance(n,ast.Attribute):atoms.append(n.attr)
  if isinstance(n,ast.Constant)and type(n.value)is str and len(n.value)<80:atoms.append(n.value)
 x=' '.join(atoms).lower()
 return (
   int(bool(re.search(r'version|(?<!\w)py(?:thon)?_?[23](?:\d|_|$|\s)|major|minor|hexversion|py[23]k|nump[y]?version|numpy|npver|pypy|cpython',x))),
   int(bool(re.search(r'platform|(?<!\w)os\s+name\b|linux|win32|windows|darwin|macos|posix|mingw|cygwin|android|bsd|osx|(?<!\w)(?:nt|win|mac)\b',x))),
   int(bool(re.search(r'machine|arch|bitness|bits|arm|amd64|aarch64|64bit|x86|maxsize|maxint|byteorder',x))))
def structure(raw):
 text=raw.decode(tokenize.detect_encoding(io.BytesIO(raw).readline)[0])
 lines=text.replace('\r\n','\n').replace('\r','\n').split('\n')
 db=defaultdict(list);guards={};paths={}
 def visit(n,p,path,inner):
  if isinstance(n,b.FN):
   p=(*p,n.name);db[n.name].append(('.'.join(p),n));paths[n]=path if not inner else()
   inner=True
  elif isinstance(n,ast.ClassDef):p=(*p,n.name)
  if isinstance(n,ast.If)and not inner:
   t=len(guards);guards[t]=kind(n.test)
   for q in n.body:visit(q,p,path+((t,0),),inner)
   for q in n.orelse:visit(q,p,path+((t,1),),inner)
  else:
   for q in ast.iter_child_nodes(n):visit(q,p,path,inner)
 visit(ast.parse(text),(),(),False)
 return lines,db,guards,paths
def distinct(A,B):
 return bool(A and B and len(A|B)>=2)
def job(i):
 meta=b.CASES[i];assert meta['split']=='discovery'
 rel=b.P+i+'.json.gz';p=json.loads(gzip.decompress(b.blob(b.ROOT/rel,b.PINS[rel])))
 assert p['iid']==i and p['snapshot_id']==meta['snapshot_id']
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 row=dict(g=b.root_group(b.CASES,i),ct=Counter(),events=[])
 if ALERT.search(issue):
  row['ct']['blocked']=1;return row
 lib=p['library']+b.EXTRA[i];q=b.words(issue)
 n=len(p['bound']);keys,lids,by,_,rare=b.batches(lib,n,q);assert sorted(set(keys))==list(map(tuple,p['bound']))
 ct=row['ct'];ct.update(safe=1,keys=n)
 pair=b.Q[i]['no_missing']['swaps']
 tab=b.ORIG[i]['table'];reserved={lids[j]for j in tab}
 ct['dual']=int(len(pair)==2)
 if len(pair)==2:
  z=pair[1][0];lim=b.costs(b.render(lib[tab[z]],z));reserved.add(lids[pair[0][1]])
 fit={}
 def allowed(r):
  if r not in fit:
   fit[r]=len(pair)==2 and r not in reserved and b.legal(lib,by[r],z,lim,rare)is not None
  return fit[r]
 files=defaultdict(list)
 for r,k in enumerate(keys):
  if b.safe(k[0])and not SKIP_NAME.search(k[1]):files[k[0]].append(r)
  else:ct['filtered']+=1
 path=b.ARCH/(i+'.tgz');assert path.stat().st_size<80000000
 raw=b.check(path,meta['archive']);ct['archives']+=1
 seen=set();metadata=[];size=0
 refs=set();bound=set();related=set();under=set()
 with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as tf:
  for member in tf:
   root,_,f=member.name.partition('/')
   assert root==meta['repo'].split('/')[-1]+'-'+meta['commit']and '..'not in f.split('/') and not f.startswith('/')
   if f not in files and f not in META:continue
   if not member.isfile()or member.size>4000000:continue
   assert not member.issym()and not member.islnk()and f not in seen
   seen.add(f);size+=member.size;assert size<=180000000
   rawfile=tf.extractfile(member).read()
   if f in META:
    metadata.append(rawfile.decode('utf8','replace'));ct['metadata']+=1
   if f not in files:continue
   try:lines,db,guards,paths=structure(rawfile)
   except (SyntaxError,ValueError,LookupError,RecursionError,UnicodeError):
    ct['parse_skips']+=1;continue
   ct['files']+=1
   pairs=defaultdict(lambda:[set()for _ in range(4)])
   for r in files[f]:
    refs.add(r);qn=keys[r][1]
    for label,defn in db[qn.split('.')[-1]]:
     if label==qn or label.endswith('.'+qn):
      for j,s in paths[defn]:pairs[j][s].add(r)
    fn=b.bind(lines,db,keys[r],[lib[t]for t in by[r]])
    if fn is None:ct['unbound']+=1;continue
    bound.add(r)
    for j,s in paths[fn]:
     pairs[j][s+2].add(r)
     under.add(r)
     if any(guards[j]):related.add(r)
   for j,(a,bq,x,y) in sorted(pairs.items()):
    assert x<=a and y<=bq and not x&y
    u={r for r in a if allowed(r)};v={r for r in bq if allowed(r)}
    row['events'].append([*guards[j],len(a),len(bq),len(a&bq),len(x),len(y),len(x&u),len(y&v),int(distinct(a,bq)),int(distinct(u,v))])
 ct.update(scanned=len(refs),resolved=len(bound),guarded=len(under),guarded_fit=sum(allowed(r)for r in under),
           env_marker=len(related),marker_fit=sum(allowed(r)for r in related),missing=sum(len(files[f])for f in files.keys()-seen))
 assert ct['filtered']+len(refs)+ct['missing']<=n
 ct.update(envstats(issue,metadata))
 return row
def census(rows):
 assert len(rows)==177
 totals=Counter();events=Counter();issues=Counter();repos=defaultdict(set)
 for r in rows:
  c=r['ct'];totals.update(c)
  if c.get('blocked'):continue
  one=Counter()
  for a,o,t,left,right,both,u,v,x,y,loose,loosefit in r['events']:
   assert min(left,right)>=both and left>=u>=x>=0 and right>=v>=y>=0
   assert loose==int(bool(left and right and left+right-both>=2))
   assert not (x and y)or loosefit
   flags=dict(any=1,loose_pair=loose,loose_fit=loosefit,one_bound=int(bool(u+v)),one_fit=int(bool(x+y)),bound_pair=int(bool(u and v)),paired_fit=int(bool(x and y)))
   for key,z in flags.items():
    if not z:continue
    one[key]+=1
    if c.get('any_explicit'):one[key+'_explicit']+=1
    if c.get('widening_metadata'):one[key+'_coarse_meta']+=1
    if a or o or t:
     one[key+'_marker']+=1
     if c.get('any_explicit'):one[key+'_marker_explicit']+=1
     if c.get('widening_metadata'):one[key+'_marker_meta']+=1
     if a:one[key+'_ver']+=1
     if o:one[key+'_os']+=1
     if t:one[key+'_arch']+=1
  events.update(one)
  for k,z in one.items():
   if z:issues[k]+=1;repos[k].add(r['g'])
 return dict(rows=len(rows),total=totals,groups=events,cases=issues,projects={k:len(v)for k,v in repos.items()},
             broad_possible=issues['loose_fit']>=6 and len(repos['loose_fit'])>=2,
             bound_possible=issues['paired_fit']>=6 and len(repos['paired_fit'])>=2)
def main():
 for line in Path('method.sha256').read_text().splitlines():
  dig,f=line.split();b.check(Path(f),dig)
 ids=b.setup(sys.argv[1:]);assert len(ids)==177
 rows=[]
 with concurrent.futures.ProcessPoolExecutor(max_workers=3)as pp:
  for j,r in enumerate(pp.map(job,ids),1):
   rows.append(r);print(js(r),flush=True)
   if j%25==0:print('scanned',j,file=sys.stderr,flush=True)
 print(json.dumps(census(rows),sort_keys=True),file=sys.stderr,flush=True)
if __name__=='__main__':main()
