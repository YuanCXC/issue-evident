from policy import *
import ast,textwrap,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
def closed(raw):
 body=textwrap.dedent(raw).strip()
 if not body or body.startswith(('#','def ','class ','async def ','@','import ','from ')):return False
 if body.endswith(':') and re.match(r'^(?:if |while |for |with )',body):body+='\n    pass'
 try:ns=ast.parse(body).body
 except (SyntaxError,IndentationError,ValueError,RecursionError):return False
 if len(ns)!=1:return False
 n=ns[0]
 if isinstance(n,ast.Expr):return isinstance(n.value,(ast.Call,ast.Yield,ast.YieldFrom,ast.Await,ast.NamedExpr))
 return isinstance(n,(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Return,ast.Raise,ast.If,ast.While,ast.For,ast.With,ast.Assert,ast.Delete))
def synth(card,a,b):
 entries=lines(card)[a:b];assert len(entries)==b-a and len(entries)>0
 return dict(key=card['key'],source_lines=[n for n,_ in entries],text='\n'.join(str(n)+': '+s for n,s in entries))
def cuts(x,k):
 found={}
 for idx in x.by[k]:
  rows=lines(x.lib[idx])
  for a in range(len(rows)):
   for b in range(a+1,min(a+x.lmax,len(rows))+1):
    if b-a>1 and rows[b-1][0]!=rows[b-2][0]+1:break
    if (a,b)==(0,len(rows)):continue
    card=synth(x.lib[idx],a,b)
    c=render(card,x.seat)
    if not c['source'].strip():continue
    if x.d.m.count(compact(c))>x.lim or x.d.m.count(c['source'])>x.smax:continue
    ts=(words(c['qname'])|words(c['source']))&x.weights.keys()
    close=closed(c['source'])
    relevant=bool(ts or re.search(r'\b(?:return|raise|yield|assert|if|while)\b',c['source']))
    rank=(-len(ts),a-b,idx,a,b)
    for route,allow in [('full',close and relevant),('no_relevance',close),('no_closure',relevant),('one_line',b-a==1),('any_slice',True)]:
     if allow and (route not in found or rank<found[route][0]):found[route]=(rank,(idx,a,b),card,c,ts)
 return found
def predict(x):
 prof,sc=geometry(x);K={'pool':sorted(x.rank[k] for k in prof)}
 if len(prof)<2:return {'K':K}
 near=max(prof,key=lambda k:(sc['full'](prof[k]),-x.rank[k]))
 interval=max(prof,key=lambda k:(sc['interval'](prof[k]),-x.rank[k]))
 arms={'near':x.encode(near),'interval':x.encode(interval if not is_prior(x.iid) else near)}
 options={};all_unfit=[]
 if not is_prior(x.iid):
  for k in x.by:
   if k in x.seen or k[0] not in x.paths or k in prof:continue
   assert x.feasible(k) is None
   all_unfit.append(x.rank[k])
   opts=cuts(x,k)
   if opts:options[k]=opts
 K['pool']+=sorted(x.rank[k] for k in options)
 K['unfit']=all_unfit;K['proposals']={}
 def span(k):
  ls=x.lib[x.rank[k]]['source_lines'];return min(ls),max(ls)
 def distance(k,criterion):
  lo,hi=span(k);ds=[10**7]
  for t in x.base[:10]:
   if t[0]!=k[0] or t not in x.by:continue
   a,b=span(t);ds.append(abs(lo-a) if criterion=='near' else max(0,lo-b,a-hi))
  return min(ds)
 for arm in ('full','no_relevance','no_closure','one_line','any_slice','full_interval'):
  route='full' if arm=='full_interval' else arm;criterion='interval' if arm=='full_interval' else 'near'
  incumbent=interval if criterion=='interval' and not is_prior(x.iid) else near
  eligible={k:g[route] for k,g in options.items() if route in g}
  K['proposals'][arm]=sorted(x.rank[k] for k in eligible)
  bestkey=incumbent;best=(-distance(incumbent,criterion),prof[incumbent][-1],-x.rank[incumbent])
  for k,v in eligible.items():
   value=(-distance(k,criterion),x.info(v[4]),-x.rank[k])
   if value>best:best=value;bestkey=k
  if bestkey==incumbent:
   arms[arm]=x.encode(bestkey);continue
  _,triplet,newcard,c,ts=eligible[bestkey]
  assert x.known[bestkey] is None
  idx=len(x.lib);x.lib.append(newcard);x.keys.append(bestkey);x.known[bestkey]=(idx,c,ts)
  result={**x.encode(bestkey),'slice':triplet};arms[arm]=result
  x.known[bestkey]=None;x.memo.pop(bestkey);x.lib.pop();x.keys.pop()
 K.update(arms=arms)
 return {'K':K}
if __name__=='__main__':run('K',predict)
