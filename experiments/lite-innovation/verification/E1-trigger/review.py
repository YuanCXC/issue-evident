"""Second pass: rebuild parents from safe source, validate emitted addresses;
216 and 159/214 are consulted only for frozen outputs, never for selection."""
from source import *
import sys
FNS=(ast.FunctionDef,ast.AsyncFunctionDef)
SCOPES=(ast.ClassDef,*FNS,ast.Lambda,ast.ListComp,ast.DictComp,ast.SetComp,ast.GeneratorExp)
ACT=(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Expr,ast.Raise,ast.Return,ast.Delete,ast.Assert)
def point(n):return (n.lineno,n.col_offset,n.end_lineno,n.end_col_offset)
def index(txt):
 root=ast.parse(txt);up={};at=collections.defaultdict(list)
 for n in ast.walk(root):
  for ch in ast.iter_child_nodes(n):up[ch]=n
  if isinstance(n,(ast.stmt,ast.expr)):at[point(n)].append(n)
 return up,at
def parsed(s):
 s=re.sub(r'^(?:elif|while|if)\s+(.+?)\s*:?$',r'\1',s.strip(),flags=re.S)
 try:
  mod=ast.parse(s)
  if len(mod.body)!=1 or not isinstance(mod.body[0],ACT):return None
  x=mod.body[0];return ast.unparse(x.value if isinstance(x,ast.Expr) else x)
 except (ValueError,SyntaxError,RecursionError):return None
def proof(c,v,alt,lines,ix):
 if not v:return False
 A=parsed(c['when']);B=parsed(c['reject' if alt else 'effect']);o=c['subject'].strip()
 if not A or not B or alt and B==parsed(c['effect']):return False
 up,pos=ix
 def anc(n):
  while n is not None:
   yield n;n=up.get(n)
 def owner(n):
  return '.'.join(reversed([v.name for v in anc(n) if isinstance(v,(ast.ClassDef,*FNS))]))
 def roots(n):
  chain=list(anc(n));p=next((i for i,a in enumerate(chain) if isinstance(a,SCOPES)),None)
  if p is None or not isinstance(chain[p],FNS) or chain[p-1] not in chain[p].body:return []
  return chain[:p]
 def loads(v,k):
  if isinstance(v,SCOPES):return False
  if isinstance(v,ast.Name) and v.id==k and isinstance(v.ctx,ast.Load):return True
  return any(loads(a,k) for a in ast.iter_child_nodes(v))
 def visible(a,b):return set(range(a,b+1))<=lines
 def lit(n):return any(isinstance(t,(ast.Name,ast.Attribute)) and (ast.unparse(t)==o or getattr(t,'attr',None)==o) for t in ast.walk(n))
 def test(x,y):
  X,Y=roots(x),roots(y)
  if x is y or not X or not Y or up[X[-1]] is not up[Y[-1]] or owner(x)!=c['symbol']:return False
  if ast.unparse(x)!=A or ast.unparse(y)!=B or o and not (lit(x) or lit(y)):return False
  if c['relation']=='guard':
   g=up[x];b=next((v for v in Y if isinstance(v,ast.stmt)),None)
   return (isinstance(g,(ast.If,ast.While)) and g.test is x and isinstance(b,ACT) and b in g.body and visible(g.lineno,b.end_lineno))
  if c['relation']=='handoff':
   return any(isinstance(k,ast.Call) and y in (k.func,k) and
     any(a in X for a in [*k.args,*(v.value for v in k.keywords)]) and visible(k.lineno,k.end_lineno) for k in X)
  if c['relation']=='flow':
   a=next((v for v in X if isinstance(v,ast.stmt)),None)
   b=next((v for v in Y if isinstance(v,ast.stmt)),None)
   if not isinstance(a,ast.Assign) or len(a.targets)!=1 or not isinstance(a.targets[0],ast.Name):return False
   if x not in [a,a.value,*a.targets] or not isinstance(b,ACT) or up[a] is not up[b]:return False
   k=a.targets[0].id
   if not loads(y,k) or not visible(a.lineno,b.end_lineno):return False
   if any(isinstance(z,(ast.Global,ast.Nonlocal)) and k in z.names for z in ast.walk(up[X[-1]])):return False
   for _,L in ast.iter_fields(up[a]):
    if not isinstance(L,list) or a not in L or b not in L or L.index(a)>=L.index(b):continue
    mid=L[L.index(a)+1:L.index(b)]
    if any(not isinstance(t,ACT) or isinstance(t,(ast.Return,ast.Raise)) for t in mid):return False
    if any(isinstance(z,ast.NamedExpr) for t in mid+[b] for z in ast.walk(t)):return False
    return not any(isinstance(z,ast.Name) and z.id==k and isinstance(z.ctx,(ast.Store,ast.Del)) for t in mid for z in ast.walk(t))
  return False
 return any(test(x,y) for x in pos.get(tuple(v[:4]),()) for y in pos.get(tuple(v[4:]),()))
def ref(c,q,a):
 assert a['operations']=={k:c[k] for k in ('when','effect')} and a['declared_relation']==c['relation']
 rows=a['relationships'];named=[v for v in rows if v['key']==[c['path'],c['symbol']]]
 count=sum(t['n'] for t in named);hit=[];shown=False
 if count==1:
  record=named[0]['first'];hit=record['when']+record['effect']
  shown=all(n in q['v'] for z in (0,4) for n in range(hit[z],hit[z+2]+1))
 return [int(bool(rows)),count,hit,int(shown)]
def inputcheck(root):
 for f in ['design.sha256','method.sha256','sealed.sha256']:
  for line in (root/f).read_text().splitlines():
   h,name=line.split('  ');assert h==sha((root/name).read_bytes()),name
def main(*args):
 old,gold,term,out=args[-4:];inputcheck(out)
 f=list(map(json.loads,(out/'features.jsonl').read_bytes().splitlines()))
 pred=list(map(json.loads,(out/'predictions.jsonl').read_bytes().splitlines()))
 keep=rows(args[3]/'cases.jl',['commit','snapshot_id'])
 R=rows(old,['checks'],keep,'1a8bb219c2da14dd6f43ee3c33e43974caf52c1c')
 G=rows(gold,['base_commit','snapshot_id','targets','files'],keep,'0436267d090be06c16441c8138d9d722a07079d2')
 T=rows(term,['gold','selected'],keep,'2fbe7f2dd3b35e2dee961ed88b97e08b70b0ac4c')
 z=[];ledger=[]
 for (i,lead,sig,keys,cards,checks,texts),feat,p in zip(records(*args[:-4]),f,pred,strict=True):
  assert lead['id']==feat['id']==p['id'] and lead['cost']==feat['cost']
  ledger.append(sig);g=G[i];t=T[i]
  assert g['base_commit']==keep[i]['commit'] and g['snapshot_id']==keep[i]['snapshot_id']
  targets={tuple(k):set() for k in g['targets']};selected=set(map(tuple,t['selected']))
  assert t['gold']==len(targets) and selected<=set(keys) and len(selected)==10
  for file in g['files']:
   for e in file['edits']:
    if e.get('side')=='old' and e.get('target') and tuple(e['target']) in targets:targets[tuple(e['target'])].add(e['line'])
  qz=[];indices={}
  for seq,(c,q,a,arms) in enumerate(zip(checks,feat['q'],R[i]['checks'],p['out'],strict=True)):
   assert a['plan_no']==seq+1
   key=(c['path'],c['symbol']);assert q['k']==(keys.index(key) if key in keys else -1)
   r=ref(c,q,a);seen=set(q['v']);bits=[]
   if seen:
    assert seen==set(visible(cards[q['k']],texts[key[0]]))
   for u,v in arms:
    if u or v:
     assert seen
     if key[0] not in indices:indices[key[0]]=index(texts[key[0]])
     ix=indices[key[0]]
     x=proof(c,u,False,seen,ix);y=proof(c,v,True,seen,ix)
     bits.append(int(x)+2*int(y)+4*int(x and y and u[:4]==v[:4] and u[4:]!=v[4:]))
    else:bits.append(0)
   qz.append(dict(r=r,b=bits,t=int(key in targets),e=sorted(seen&targets.get(key,set())),m=int(key in targets and key not in selected)))
  z.append(dict(id=lead['id'],n=len(targets),base=len(targets.keys()&set(keys)),top=len(targets.keys()&selected),q=qz))
 assert sha(encode(ledger))==json.loads((out/'origin.json').read_bytes())['input_chain']
 b=encode(z);(out/'review.jsonl').write_bytes(b);print('review',sha(b))
if __name__=='__main__':main(*map(P,sys.argv[1:]))
