"""PH1: bounded source-history feasibility check; static, offline, no target loading.
Use Python 3.12 with assertions enabled and the previously verified tokenizers 0.22.1.
The old snapshots are not distributed. See README.md.
"""
from pathlib import Path
import hashlib, json, gzip, re, sys, subprocess, os, random
from collections import Counter, defaultdict
assert __debug__
R=Path('../retrieval')
A=Path('cache')
PIN='e136f62d289b4b92af3a233667f77d8f6e83e987'
sha=lambda b:hashlib.sha256(b).hexdigest()
md=json.loads((R/'git-tree.json').read_bytes());assert md['sha']==PIN and md['truncated']==False
TREE={r['path']:r['sha'] for r in md['tree'] if r['type']=='blob'}
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def checked(f):
 data=f.read_bytes()
 assert TREE[str(f.relative_to(A))]==blob(data),f
 return data
BASE=A/'runs/s3-function-locator'
P214=BASE/'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
P200=BASE/'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P194=BASE/'194-s3-behavior-evidence-planning/20261206-bound-verified/packets'
P168=BASE/'168-s3-string-ids/20261203T143256-pilot/interface.json'
P220=BASE/'220-branch-exchange/20261213-corrected/rows.jsonl'
def kh(i):return sha(('AH|'+i).encode())
def pick():
 assert sha(Path('snapshots.json').read_bytes())=='c7aed872ffc810f71b1ccbb8ad4a1a89d838fe011fc6dfd617a949f40171fade'
 scope=set(json.loads(Path('scope_ah.json').read_bytes()))
 roots=json.loads(Path('snapshots.json').read_bytes());assert len(scope)==177 and set(roots)==scope
 assert sha(Path('scope_ah.json').read_bytes())=='60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7'
 chosen={}
 for repo in ('sympy__sympy','matplotlib__matplotlib','scikit-learn__scikit-learn','pydata__xarray','astropy__astropy'):
  ids=sorted((kh(f.name[:-8]),f.name[:-8]) for f in P194.glob(repo+'-*.json.gz') if kh(f.name[:-8]) in scope)
  for h,i in ids[:2]:chosen[i]=(repo.replace('__','/'),*roots[h])
 assert len(chosen)==10
 return chosen
chosen=pick()
def selected(f):
 rows={}
 for line in checked(f).splitlines():
  iid=re.search(rb'"iid"\s*:\s*"([a-zA-Z0-9_\-]+)"',line)
  if iid and iid[1].decode() in chosen:
   i=iid[1].decode();assert i not in rows
   rows[i]=line.decode()
 assert rows.keys()==chosen.keys()
 return rows
def field(line,key):
 m=re.search(r'"'+key+r'"\s*:\s*',line);assert m,key
 return json.JSONDecoder().raw_decode(line[m.end():])[0]
def compact(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def rows(card):
 return [(int(m[1]),m[2]) for ln in card['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',ln))]
def render(card,n):
 k=card['key'];r=rows(card)
 return dict(id='LOC_'+chr(ord('A')+n),path=k[0],qname=k[1],lines=[a for a,b in r],source='\n'.join(b for a,b in r))
assert sha((A/'tokenizer.json').read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
if os.environ.get('PH1_USE_LOCAL_DEPS')=='1':sys.path.insert(0,'cache/deps')
from tokenizers import Tokenizer
tok=Tokenizer.from_file(str(A/'tokenizer.json'))
def cost(s):return len(tok.encode(s,add_special_tokens=False).ids)
inter=json.loads(checked(P168))
header='<|im_start|>system\n'+inter['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
ending='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
def meter(i,issue,lib,table):
 cards=[render(lib[j],n) for n,j in enumerate(table)]
 random.Random('198-source-final-'+i).shuffle(cards)
 s=inter['instruction']+compact(dict(issue=issue,candidates=cards))
 return sha(s.encode()),cost(header+s+ending)
def sizes(card,n):
 c=render(card,n)
 return len(c['lines']),cost(c['source']),cost(compact(c))
def ok(v,cap):return all(a<=b for a,b in zip(v,cap))
D=selected(P214);AD=selected(P200);K=selected(P220)
def packet(i):
 repo,root,snap,_=chosen[i];assert re.fullmatch('[a-f0-9]{40}',root)
 p=json.loads(gzip.decompress(checked(P194/(i+'.json.gz'))))
 assert p['iid']==i and p['snapshot_id']==snap
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 arm=D[i].split('"arms"',1)[1].split('"D"',1)[1]
 table=field(arm,'table');t=field(arm,'estimate');h=field(arm,'sha256')
 facts=field(D[i],'facts')
 B=len(p['bound']);lib=p['library']+field(AD[i],'extra')
 keys=[tuple(x['key']) for x in lib];base=[keys[j] for j in table]
 assert [list(k) for k in base]==field(K[i],'keys') and len(set(base))==len(table)
 assert B==len(set(keys[:B])) and set(keys[:B])==set(map(tuple,p['bound']))
 assert meter(i,issue,lib,table)==(h,t)
 def locked(n):
  j=table[n];k=base[n]
  return n<len(p['fallback']) or j in p['fallback'] or str(j) in facts or bool(re.search(r'(?<!\w)'+re.escape(k[1].rsplit('.',1)[-1])+r'(?!\w)',issue))
 seats=[n for n in range(len(table)) if not locked(n)]
 seat=max(seats,key=lambda n:(*sizes(lib[table[n]],n),n),default=None)
 pool=defaultdict(list)
 cap=None
 if seat is not None:
  cap=sizes(lib[table[seat]],seat)
  for j,(file,qname) in enumerate(keys[:B]):
   if (file,qname) not in base and ok(sizes(lib[j],seat),cap):pool[file].append(j)
 return dict(i=i,repo=repo,root=root,issue=issue,lib=lib,table=table,cap=cap,t=t,h=h,seat=seat,pool=pool,keys=keys,base=base,B=B)
ALLOW=(
 'sympy/vector/','sympy/matrices/','sympy/geometry/','sympy/printing/','sympy/functions/','sympy/calculus/','sympy/tensor/','sympy/integrals/','sympy/concrete/','sympy/solvers/','sympy/simplify/','sympy/core/','sympy/series/','sympy/sets/','sympy/combinatorics/','sympy/polys/','sympy/stats/','sympy/assumptions/',
 'lib/matplotlib/','lib/mpl_toolkits/','sklearn/metrics/','sklearn/inspection/','sklearn/linear_model/','sklearn/model_selection/','sklearn/pipeline.py','sklearn/utils/_set_output.py','sklearn/utils/_array_api.py',
 'xarray/core/','xarray/plot/','xarray/coding/','xarray/conventions.py','xarray/convert.py',
 'astropy/modeling/','astropy/coordinates/','astropy/units/','astropy/time/','astropy/wcs/','astropy/table/','astropy/convolution/','astropy/visualization/','astropy/nddata/','astropy/stats/','astropy/cosmology/','astropy/timeseries/','astropy/uncertainty/','astropy/constants/','astropy/io/fits/')
DENY=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets?|credentials|advisories|tests?|testing|testutil|examples?|vendor|third_party|extern(?:al)?|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?|backends?|scripts?|sphinxext|setup|setup_package|conftest|codegen|crypto|parsing|rubi|contrib|data|utils/xml|file|streaming|_tiled_compression)(?:/|[.\-_]|$)')
DENYT=re.compile(r'(?i)\b(?:safe(?:ty)?|unsafe|secur\w*|csrf|auth\w*|permissions?|passwords?|tokens?|credentials?|secrets?|advisory|malware|CVE|vulnerab\w*|exploit\w*|bypass\w*|inject\w*|denial|XSS|SSRF|RCE|XXE|DoS|attack\w*|arbitrary|overflow\w*|corrupt\w*|traversal|remote|sandbox\w*|GHSA|pickle|dependabot|requirements|dependencies|back[ -]?port\w*|revert\w*|cherry[ -]?pick\w*|forward[ -]?port\w*)\b')
def safe(path):
 return path.startswith(ALLOW) and re.fullmatch(r'[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*\.py',path) and not DENY.search(path) and not path.endswith('_test.py')
def git(d,*args):
 return subprocess.check_output(['git','--no-lazy-fetch','-c','protocol.allow=never','-c','core.hooksPath=/dev/null','-c','credential.helper=',*args],cwd=d,
   env=dict(PATH=os.environ['PATH'],LC_ALL='C',GIT_TERMINAL_PROMPT='0',GIT_NO_LAZY_FETCH='1',GIT_NO_REPLACE_OBJECTS='1',GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null'),timeout=15,stderr=subprocess.DEVNULL)
def ids(d,root):
 raw=git(d,'log','--first-parent','--no-patch','--format=%H%x09%at%x09%ct%x09%P','--max-count=66',root)
 rows=[ln.split('\t') for ln in raw.decode('ascii').splitlines()]
 if len(rows)!=66:return None
 assert rows[0][0]==root and all(r[3].split()[0]==s[0] for r,s in zip(rows,rows[1:]))
 return rows
def title(d,h):
 return git(d,'log','--no-walk','--no-patch','--format=%s',h).decode('utf-8','replace').strip()
def prior(r,cut):
 return max(int(r[1]),int(r[2]))<cut
def tip(d,h):
 a=git(d,'log','--no-walk','--no-patch','--format=%H%x09%at%x09%ct%x09%P',h).decode('ascii').strip('\n').split('\t')
 assert a[0]==h
 return a
def objects(d,r,paths):
 obj={}
 for item in git(d,'ls-tree','--full-tree','-r','-z',r,'--',*paths).split(b'\x00'):
  if not item:continue
  desc,key=item.decode().split('\t',1)
  mode,kind,h=desc.split()
  if mode in ('100644','100755') and kind=='blob' and key in paths:obj[key]=h
 return obj
def eventset(p):
 counts=Counter()
 if p['seat'] is None:return {},Counter(protected_case=1)
 paths=sorted(f for f in p['pool'] if safe(f));counts.update(paths=len(paths),candidates=sum(len(p['pool'][k]) for k in paths))
 if not paths:return {},counts
 root=p['root'];repo=p['repo'];m=R/'evolution/meta';s=None
 for d in sorted(m.glob(repo.replace('/','-')+'-*.git')):
  try:s=ids(d,root)
  except subprocess.CalledProcessError:continue
  if s is not None:break
 assert s;counts['chains']=1;counts['links']=len(s)-1;cut=min(map(int,s[0][1:3]))
 now=objects(d,root,paths);assert set(now)==set(paths)
 before=objects(d,s[1][0],paths)
 live={f for f in paths if now.get(f)==before.get(f)}
 out={};seen=set();nums=set(i.split('-')[-1] for i in chosen);seen_tips=set()
 for j in range(1,65):
  c=s[j];par=s[j+1];h=c[0];a=par[0]
  left=objects(d,a,paths);touched=sorted(f for f in live if left.get(f)!=before.get(f) and f in left)
  live={f for f in live if left.get(f)==before.get(f)}
  before=left
  if not touched:continue
  counts['prechange_paths']+=len(touched)
  if not prior(c,cut) or not prior(par,cut) or int(par[2])>=int(c[2]):continue
  ps=c[3].split();assert ps[0]==a
  if len(ps) not in (1,2):continue
  t=ps[-1] if len(ps)==2 else h
  if len(ps)==2:
   v=tip(d,t);tb=v[3].split()
   if not prior(v,cut) or len(tb)!=1:continue
   tail=tip(d,tb[0])
   if not prior(tail,cut):continue
   x=objects(d,t,touched);y=objects(d,tb[0],touched)
   touched=[f for f in touched if x.get(f)==now[f] and y.get(f)==left[f]]
  if not touched:continue
  counts['verified_paths']+=len(touched)
  topic=title(d,t);text=topic+' '+title(d,a)+(' '+title(d,h) if h!=t else '')
  if DENYT.search(text):continue
  references=set(re.findall(r'(?i)(?:#|gh[- :]+|pr[- :]+)([0-9]{2,})',topic+' '+title(d,h)))
  sig=' '.join(topic.lower().split())
  if not sig or sig in seen or references&nums or any(re.search(rf'(?<!\d){i.split("-")[-1]}(?!\d)',text) for i in chosen) or t in seen_tips:continue
  seen.add(sig);nums.update(references);seen_tips.add(t)
  for f in touched:
   assert f not in out and now[f]!=left[f]
   out[f]=dict(idx=j,before=a,after=h,old=left[f],new=now[f],topic=topic,merge=(len(ps)==2))
 counts['usable_paths']=len(out)
 counts['possible_ids']=sum(len(p['pool'][f]) for f in out)
 return out,counts
import math, keyword
STOP=set(keyword.kwlist)|set("self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following additions changed change add added adding fix fixes fixed make changes improve wrong please bug remove based possible want ensure cases include output instead because returns work from numpy astropy matplotlib sympy xarray sklearn installed".split())
def words(s):
 s=re.sub(r'([a-z])([A-Z])',r'\1 \2',s)
 return {t for t in re.findall(r'[a-z][a-z0-9]{2,64}',s.lower()) if t not in STOP}
def route(p,ev):
 Q=words(p['issue'])
 cp=Counter(t for f,e in ev.items() for t in (words(f)|words(e['topic'])))
 def w(u):return round(sum(math.log((len(ev)+1)/(cp[t]+0.5)) for t in sorted(Q&u))*1e6)
 score={f:(w(words(f)|words(e['topic'])),w(words(e['topic'])),w(words(f))) for f,e in ev.items()}
 choose=sorted(ev,key=lambda f:(-score[f][0],-score[f][1],-len(p['pool'][f]),ev[f]['idx'],min(p['pool'][f]),f))[:2]
 return {f:{**ev[f],'meta':score[f]} for f in choose}
import tarfile
def current(i,plan):
 if not plan:return {}
 _,root,_,expected=chosen[i]
 arc=R/'downstream'/(i+'.tgz');assert sha(arc.read_bytes())==expected
 data={}
 with tarfile.open(arc,'r:gz') as z:
  for m in z:
   r,_,f=m.name.partition('/')
   if f not in plan:continue
   assert safe(f) and r.endswith('-'+root) and m.isfile() and m.size<=360000 and f not in data
   b=z.extractfile(m).read()
   assert blob(b)==plan[f]['new']
   data[f]=b
   if data.keys()==plan.keys():break
 assert data.keys()==plan.keys()
 return data
import ast, base64, io, warnings, tokenize, copy
warnings.filterwarnings('ignore',category=SyntaxWarning)
warnings.filterwarnings('ignore',category=DeprecationWarning)
FN=(ast.FunctionDef,ast.AsyncFunctionDef)
def names(q):
 return {t for t in re.findall(r'[A-Za-z_]\w*',q,re.ASCII) if len(t.strip('_'))>=3 and t.lower().strip('_') not in STOP}
def funcdb(tree):
 index=defaultdict(list);aliases=defaultdict(set);bindings=Counter()
 def walk(node,path=()):
  current=path
  if isinstance(node,(*FN,ast.ClassDef)):
   current=path+(node.name,)
   bindings[current]+=1
   if isinstance(node,FN):index[current].append(node)
  elif isinstance(node,ast.Name) and isinstance(node.ctx,(ast.Store,ast.Del)):bindings[path+(node.id,)]+=1
  elif isinstance(node,ast.alias):bindings[path+((node.asname or node.name.split('.')[0]),)]+=1
  for c in ast.iter_child_nodes(node):walk(c,current)
 walk(tree)
 def bind(node,path=()):
  for c in node.body:
   if isinstance(c,ast.ClassDef):bind(c,path+(c.name,))
   if not (isinstance(c,ast.Assign) and len(c.targets)==1 and isinstance(c.targets[0],ast.Name) and isinstance(c.value,ast.Name)):continue
   a=path+(c.targets[0].id,);b=path+(c.value.id,)
   if bindings[a]==bindings[b]==1 and len(index.get(b,[]))==1 and index[b][0].lineno<c.lineno:
    aliases[b].add(a[-1])
 bind(tree)
 return {k:v[0] for k,v in index.items() if len(v)==1 and bindings[k]==1},aliases,set(index)
def nd(fn):
 f=copy.deepcopy(fn)
 if f.body and isinstance(f.body[0],ast.Expr) and isinstance(f.body[0].value,ast.Constant) and isinstance(f.body[0].value.value,str):f.body=f.body[1:]
 return f
def normalized(fn):
 u=nd(fn);u.name='_'
 return sha(ast.dump(u,include_attributes=False).encode())
def parse(b):
 assert len(b)<360000
 enc=tokenize.detect_encoding(io.BytesIO(b).readline)[0]
 text=b.decode(enc)
 return text.splitlines(),funcdb(ast.parse(text))
def match(old,new):
 a,aa,ak=old;b,ba,bk=new
 oldsig=defaultdict(list);newsig=defaultdict(list)
 for k,n in a.items():oldsig[(k[:-1],normalized(n))].append(k)
 for k,n in b.items():newsig[(k[:-1],normalized(n))].append(k)
 m={k:k for k in a.keys()&b.keys()}
 for g,L in newsig.items():
  if len(L)==1 and L[0] not in ak and len(oldsig[g])==1 and oldsig[g][0] not in bk:
   m[L[0]]=oldsig[g][0]
 return m
def features(fn,alias):
 f=nd(fn);out=set()
 def emit(role,text):
  out.update((role,t) for t in names(text))
  out.update((role+'-piece',t) for t in words(text))
 emit('name',f.name)
 for v in alias:emit('alias',v)
 def visit(n,role):
  if isinstance(n,(*FN,ast.ClassDef,ast.Lambda)):return
  if isinstance(n,ast.arg):emit(role+'-param',n.arg)
  if isinstance(n,ast.Name):emit(role+'-name',n.id)
  if isinstance(n,ast.Attribute):emit(role+'-attr',n.attr)
  if isinstance(n,ast.keyword) and n.arg:emit(role+'-kw',n.arg)
  if isinstance(n,ast.Constant) and isinstance(n.value,str) and 0<len(n.value)<=80:emit(role+'-lit',n.value)
  for key,v in ast.iter_fields(n):
   if isinstance(n,(ast.If,ast.While,ast.IfExp,ast.Assert)) and key=='test':r='guard'
   elif isinstance(n,(ast.Return,ast.Yield,ast.YieldFrom)):r='return'
   elif isinstance(n,ast.Raise):r='raise'
   elif isinstance(n,ast.Call) and key=='func':r=role+'-call'
   elif isinstance(n,ast.arguments) and key in ('defaults','kw_defaults'):r='default'
   else:r=role
   if isinstance(v,ast.AST):visit(v,r)
   if isinstance(v,list):
    for q in v:
     if isinstance(q,ast.AST):visit(q,r)
 visit(f.args,'arg')
 for stmt in f.body:visit(stmt,'stmt')
 return out
def fits_prompt(p,j):
 t=p['table'].copy();n=p['seat'];t[n]=j
 assert len(set(p['keys'][z] for z in t))==len(t) and ok(sizes(p['lib'][j],n),p['cap'])
 return meter(p['i'],p['issue'],p['lib'],t)[1]<=p['t']
def overlaps(text,Q):
 return len((names(text)|words(text))&Q)
def analyze(p,plan,src,old):
 d=Counter(n_files=len(plan),n_old_bytes=sum(len(x) for x in old.values()))
 scores={};groups=defaultdict(set)
 Q=words(p['issue'])|names(p['issue'])
 for f,e in plan.items():
  assert f in old and blob(old[f])==e['old'] and e['new']==blob(src[f]) and e['new']!=e['old']
  L,o=parse(old[f]);V,n=parse(src[f]);m=match(o,n)
  d['exact_merge_pairs' if e['merge'] else 'exact_single_pairs']+=1
  d['all_linked']+=len(m);d['all_renamed']+=sum(k!=u for k,u in m.items())
  for j in p['pool'][f]:
   d['preliminary']+=1
   key=tuple(p['keys'][j][1].split('.'))
   if key not in n[0]:d['no_unique_identity']+=1;continue
   fn=n[0][key];c=p['lib'][j];r=rows(c)
   if not r or not all(fn.lineno<=ln<=fn.end_lineno and V[ln-1]==line for ln,line in r):d['binding_fail']+=1;continue
   if not fits_prompt(p,j):d['full_cap_fail']+=1;continue
   d['eligible']+=1
   current_text='\n'.join(V[fn.lineno-1:fn.end_lineno]);visible='\n'.join(line for _,line in r)+' '+'.'.join(key)
   change=set();histlex=0;ren=0;al=0;has=False
   if key in m:
    d['linked']+=1;pk=m[key];prev=o[0][pk]
    prior_text='\n'.join(L[prev.lineno-1:prev.end_lineno])
    d['historical_text_changed']+=int(prior_text!=current_text)
    al=int(o[1][pk]!=n[1][key]);ren=int(pk!=key);d['renamed']+=ren;d['alias_delta']+=al
    a=features(prev,o[1][pk]);b=features(fn,n[1][key])
    has=ast.dump(nd(prev),include_attributes=False)!=ast.dump(nd(fn),include_attributes=False)
    d['ast_delta']+=int(has)
    d['signature_delta']+=int(a!=b)
    change={t for role,t in a^b if t in Q}
    d['signal']+=int(bool(change));d['old_only_signal']+=int(bool({t for role,t in a if t in Q}-{t for role,t in b}))
    d['new_only_signal']+=int(bool({t for role,t in b if t in Q}-{t for role,t in a}))
    d['lex_delta']+=int(bool(((names(prior_text)|words(prior_text))^(names(current_text)|words(current_text)))&Q))
    d['body_changed_and_query_anywhere']+=int(has and bool((names(prior_text)|words(prior_text)|names(current_text)|words(current_text))&Q))
    histlex=overlaps(prior_text,Q)
   else:d['unlinked']+=1
   groups[f].update(change)
   scores[j]=dict(full=len(change),meta=e['meta'][0],title=e['meta'][1],filename=e['meta'][2],recency=-e['idx'],visible=overlaps(visible,Q),lexical=overlaps(current_text,Q),prev=histlex,edited=int(has or al or ren),order=-j)
 for j,v in scores.items():v['minus']=len(groups[p['keys'][j][0]])
 def choice(arm):
  def key(j):
   s=scores[j]
   if arm in ('lexical','visible','prev','order'):return (s[arm],-j)
   return (s[arm],s['meta'],s['recency'],s['visible'],-j)
  return max(scores,key=key)
 picks={}
 if d['signal']>0:picks={arm:choice(arm) for arm in next(iter(scores.values()))}
 d['activation']=int(bool(picks))
 return d,{arm:int(v!=picks['full']) for arm,v in picks.items()},sha(compact([scores,picks]).encode())
def blind_input(expected):
 import termios
 oldtty=termios.tcgetattr(sys.stdin)
 flags=oldtty.copy();flags[3]&=~(termios.ECHO|termios.ECHONL|termios.ICANON)
 termios.tcsetattr(sys.stdin,termios.TCSANOW,flags)
 try:
  print('ready',len(expected),flush=True)
  data={}
  for h in expected:
   chunks=[]
   while True:
    line=sys.stdin.readline()
    if not line:raise IOError('incomplete input')
    if line.strip()=='.':break
    chunks.append(line.strip());assert len(chunks)<400
   b=base64.b64decode(''.join(chunks),validate=True)
   assert blob(b)==h and len(b)<360000
   data[h]=b
  return data
 finally:
  termios.tcsetattr(sys.stdin,termios.TCSANOW,oldtty)
def prepare():
 records=[];allowed=[];totals=Counter()
 for i in chosen:
  p=packet(i);ev,c=eventset(p);totals.update(c)
  plan={f:e for f,e in route(p,ev).items() if not re.search(r'(?i)pre[ -]?commit|\[bot\]|bot\b',e['topic'])}
  src=current(i,plan);allowed.extend(e['old'] for e in plan.values())
  records.append((i,p,c,plan,src))
 assert len(allowed)==12
 return records,allowed,totals
def calculate(records,old,totals):
 out=[];agg=Counter();dis=Counter()
 for i,p,c,plan,src in records:
  A={f:old[e['old']] for f,e in plan.items()}
  d,x,h=analyze(p,plan,src,A);agg.update(d);dis.update(x)
  out.append(dict(row=kh(i)[:12],meta=c,probe=d,different=x,digest=h))
 print(json.dumps(dict(meta=totals,probe=agg,different=dis,rows=out),sort_keys=True))
def hcompare(records):
 data={}
 for d in ('evolution','integration','translation','filter-audit'):
  v={};b=(R/d/'decisions.jl').read_bytes()
  assert sha(b)==json.loads((R/d/'sealed.json').read_bytes())['digest']
  for line in b.splitlines():
   m=re.search(rb'"iid"\s*:\s*"([a-zA-Z0-9_\-]+)"',line);assert m
   if m[1].decode() not in chosen:continue
   r=json.loads(line)
   if d=='filter-audit':r={'iid':r['iid'],'H7':dict(n=int(r['active']),arms=r['arms'])}
   v[r['iid']]={k:y for k,y in r.items() if re.fullmatch('H[1-7]',k)}
  assert v.keys()==chosen.keys();data[d]=v
 collect=[];freq=Counter();hits=Counter();rows=0
 for i,p,c,plan,src in records:
  hs={k:x for v in data.values() for k,x in v[i].items()};assert len(hs)==7
  active={k:v['n'] for k,v in hs.items()};freq.update(active)
  both={k:len(set(v['arms']['full'])&set(plan)) for k,v in hs.items()};hits.update(both)
  rows+=int(any(active.values()))
  collect.append(dict(row=kh(i)[:12],PH1_files=len(plan),H_active=active,H_file_intersection=both))
 return dict(rows=collect,H_active=freq,H_file_intersection=hits,any_H=rows)
def attest(records):
 out=[]
 for i,p,c,plan,src in records:
  rows=[]
  for f,e in plan.items():
   rows.append([f,e['idx'],e['before'],e['after'],e['old'],e['new'],e['merge'],e['meta'],sha(src[f])])
  out.append([kh(i),p['h'],p['t'],p['seat'],p['cap'],p['root'],rows])
 return dict(rows=len(out),selected=sum(len(z[-1]) for z in out),sha256=sha(compact(out).encode()))
if __name__=='__main__':
 if len(sys.argv)<2:raise SystemExit('action: attest, context, locate, blobs DIR or stdin')
 records,allow,totals=prepare()
 if sys.argv[1]=='attest':print(json.dumps(attest(records),sort_keys=True))
 elif sys.argv[1]=='context':print(json.dumps(hcompare(records),sort_keys=True))
 elif sys.argv[1]=='locate':
  for _,p,_,plan,_ in records:
   for f,e in plan.items():print(json.dumps(dict(repo=p['repo'],ref=e['before'],path=f,blob=e['old']),sort_keys=True))
 elif sys.argv[1]=='blobs':
  bdir=Path(sys.argv[2])
  assert all((bdir/h).is_file() and (bdir/h).stat().st_size<360000 for h in allow)
  calculate(records,{h:(bdir/h).read_bytes() for h in allow},totals)
 elif sys.argv[1]=='stdin':calculate(records,blind_input(allow),totals)
 else:raise SystemExit('unknown action')
