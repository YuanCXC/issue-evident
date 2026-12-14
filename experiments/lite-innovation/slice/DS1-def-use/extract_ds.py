"""DS1: straight-line backward def-use witnesses. Never import or run target code."""
import sys, pathlib, re, ast, os, gzip, math, hashlib, json, concurrent.futures, warnings, itertools
from collections import Counter, defaultdict
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import io_ds as b
from io_ds import js,h,words,NESTED
ALERT=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?)\b')
OBS=re.compile(r'(?i)\b(?:show(?:s|ing)?|display(?:s|ed|ing)?|outputs?|return(?:s|ed|ing)?|results?|produces?|expected|actual|wrong|incorrect|instead|values?|print|gives?|yields?)\b|==|!=|>>>')
PROP=re.compile(r'(?<!\w)[a-zA-Z_]\w*\.([a-zA-Z_]\w*)\b(?!\s*\()',re.ASCII)
def tok(n):
 if isinstance(n,ast.Name):return n.id
 if isinstance(n,ast.Attribute):return n.attr
 if isinstance(n,ast.keyword):return n.arg or ''
 return ''
def walk(node,stop=NESTED):
 if node is None or isinstance(node,stop):return
 yield node
 for c in ast.iter_child_nodes(node):yield from walk(c,stop)
def body(fn,stop=NESTED):
 for stmt in fn.body:
  if isinstance(stmt,ast.Expr) and isinstance(stmt.value,ast.Constant) and isinstance(stmt.value.value,str):continue
  yield from walk(stmt,stop)
def t10targets(n):
 if isinstance(n,ast.Name):return [n.id]
 if isinstance(n,(ast.List,ast.Tuple)):return [q for z in n.elts for q in t10targets(z)]
 return []
T10_STOP=(*b.FN,ast.ClassDef,ast.Lambda)
def t10(fn,Q):
 # Terminal T10-R detection pattern, transferred to a candidate slot. Same Issue vocabulary as DS1.
 nodes=list(body(fn,T10_STOP));defs=defaultdict(list);direct=set();derive=set()
 def identifiers(ns):return {tok(n).lower().strip('_')for n in ns if tok(n)}&Q
 for a in nodes:
  if isinstance(a,ast.Assign):
   for t in a.targets:
    for k in t10targets(t):defs[k].append((a.end_lineno,a.value))
  elif isinstance(a,ast.AnnAssign)and a.value is not None:
   for k in t10targets(a.target):defs[k].append((a.end_lineno,a.value))
 for a in nodes:
  if not isinstance(a,(ast.Return,ast.Yield,ast.YieldFrom))or a.value is None:continue
  ys=list(walk(a.value,T10_STOP));direct|=identifiers(ys)
  for z in ys:
   if isinstance(z,ast.Name)and isinstance(z.ctx,ast.Load)and len(defs[z.id])==1:
    line,w=defs[z.id][0]
    if line<a.lineno:derive|=identifiers(walk(w,T10_STOP))
 return direct,derive-direct
def rhs(expr,params,Q):
 # Read inputs and member values, never score a callable's own name or a keyword slot as such.
 ns=list(walk(expr));excluded={n.func for n in ns if isinstance(n,ast.Call)}
 reads=set();hit=set()
 for n in ns:
  if not isinstance(n,(ast.Name,ast.Attribute))or n in excluded or not isinstance(n.ctx,ast.Load):continue
  if isinstance(n,ast.Name):
   reads.add(n.id)
   if n.id not in params:continue
  s=tok(n).lower().strip('_')
  if s in Q:hit.add(s)
 return reads,hit
def features(fn,Q,obs,prop):
 args=fn.args;params={v.arg for v in [*args.posonlyargs,*args.args,*args.kwonlyargs,args.vararg,args.kwarg] if v}
 params-={'self','cls'}
 nodes=list(body(fn));writes=Counter();bad=set()
 lex=Counter(tok(n).lower().strip('_')for n in nodes if tok(n))
 tf={k:v for k,v in lex.items() if k in Q}
 for n in nodes:
  if isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)):writes[n.id]+=1
  if isinstance(n,(ast.Nonlocal,ast.Global)):bad.update(n.names)
  if isinstance(n,ast.ExceptHandler)and n.name:bad.add(n.name)
  if isinstance(n,ast.alias):bad.add(n.asname or n.name.partition('.')[0])
  if isinstance(n,(ast.MatchAs,ast.MatchStar))and n.name:bad.add(n.name)
  if isinstance(n,ast.MatchMapping)and n.rest:bad.add(n.rest)
 for n in ast.walk(fn):
  if isinstance(n,(*b.FN,ast.ClassDef)) and n is not fn:bad.add(n.name)
  if isinstance(n,ast.NamedExpr)and isinstance(n.target,ast.Name):bad.add(n.target.id)
 params=params-set(writes)-bad
 # A tuple address records containing suites and lexical position in each.
 loc={};assign={};exits=[];seq=0
 def suite(stmts,prefix):
  nonlocal seq
  seq+=1;s=seq
  for pos,st in enumerate(stmts):
   if isinstance(st,NESTED):continue
   address=prefix+((s,pos),);loc[st]=address
   dest=None
   if isinstance(st,ast.Assign)and len(st.targets)==1:dest=st.targets[0]
   if isinstance(st,ast.AnnAssign)and st.value is not None:dest=st.target
   if isinstance(dest,ast.Name)and writes[dest.id]==1 and dest.id not in bad:
    assign[dest.id]=(st,*rhs(st.value,params,Q))
   if isinstance(dest,ast.Attribute)and isinstance(dest.value,ast.Name)and dest.value.id in ('self','cls')and dest.attr in prop:
    exits.append((st,st.value,'p'))
   if obs and isinstance(st,ast.Return)and st.value is not None:exits.append((st,st.value,'r'))
   if obs and isinstance(st,ast.Expr)and isinstance(st.value,(ast.Yield,ast.YieldFrom))and st.value.value is not None:
    exits.append((st,st.value.value,'r'))
   for attr,a in ast.iter_fields(st):
    if not isinstance(a,list)or not a:continue
    if isinstance(a[0],ast.stmt):suite(a,address)
    elif isinstance(a[0],(ast.ExceptHandler,ast.match_case)):
     for item in a:suite(item.body,address)
 suite(fn.body,())
 def precedes(a,z):
  aa,zz=loc[a],loc[z]
  if len(aa)>len(zz)or aa[:-1]!=zz[:len(aa)-1]:return False
  u,v=aa[-1];w,t=zz[len(aa)-1]
  return u==w and v<t and a.end_lineno<z.lineno
 def near(a,z):
  aa,zz=loc[a],loc[z]
  return aa[:-1]==zz[:-1]and aa[-1][0]==zz[-1][0]and aa[-1][1]+1==zz[-1][1]
 direct,derived=t10(fn,Q)
 matched=defaultdict(set)
 matched['t10_direct']=direct;matched['t10_derive']=derived
 reachable=set();distances=[]
 fields=set();returns=set()
 for z,e,kind in exits:
  load,here=rhs(e,params,Q)
  matched['direct']|=here
  def chains(last,read,trail):
   for x in sorted(read&assign.keys()):
    a,rr,hits=assign[x]
    if not precedes(a,last)or x in trail:continue
    chain=trail+[x];d=len(chain)
    matched['any_depth']|=hits
    if d==1:matched['hop']|=hits
    if d>=2:
     matched['deep']|=hits
     (fields if kind=='p'else returns).update(hits)
     for token in hits:distances.append([token,d,z.lineno-a.lineno])
    if d<4:chains(a,rr,chain)
  chains(z,load,[])
  # Same qualifying evidence-bearing RHS and sink(s), without name dependence.
  chain=sorted((a.lineno,x,a,hits) for x,(a,rr,hits)in assign.items() if precedes(a,z))
  for i,(_,x,a,hits)in enumerate(chain):
   if i+1<len(chain) and precedes(a,chain[i+1][2]):matched['ordered']|=hits
   matched['previous']|=hits
  last=z
  for depth,(_,x,a,hits) in enumerate(reversed(chain[-4:]),1):
   if not near(a,last):break
   if depth>=2:matched['adjacent']|=hits
   last=a
 for a,rr,hits in assign.values():matched['rhs']|=hits
 matched['eligible']=matched['deep']-matched['direct']-matched['hop']-direct-derived
 for k in ['ordered','adjacent']:
  matched[k+'_new']=matched[k]-matched['direct']-matched['hop']-direct-derived
 assert matched['eligible']<=matched['ordered_new']<=matched['rhs']
 assert matched['adjacent_new']<=matched['ordered_new']
 chosen=sorted((d,span)for token,d,span in distances if token in matched['eligible'])
 cert=[int(bool(returns&matched['eligible'])),int(bool(fields&matched['eligible'])),*chosen[0]]if chosen else []
 return dict(tf=tf,n=sum(lex.values()),nexit=len(exits),sets=matched,cert=cert)
def prepare(iid):
 meta=b.CASES[iid];assert meta['split']=='discovery'and re.fullmatch(r'[\w-]+',iid,re.ASCII)
 rel=b.P+iid+'.json.gz';p=json.loads(gzip.decompress(b.blob(b.ROOT/rel,b.PINS[rel])))
 assert p['iid']==iid and meta['snapshot_id']==p['snapshot_id']
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'];Q=words(issue)
 obs=bool(OBS.search(issue));prop=set(PROP.findall(issue));alert=bool(ALERT.search(issue))
 ident=b.Q[iid]['no_missing']['swaps'];dual=len(ident)==2
 lib=p['library']+b.EXTRA[iid];n=len(p['bound'])
 keys,lids,by,union,rare=b.batches(lib,n,Q)
 assert sorted(set(keys))==list(map(tuple,p['bound']))and n==len(keys)
 perm=b.hide_order(iid,n)
 table=b.ORIG[iid]['table'];base=[perm[lids[j]]for j in table]
 assert len(set(base))==len(table)in(25,26)
 ct=Counter(obs=int(obs),prop=int(bool(prop)),alert=int(alert),dual=int(dual),width=len(base),keys=n)
 row=dict(group=b.root_group(b.CASES,iid),base=base,ct=ct,features=[])
 if not (obs or prop) or alert or not dual:return row
 ct['analyze']=1
 first,second=ident;seat=second[0];assert first==b.Q[iid]['two_near']['swaps'][0]==b.Q[iid]['near']['swaps'][0]
 lim=b.costs(b.render(lib[table[seat]],seat))
 reserved={lids[v]for v in table}|{lids[first[1]]}
 scores={};legal={}
 pool=b.index(iid,meta,keys,by,lib,Q,ct);tf=Counter();length=0
 starts=defaultdict(list)
 for t in table[:10]:starts[keys[lids[t]][0]].append(min(lib[lids[t]]['source_lines']))
 for r in sorted(pool):
  f=features(pool[r],Q,obs,prop);length+=f['n'];tf.update(f['tf'].keys())
  if r in reserved:continue
  v=b.legal(lib,by[r],seat,lim,rare)
  if not v:continue
  ct['seatable']+=1
  if f['nexit']:ct['with_sink']+=1
  if f['sets']['rhs']:ct['with_rhs']+=1
  if f['sets']['eligible']:ct['deep']+=1
  if f['sets']['ordered_new']:ct['ordered_new']+=1
  scores[r]=f;legal[r]=v
 qid=lids[second[1]]
 if qid in pool:assert legal[qid][0]==second[1]
 # T10 includes comprehension terms; append only unseen term IDs with df=0 in
 # our stricter lexical table. T10 uses its own positive output-match frequencies.
 absent={w for f in scores.values()for k,ws in f['sets'].items()for w in ws if w not in tf}
 assert all(k.startswith('t10_') or not absent.intersection(ws) for f in scores.values()for k,ws in f['sets'].items())
 term={w:j for j,w in enumerate(sorted(tf)+sorted(absent))}
 row['df']=[tf[w]for w in term]
 row['length']=length;row['slot']=seat;row['cap']=lim
 for r,f in scores.items():
  cardid,vis,lines=legal[r]
  lo=min(lib[r]['source_lines']);distance=min((abs(lo-a)for a in starts[keys[r][0]]),default=10000000)
  terms=sorted([[term[w],v]for w,v in f['tf'].items()])
  sets={k:sorted(term[w]for w in ws)for k,ws in sorted(f['sets'].items()) if ws}
  info=[int(t in vis) for t in sorted(f['sets']['eligible'])]
  row['features'].append([r,perm[r],cardid,distance,f['n'],terms,sets,f['cert'],info])
 return row
def counts(rows):
 out=Counter()
 for r in rows:
  c=r['ct'];out.update(c)
  for k in ('seatable','with_rhs','with_sink','deep','ordered_new'):
   out[k+'_at_least_one']+=int(c.get(k,0)>=1);out[k+'_at_least_two']+=int(c.get(k,0)>=2)
  out['deep_vs_many']+=int(c.get('deep',0)>0 and c.get('ordered_new',0)>=2)
  out['deep_vs_seatable']+=int(c.get('deep',0)>0 and c.get('seatable',0)>=2)
 return dict(sorted(out.items()))
def main():
 ids=b.setup(sys.argv[1:])
 rows=[]
 with concurrent.futures.ProcessPoolExecutor(max_workers=max(1,min(4,int(os.environ.get('DS_WORKERS','3')))))as pool:
  for n,row in enumerate(pool.map(prepare,ids),1):
   rows.append(row);print(js(row),flush=True)
   if n%15==0:print(n,counts(rows),file=sys.stderr,flush=True)
 assert len(rows)==177
 print('SUPPORT',counts(rows),file=sys.stderr)
if __name__=='__main__':main()
