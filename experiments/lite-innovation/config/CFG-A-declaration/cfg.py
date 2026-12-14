"""CFG-A. Resolve explicitly declared static keys. No code execution."""
from source import *
canonical=re.compile(r'(?:--)?[A-Za-z_][A-Za-z0-9_.-]{2,80}')
cap=re.compile(r'[A-Z]+[A-Z_0-9]{2,60}')
config=re.compile(r'^(?:(?:[\w.-]+_)?settings?|(?:[\w.-]+_)?config|conf|defaults?|rcsetup)\.py$',re.I)
carriers={'config','cfg','conf','options','option','opts','args','settings','params','rcParams','configuration'}
option={'add_argument','add_option','addoption','addini','add_config_value','add_config','add_setting','add_variable','Option','option'}
fetch={'getoption','get_option','getini','get_config','get_config_value','getsetting','get_setting','getvalue'}
decl=re.compile(r'(?:add_?arg|add_?opt|addini|add_config|add_setting|add_variable|Option\(|\boption\(|register|add_directive|add_role|entry_points|console_scripts)')
handler=re.compile(r'^(?:register[\w_]*|add_directive|add_role)$')
sites=re.compile(r'(?<![\w-])((?:--)?[a-zA-Z_][a-zA-Z0-9_-]{2,80})(?:\.([A-Za-z_][\w-]+))?')
def name(n):
 return n.id if isinstance(n,ast.Name) else n.attr if isinstance(n,ast.Attribute) else ''
def string(n):
 return n.value if isinstance(n,ast.Constant) and type(n.value) is str and canonical.fullmatch(n.value) else ''
def entries(text):
 return [(a,'target',c) for a,b,c in re.findall(r"""(?m)^[ \t"']*([\w.-]{3,80})[\t "'=]+([\w.]+):([a-zA-Z_]\w+)[\t "',]*$""",text)]
def analyse(text,conf,py,package):
 D=set();R=set();T=set()
 if package:D.update(entries(text))
 if not py:return D,R,T
 tree=parse(text)
 if tree is None:return D,R,T
 if conf:
  for z in tree.body:
   if isinstance(z,(ast.Assign,ast.AnnAssign)):
    for t in z.targets if isinstance(z,ast.Assign) else [z.target]:
     if isinstance(t,ast.Name) and cap.fullmatch(t.id):D.add((t.id,'value',t.id))
 for n in ast.walk(tree):
  if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
   T.add(n.name)
   for d in n.decorator_list:
    if isinstance(d,ast.Call) and handler.match(name(d.func)) and d.args and (u:=string(d.args[0])):D.add((u,'target',n.name))
  elif isinstance(n,ast.Attribute) and isinstance(n.ctx,ast.Load) and name(n.value) in carriers:R.add(n.attr)
  elif isinstance(n,ast.Subscript) and isinstance(n.ctx,ast.Load) and name(n.value) in carriers and (u:=string(n.slice)):R.add(key(u))
  elif isinstance(n,ast.Call):
   a=name(n.func)
   if a in option:
    dest=next((string(t.value) for t in n.keywords if t.arg=='dest'),'')
    names=[u for v in n.args if (u:=string(v)) and (u.startswith('--') or v is n.args[0])]
    for u in names:D.add((u,'value',dest or key(u)))
   if handler.match(a) and len(n.args)>1 and (u:=string(n.args[0])) and (v:=name(n.args[1])):D.add((u,'target',v))
   if (a in fetch or (a=='get' and isinstance(n.func,ast.Attribute) and name(n.func.value) in carriers)) and n.args and (u:=string(n.args[0])):R.add(key(u))
   if a=='getattr' and len(n.args)>=2 and name(n.args[0]) in carriers and (u:=string(n.args[1])):R.add(key(u))
 return D,R,T
cache={}
def project(case,base,pkt):
 q=issue(case,pkt);qkeys=set()
 for u,v in sites.findall(q):
  qkeys.add(u)
  if v:qkeys.update((v,u+'.'+v))
 F=case['rank'];K=set(F);D=defaultdict(set);R={};T={};tokens={};tf={}
 for p,b in tree(case,base):
  file=p.rsplit('/',1)[-1];conf=bool(config.match(file));pkg=p in ('setup.cfg','setup.py','pyproject.toml')
  s=b.decode('utf8',errors='replace')
  if p not in K and not pkg and not conf and not decl.search(s):continue
  k=(hashlib.sha256(b).digest(),conf,pkg,p.endswith('.py'))
  if k not in cache:
   if len(cache)>12000:cache.clear()
   cache[k]=analyse(s,conf,k[-1],pkg)
  d,r,t=cache[k]
  for u,kind,dest in d:
   if u in qkeys:D[u,kind,dest].add(p)
  if p in K:
   R[p]=r;T[p]=t;tokens[p]=set(key(u) for u in words.findall(s))
   tf[p]=Counter(lex(s))
 Q={key(u) for u in qkeys}
 score=bm(q,[tf.get(p,Counter()) for p in F])
 def feature(p):
  site=R.get(p,set());symbols=T.get(p,set())
  full={u for u,k,t in D if t in (site if k=='value' else symbols)}
  return [len(full),len(site & Q),sum(p in files for files in D.values()),len(Q & tokens.get(p,set())),len(site & {key(u) for u,k,t in D})]
 z=[feature(p) for p in F];chosen=[max(range(len(F)),key=lambda j:(z[j][a],score[j],-j)) for a in range(5)]
 return dict(n=len(F),pkg=len(D),alias=sum(key(u)!=t for u,k,t in D),cli=sum(u.startswith('--') for u,k,t in D),reg=sum(k=='target' for u,k,t in D),active=any(f[0] for f in z),arms=chosen,bm=max(range(len(F)),key=lambda j:score[j]),evidence=z)
def main():
 b,p=map(Path,sys.argv[1:3]);phase=sys.argv[3];records={};c=Counter()
 for j,r in enumerate(data(b,phase)):
  v=project(r,b,p);records[r['iid']]=v
  c['total']+=1
  for a in ('pkg','alias','cli','reg','active'):c[a]+=bool(v[a])
  for k in range(1,5):c['different'+str(k)]+=v['active'] and v['arms'][k]!=v['arms'][0]
  if j%20==0:print(j,dict(c),flush=True)
 print(dict(c));write(phase+'-cfg.local',records)
if __name__=='__main__':main()
