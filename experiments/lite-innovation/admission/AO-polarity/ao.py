"""AO same-line polarity, conditional on exact original evidence. No scoring."""
from static_source import *
def literal(z):
 if isinstance(z,ast.Constant) and (z.value is None or type(z.value) in (bool,str,int,float,bytes)):
  return ('lit',type(z.value).__name__,repr(z.value))
def atom(z):
 if (q:=literal(z)):return q
 if isinstance(z,ast.Name):return ('name',z.id)
 if isinstance(z,ast.Attribute) and (root:=atom(z.value)) and root[0]=='name':return (*root,z.attr)
def polarity(what,z):
 sign=1
 if isinstance(z,ast.UnaryOp) and isinstance(z.op,ast.Not):sign=-1;z=z.operand
 if isinstance(z,ast.Compare):
  pairs={ast.Eq:('eq',1),ast.NotEq:('eq',-1),ast.Is:('is',1),ast.IsNot:('is',-1),ast.In:('in',1),ast.NotIn:('in',-1)}
  if len(z.ops)!=1 or type(z.ops[0]) not in pairs:return
  fam,s=pairs[type(z.ops[0])];left,right=atom(z.left),atom(z.comparators[0])
  if left and right:return (what,fam,left,right),sign*s
 elif isinstance(z,(ast.Name,ast.Attribute)) and (a:=atom(z)):return (what,'truth',a),sign
def single(line,allow_return):
 s=line.strip()
 try:
  if (q:=re.fullmatch(r'(if|while)\s+(.+):',s)):
   w=q[1];z=ast.parse(q[2].strip(),mode='eval').body
  elif s.startswith('assert ') or (allow_return and s.startswith('return ')):
   q=ast.parse(s).body
   if len(q)!=1:return
   if isinstance(q[0],ast.Assert) and q[0].msg is None:w='assert';z=q[0].test
   elif isinstance(q[0],ast.Return) and allow_return and (v:=literal(q[0].value)):
    return ('R',v,None,ast.dump(q[0].value),{('literal',str(q[0].value.value))})
   else:return
  else:return
 except (SyntaxError,ValueError,RecursionError):return
 role=polarity(w,z)
 if not role:return
 terms=set()
 for a in ast.walk(z):
  if isinstance(a,ast.Name):terms.add(('symbol',a.id))
  elif isinstance(a,ast.Attribute):
   terms.add(('symbol',a.attr));terms.add(('symbol','.'.join(atom(a)[1:])))
  elif literal(a):terms.add(('literal',str(a.value)))
 return ('P',role[0],role[1],ast.dump(z),terms)
def issue(text):
 tests=defaultdict(set);marked=[];o=None
 for idx,x in enumerate(v.strip() for v in text.splitlines() if v.strip()):
  s=re.sub(r'^>>>\s+','',x)
  got=single(s,False)
  if got:tests[got[1]].add(got[2])
  m=re.fullmatch(r'(expected|actual|observed|got)(?:\s+(?:output|result))?\s*:\s*(.+)',s,re.I)
  if m:
   try:v=literal(ast.parse(m[2].strip(),mode='eval').body)
   except (SyntaxError,ValueError,RecursionError):v=None
   marked.append((idx,-1 if m[1].lower()=='expected' else 1,v))
 if len(marked)==2:
  (a,i,v),(b,j,w)=marked
  if b==a+1 and i!=j and v and w and v[1]==w[1] and v!=w:o={v:i,w:j}
 return tests,o
def certified_statements(fn):
 d=set()
 def visit(z):
  if isinstance(z,(*F,ast.ClassDef,ast.Lambda)):return
  if isinstance(z,(ast.If,ast.While,ast.Assert,ast.Return)):
   if isinstance(z,ast.Return):v=z.value;k='return'
   else:v=z.test;k=type(z).__name__.lower()
   if v is not None and z.lineno==v.lineno==v.end_lineno:
    if not isinstance(z,(ast.Assert,ast.Return)) or z.end_lineno==z.lineno:
     d.add((z.lineno,k,ast.dump(v)))
  for child in ast.iter_child_nodes(z):visit(child)
 for st in fn.body:visit(st)
 return d
def sources(p,i,all_cards):
 req=defaultdict(list)
 for j in all_cards:
  fp=p['keys'][j][0]
  if safe(fp):req[fp].append(j)
 db={}
 for path,b in files(i,p,set(req)):
  try:
   s=b.decode('utf-8')
   if any(x in s for x in ('\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029')):continue
   tree=all_functions(s);body=s.splitlines()
  except (SyntaxError,ValueError,RecursionError,UnicodeError):continue
  for j in req[path]:
   c=lines(p['lib'][j]);q=p['keys'][j][1]
   if not c or not all(0<l<=len(body) and body[l-1]==s for l,s in c):continue
   fs=[fn for fn in tree.get(q,[]) if all(fn.lineno<=l<=fn.end_lineno for l,_ in c)]
   if len(fs)==1:db[j]=certified_statements(fs[0])
 return db
def role(g,tests,o):
 typ,key,sign,_,_=g
 if typ=='P':
  z=tests.get(key,set())
  if len(z)==1:return sign*next(iter(z))
 elif o:return o.get(key)
def records(p,ref):
 obs=set(tuple(u) for u in ref['observations']);per=defaultdict(lambda:defaultdict(set))
 for name,vals in ref['facts'].items():
  j=int(name);vis={n for n,s in lines(p['lib'][j])}
  for item in vals:
   f=tuple(item['fact']);assert f in obs and set(item['lines'])<=vis
   if f[0] in ('symbol','literal') and len(f)==2:per[j][f].update(item['lines'])
 return per
def examine(p,ref,i):
 tests,o=issue(p['issue']);per=records(p,ref)
 exact=sources(p,i,per);old=set(p['base']);first={}
 for j0 in sorted(int(k) for k in p['facts']):first.setdefault(p['keys'][j0],j0)
 cnt=Counter(cards=len(p['facts']),records=sum(len(t) for t in p['facts'].values()),
             issue_P_keys=len(tests),issue_R_pair=int(bool(o)),selected_source_cards=len(per),source_confirmed=len(exact))
 for j,facts in sorted(per.items()):
  out=p['keys'][j] not in old
  def bump(k,a=1):
   cnt[k]+=a
   if out:cnt['outside_'+k]+=a
  bump('cards_with_facts');bump('facts_distinct',len(facts))
  if j in exact:bump('certified')
  by=dict(lines(p['lib'][j]));active=set()
  for f,ls in facts.items():
   signs=defaultdict(set)
   for l in ls:
    g=single(by[l],True)
    if not g:continue
    tp,ident,sign,dump,terms=g
    if f not in terms:continue
    bump(tp+'_loose_occurrences')
    a=role(g,tests,o)
    if a:bump(tp+'_loose_shared')
    if a==-1:bump(tp+'_loose_opposite')
    if j not in exact or (l,ident[0] if tp=='P' else 'return',dump) not in exact[j]:continue
    bump(tp+'_occurrences')
    if tp=='P' and sign<0:bump('P_negative_source')
    if a:signs[tp].add(a)
   for tp,values in signs.items():
    if len(values)!=1:bump(tp+'_ambiguous');continue
    label=next(iter(values));bump(tp+('_opposite' if label==-1 else '_agree'))
   if set.union(set(),*signs.values())=={-1}:active.add(f)
  if active and j==first[p['keys'][j]]:bump('active_receipts')
 return dict(id=kh(i),stats=dict(cnt))
def run():
 verify_files();check_file('AO-concept.sha256');check_file('probe.sha256')
 d=Reader();rows=[];s=Counter();r=Counter();t=time.time()
 for i in sorted(d.ref):
  p=d.packet(i);a=examine(p,d.ref[i],i);rows.append(a);s.update(a['stats']);r.update(k for k,v in a['stats'].items() if v)
  if len(rows)%25==0:print(len(rows),round(time.time()-t,1),flush=True)
 assert len(rows)==177 and {x['id'] for x in rows}==SCOPE
 f=Path('results/projection.jl');f.write_text(''.join(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n' for x in rows))
 for t in ('','outside_'):
  for k in ('active_receipts','P_loose_shared','P_loose_opposite','P_occurrences','P_negative_source','P_opposite','P_agree','R_occurrences','R_loose_shared','R_loose_opposite','R_opposite','R_agree'):s[t+k]+=0
 out=dict(n=len(rows),digest=filehash(f),counts=dict(s),issues={k:r[k] for k in s},pass_gate=r['outside_active_receipts']>=8)
 Path('results/summary.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out['digest'],dict(s),dict(r))
if __name__=='__main__':run()
