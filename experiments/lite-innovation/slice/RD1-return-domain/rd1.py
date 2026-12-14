"""RD1. No project imports or dynamic evaluation. Bounded ASTs over textual observations."""
from pathlib import Path
import ast,sys,re,json,gzip,itertools,os,math,collections,concurrent.futures
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parent))
import io_ds as b
from io_ds import js,h
ALERT=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?)\b')
BLOCK=re.compile(r'(?i)\b(?:open|import|exec|eval|compile|globals|locals|input|getattr|setattr|system|subprocess|shell|os|requests|socket|urlopen|pickle|bash|chmod|popen|curl|sql|delete|update|kill|login|token|secret|password|crypto|auth|authenticate)\b|__\w+__|;|://|[\\\x00]')
def value(x):
 # Safe primitives are compared only as plain types/values in this process.
 if isinstance(x,ast.Constant):
  v=x.value
  if v is None:return ('none',None)
  if isinstance(v,bool):return ('bool',v)
  if type(v) in (int,float,complex):return ('num',v)
  if type(v) in (str,bytes):return (type(v).__name__,v)
 if isinstance(x,ast.UnaryOp) and isinstance(x.op,(ast.UAdd,ast.USub))and isinstance(x.operand,ast.Constant)and type(x.operand.value) in (int,float,complex):
  v=x.operand.value
  return ('num',-v if isinstance(x.op,ast.USub)else v)
 if isinstance(x,(ast.Tuple,ast.List)):
  k='tuple'if isinstance(x,ast.Tuple)else'list'
  return (k,None if any(isinstance(e,ast.Starred)for e in x.elts)else len(x.elts))
 if isinstance(x,ast.Dict):return ('dict',None)
 if isinstance(x,ast.Set):return ('set',None)
def output(x,depth=0):
 if depth>8:return {('?',None)}
 if x is None:return {('none',None)}
 v=value(x)
 if v:return {v}
 if isinstance(x,ast.IfExp):return output(x.body,depth+1)|output(x.orelse,depth+1)
 if isinstance(x,ast.JoinedStr):return {('str',None)}
 if isinstance(x,ast.UnaryOp)and isinstance(x.op,ast.Not):return {('bool',False),('bool',True)}
 if isinstance(x,ast.Compare)and all(isinstance(q,(ast.In,ast.NotIn,ast.Is,ast.IsNot))for q in x.ops):return {('bool',False),('bool',True)}
 return {('?',None)}
def walk(x):
 if isinstance(x,(*b.FN,ast.ClassDef,ast.Lambda)):return
 yield x
 for y in ast.iter_child_nodes(x):yield from walk(y)
def domain(f):
 if isinstance(f,ast.AsyncFunctionDef)or f.decorator_list:return {('?',None)}
 seq=[z for x in f.body for z in walk(x)]
 if any(isinstance(x,(ast.Yield,ast.YieldFrom)) for x in seq):return {('?',None)}
 bag=set()
 for s in seq:
  if isinstance(s,ast.Return):bag.update(output(s.value))
 # An additional None when fallthrough is not syntactically excluded is conservative.
 if not isinstance(f.body[-1],(ast.Return,ast.Raise)):bag.add(('none',None))
 return bag or {('?',None)}
def impossible(t,op,v,weak=False):
 k,a=t;u,x=v
 if k=='?':return False
 if op=='unpack':
  if k in ('none','bool','num'):return True
  if weak or a is None:return False
  if k in ('str','bytes'):return len(a)!=x
  if k in ('tuple','list'):return a!=x
  return False
 if k in ('num','bool') and u in ('bool','num') and op=='equal':
  return not weak and a!=x
 if k!=u:return True
 if weak or a is None or x is None:return False
 return a!=x
def clean(s):
 s=s.strip()
 if len(s)>500 or not s or BLOCK.search(s)or not s.isprintable():return ''
 return s.strip(' '+chr(96))
def expr(s):
 if not s or len(s)>440 or BLOCK.search(s):return None
 try:
  f=ast.parse(s.strip(),mode='eval').body
  if sum(1 for _ in ast.walk(f))>160:return None
  return f
 except (ValueError,RecursionError,SyntaxError,OverflowError):return None
def explicit(x):
 # No variable, name or constructor is interpreted as a described value.
 v=value(x)
 if v is None:return None
 if any(not isinstance(t,(ast.Constant,ast.List,ast.Tuple,ast.Dict,ast.Set,ast.Load,ast.UnaryOp,ast.USub,ast.UAdd))for t in ast.walk(x)):return None
 return v
def callee(x):
 if not isinstance(x,ast.Call):return
 parts=[];t=x.func
 while isinstance(t,ast.Attribute):
  parts.append(t.attr);t=t.value
 if isinstance(t,ast.Name):return tuple([t.id]+list(reversed(parts)))
def marks(text):
 seq=text.replace('\r','').splitlines();out=[]
 def add(side,kind,x,op,v):
  c=callee(x)
  if c and v is not None and not(op=='is'and v[0]not in ('none','bool')):
   out.append((side,kind,c,op,v))
 for i,raw in enumerate(seq):
  s=clean(raw.expandtabs())
  if not s or '('not in s or ')'not in s:continue
  m=re.match(r'^(?:(>>>|In\s*\[(\d+)\]\s*:)\s*)',s)
  if m:s=s[m.end():].strip()
  # A top-level assignment of at least two distinct local names consumes a specific arity.
  u=re.fullmatch(r'(?:\(\s*)?([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*){1,9})\s*\)?\s*=\s*(.+)',s)
  if u:
   left=s.split('=',1)[0].strip()
   if left.startswith('(')==left.endswith(')'):
    names=[n.strip()for n in u[1].split(',')]
    if len(names)==len(set(names)) and not any(b.keyword.iskeyword(n)for n in names):
     add('need','unpack',expr(u[2]),'unpack',('count',len(names)))
  if re.match(r'^assert\s+',s):
   a=expr(s[6:])
   if isinstance(a,ast.Compare) and len(a.ops)==1 and isinstance(a.ops[0],(ast.Eq,ast.Is)):
    op='is'if isinstance(a.ops[0],ast.Is)else'equal'
    for u,v in [(a.left,a.comparators[0]),(a.comparators[0],a.left)]:add('need','assert',u,op,explicit(v))
  if m and i+1<len(seq):
   nxt=clean(seq[i+1].expandtabs())
   if m[2]:
    t=re.fullmatch(r'Out\s*\[(\d+)\]\s*:\s*(.+)',nxt)
    nxt=t[2]if t and t[1]==m[2]else''
   lit=explicit(expr(nxt))
   # A blank/None interactive display is not evidence for a printed None.
   if lit and lit[0]!='none':add('seen','repl',expr(s),'seen',lit)
  t=re.fullmatch(r'(.+\))\s*'+chr(96)+r'?\s*(?:#\s*)?(should return|should give|must return|expected to return|expected(?: result)?\s*:|returns?|returned|actual(?: result)?\s*:)\s+(.+)',s,re.I)
  if t:
   need=t[2].lower().split()[0].rstrip(':') in ('should','must','expected')
   rhs=t[3].strip().removesuffix('.').strip(' '+chr(96))
   add('need'if need else'seen','statement',expr(t[1].strip(chr(96))),'equal'if need else'seen',explicit(expr(rhs)))
 return list(dict.fromkeys(out))
def selector(c,k):
 p,qual=k
 q=tuple(qual.split('.'))
 if len(c)==1:return q==c
 mod=tuple(p[:-3].split('/'))
 if mod and mod[-1]=='__init__':mod=mod[:-1]
 return (mod+q)[-len(c):]==c
def process(i):
 meta=b.CASES[i];assert meta['split']=='discovery'
 rel=b.P+i+'.json.gz';p=json.loads(gzip.decompress(b.blob(b.ROOT/rel,b.PINS[rel])))
 assert p['iid']==i and p['snapshot_id']==meta['snapshot_id']
 text=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 row=dict(g=b.root_group(b.CASES,i),blocked=int(bool(ALERT.search(text))),records=[],checked={})
 if row['blocked']:return row
 obs=marks(text)
 if not obs:return row
 q=b.words(text);lib=p['library']+b.EXTRA[i]
 n=len(p['bound']);keys,lids,by,_,rare=b.batches(lib,n,q)
 assert sorted(set(keys))==list(map(tuple,p['bound']))
 leaves=defaultdict(list);catalog={}
 for j,k in enumerate(keys):leaves[k[1].split('.')[-1]].append(j)
 work={r for _,_,c,_,_ in obs for r in leaves[c[-1]]}
 # Restrict source binding to implicated 194 identities; anonymous aggregate only.
 trace=Counter()
 if work:
  local=sorted(work)
  dom=b.index(i,meta,[keys[j]for j in local],[by[j]for j in local],lib,q,trace)
  catalog={local[j]:domain(f)for j,f in dom.items()}
 row['checked']=dict(trace)
 seats=b.Q[i]['no_missing']['swaps']
 tab=b.ORIG[i]['table'];dset={lids[j]for j in tab}
 if len(seats)==2:
  z=seats[1][0];lim=b.costs(b.render(lib[tab[z]],z));dset.add(lids[seats[0][1]])
 def fits(r):
  return len(seats)==2 and r not in dset and b.legal(lib,by[r],z,lim,rare)is not None
 for side,kind,c,op,v in obs:
  options=leaves[c[-1]]
  qual=[j for j in options if selector(c,keys[j])]
  stats=[]
  for j in options:
   if j not in catalog:continue
   dom=catalog[j]
   closed=all(a!='?'for a,t in dom)
   one=any(impossible(t,op,v)for t in dom)
   no=all(impossible(t,op,v)for t in dom)
   typ=all(impossible(t,op,v,True)for t in dom)
   strict=qual==[j]
   assert not no or closed and one
   assert not typ or no
   stats.append([int(t)for t in (strict,closed,one,no,typ,fits(j))])
  row['records'].append([side,kind,len(options),len(qual),stats])
 return row
def audit(rows):
 assert len(rows)==177
 report=dict(rows=len(rows),skipped=sum(r['blocked']for r in rows),source_counts=sum((Counter(r['checked'])for r in rows),Counter()),num_with_source=sum(bool(r['checked']) for r in rows))
 for side in ('any','need','seen'):
  totals=Counter();cases=Counter();projects=defaultdict(set)
  for r in rows:
   n=Counter()
   for which,kind,nopt,nqual,info in r['records']:
    if side!='any'and side!=which:continue
    n.update(mark=1);n[kind]+=1
    n.update(any_name=int(bool(nopt)),ambiguous_name=int(nopt>=2),strict_name=int(nqual==1),checked=int(bool(info)),two_checked=int(len(info)>=2))
    closed=[s for s in info if s[1]]
    conflict=[s for s in info if s[3]]
    agree=[s for s in info if s[1] and not s[3]]
    open_=[s for s in info if not s[1]]
    n.update(closed=int(bool(closed)),unclosed=int(bool(open_)),any_bad_path=int(any(s[2]for s in info)),
             conflict=int(bool(conflict)),strict_conflict=int(any(s[0]for s in conflict)),
             strict_closed=int(any(s[0]for s in closed)),strict_checked=int(any(s[0]for s in info)),
             type_conflict=int(any(s[4]for s in conflict)),value_only_conflict=int(any(not s[4]for s in conflict)),
             alternative=int(bool(conflict and (agree or open_))),closed_alternative=int(bool(conflict and agree)),
             fits_conflict=int(any(s[5]for s in conflict)),fits_alternative=int(any(s[5]for s in conflict)and any(s[5]for s in (agree+open_))))
    n.update(defs=len(info),closed_defs=len(closed),conflict_defs=len(conflict))
   totals.update(n)
   for k,v in n.items():
    if v:cases[k]+=1;projects[k].add(r['g'])
  report[side]=dict(records=totals,cases=cases,projects={k:len(z)for k,z in projects.items()},gate=cases['alternative']>=6 and len(projects['alternative'])>=2)
 report['proceed']=any(report[s]['gate']for s in ('need','seen'))
 return report
def main():
 for ln in Path('method.sha256').read_text().splitlines():
  dig,file=ln.split();b.check(Path(file),dig)
 ids=b.setup(sys.argv[1:]);assert len(ids)==177
 with concurrent.futures.ProcessPoolExecutor(max_workers=3)as pp:
  for r in pp.map(process,ids):print(js(r),flush=True)
if __name__=='__main__':main()
