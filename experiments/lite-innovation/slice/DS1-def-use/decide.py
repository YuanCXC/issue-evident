"""Unlabelled DS1 selection + same-seat controls. PRE-FIX only. No training."""
from pathlib import Path
import ast,sys,re,math,hashlib,json,gzip,os,collections,concurrent.futures
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import io_ds as b,extract_ds as d
from io_ds import js,h,words
ARM=('DS1','ordered','adjacent','words','direct','one','unrestricted','t10r','oldcard','idf','bm25','near','archive')
GATE=('ordered','adjacent','one','t10r')
REF=('D','S','Q','Qfree','near2','interval2','ACalt','B1','visible')
PREB1='d14814b634dd4774ee4a859d647ec69d470cfcfe745d58ae3249d74b1fb40b82'
def chk(file):
 for line in Path(file).read_text().splitlines():
  expected,p=line.split();assert h(Path(p).read_bytes())==expected,p
def old_a(card,ts):
 # Prior A visible, contiguous one-line, last-writer syntactic test. No execution.
 if not ts:return set()
 links=set();env={};prev=0
 for n,s in zip(card['lines'],card['source'].split('\n'),strict=True):
  if n!=prev+1:env={}
  prev=n;s=s.strip()
  if not re.match(r'(?:[A-Za-z_]\w*\s*(?::[^=]+)?\s*=(?!=)|(?:return|raise|yield)\b)',s):continue
  try:items=ast.parse(s).body
  except (SyntaxError,ValueError,RecursionError):continue
  if len(items)!=1:continue
  stmt=items[0]
  if isinstance(stmt,(ast.Assign,ast.AnnAssign)):
   targets=stmt.targets if isinstance(stmt,ast.Assign)else [stmt.target]
   if stmt.value is not None:
    keys=ts & words(ast.get_source_segment(s,stmt.value) or '')
    for t in targets:
     if isinstance(t,ast.Name):env[t.id]=keys
  elif isinstance(stmt,(ast.Return,ast.Raise))or(isinstance(stmt,ast.Expr)and isinstance(stmt.value,(ast.Yield,ast.YieldFrom))):
   reads={v.id for v in ast.walk(stmt)if isinstance(v,ast.Name)and isinstance(v.ctx,ast.Load)}
   for var,matched in env.items():
    if var in reads:links.update(matched)
 return links
def work(ii):
 i=IDS[ii];row=FIELDS[ii];prior=B1[ii]
 dev=b.CASES[i];assert dev['split']=='discovery'
 m=row['ct'];assert row['group']==prior['group']==b.root_group(b.CASES,i)
 rel=b.P+i+'.json.gz';p=json.loads(gzip.decompress(b.blob(b.ROOT/rel,b.PINS[rel])))
 assert p['iid']==i and p['snapshot_id']==dev['snapshot_id']
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 lib=p['library']+b.EXTRA[i];n=len(p['bound']);assert n==m['keys']
 keys,lids,by,union,rare=b.batches(lib,n,words(issue))
 perm=b.hide_order(i,n)
 old=b.ORIG[i];tab=old['table'];base=[perm[lids[j]]for j in tab]
 assert base==row['base']==prior['base']
 H=prior['hist'].copy();q=b.Q[i]['no_missing'];pair=q['swaps']
 H['B1']=prior['offers'].get('B1',H['Qfree'])
 H['visible']=prior['offers'].get('visible_only',H['Qfree'])
 assert set(H)==set(REF)
 dg,cap=b.meter(i,issue,lib,tab);assert dg==old['sha256'] and cap==old['estimate']==H['D'][0]
 memo={}
 def fill(pairs):
  k=tuple(tuple(y)for y in pairs)
  if k in memo:return memo[k]
  now=tab.copy();edits=[]
  for z,j in k:
   fee=b.costs(b.render(lib[j],z));limit=b.costs(b.render(lib[tab[z]],z))
   assert all(0<a<=t for a,t in zip(fee,limit,strict=True))
   edits.append([z,perm[lids[j]],fee,limit]);now[z]=j
  assert len(set(lids[j]for j in now))==len(base)
  dig,cost=b.meter(i,issue,lib,now)
  assert cost<=cap
  memo[k]=([cost,edits],dig)
  return memo[k]
 got,tag=fill(pair);assert got==H['Qfree'] and tag==q['hash'] and got[0]==q['tokens']
 ret=dict(group=row['group'],base=base,ct=m,hist=H,offers={},support={},witness={},raw_support={},trace=None)
 if not m.get('analyze'):return ret
 nf=m['definitions'];df=row['df'];mean=max(1,row['length']/nf)
 idf=[math.log((nf+1)/(x+.5)) for x in df]
 def mass(terms):
  assert all(df[t]>0 for t in terms)
  return round(math.fsum(idf[t]for t in sorted(terms)),9)
 freq=Counter(t for ws in union for t in ws&rare)
 wt={t:math.log((n+1)/(f+1))for t,f in freq.items()}
 t10=Counter(w for *_,s,cert,vis in row['features'] for w in set(s.get('t10_direct',()))|set(s.get('t10_derive',())))
 seat=row['slot'];first,sec=pair;assert seat==sec[0]
 scores={};idx={};trace=hashlib.sha256()
 for r,ident,j,distance,len0,tfs,sets,cert,vis in row['features']:
  assert perm[r]==ident and lids[j]==r and ident not in base and ident!=perm[lids[first[1]]]
  assert r not in scores
  card=b.render(lib[j],seat)
  l=old_a(card,(words(card['source'])|words(card['qname']))&rare)
  def union_of(*names):
   return set().union(*(sets.get(k,[])for k in names))
  deep=union_of('eligible')
  assert bool(deep)==bool(cert) and not deep & union_of('t10_direct','t10_derive','direct','hop')
  ordered=union_of('ordered_new');adj=union_of('adjacent_new')
  assert deep<=ordered and adj<=ordered
  t10_terms=union_of('t10_direct','t10_derive')
  tf=dict(tfs)
  sc=dict(DS1=mass(deep) if not l else 0,ordered=mass(ordered) if not l else 0,adjacent=mass(adj) if not l else 0,
          words=mass(union_of('rhs')),direct=mass(union_of('direct')),one=mass(union_of('direct','hop')),
          unrestricted=mass(union_of('direct','any_depth')),
          t10r=round(math.fsum(1/t10[t]for t in sorted(t10_terms)),9),
          oldcard=round(math.fsum(wt[t] for t in sorted(l)),9),
          idf=mass(tf),bm25=round(math.fsum(idf[t]*v*2.2/(v+1.2*(.25+.75*len0/mean)) for t,v in tfs),9),
          near=(10000000-distance),archive=n-r)
  assert tuple(sc)==ARM and all(v>=0 for v in sc.values())
  scores[r]=sc;idx[r]=j
  trace.update(js([ident,list(sc.values())]).encode())
  ret['support'][ident]=sum(1<<k for k,a in enumerate(ARM)if sc[a]>0)
  if deep:
   ret['raw_support'][ident]=[int(bool(l)),len(deep),sum(vis)]
   if not l:ret['witness'][ident]=cert
 cm=Counter(x for _,v in scores.items()for x in v if v[x]>0)
 m.update(dict(DS1_params=cm['DS1'],ordered_params=cm['ordered'],oldcard_removed=len(ret['raw_support'])-cm['DS1']))
 active=bool(cm['DS1'] and cm['ordered']>=2)
 m['active']=int(active)
 ret['trace']=trace.hexdigest()
 for a in ARM:
  if not scores or (not cm[a] and not active):continue
  if a=='DS1' and not active:continue
  r=max(scores,key=lambda r:(scores[r][a],scores[r]['idf'],-r))
  opt,digest=fill([first,[seat,idx[r]]])
  ret['offers'][a]=[opt,int(scores[r][a]>0),digest]
 assert not active or set(ret['offers'])==set(ARM)
 return ret
def precheck(rows):
 c=Counter();groups=set();diff={a:[]for a in ARM[1:]};positive={a:[]for a in ARM[1:]};records=[]
 for r in rows:
  m=r['ct'];c.update(m)
  active=m.get('active',0)
  assert active==int('DS1'in r['offers'])
  if not active:continue
  groups.add(r['group']);offers=r['offers'];pick=offers['DS1'][0][1][-1][1]
  assert pick in r['witness']or str(pick)in r['witness']
  for a in ARM[1:]:
   if offers[a][0][1][-1][1]!=pick:
    diff[a].append(r['group'])
    if offers[a][1]:positive[a].append(r['group'])
  records.append((r['group'],pick))
 def cnt(x):return dict(rows=len(x),projects=len(set(x)))
 ok=all(len(diff[a])>=6 and len(set(diff[a]))>=2 for a in GATE)
 return dict(cases=len(rows),active_projects=len(groups),counts=dict(c),different={a:cnt(x)for a,x in diff.items()},
             different_nonzero={a:cnt(x)for a,x in positive.items()},can_score=ok)
def main():
 global IDS,FIELDS,B1
 chk('method.sha256');IDS=b.setup(sys.argv[1:])
 root=Path(os.environ.get('ROOT','../..'))
 FIELDS=list(map(json.loads,b.check(Path(os.environ.get('FIELDS','../private/fields.jl')),Path('support.sha256').read_text().split()[0]).splitlines()))
 B1=list(map(json.loads,b.check(root/'region/private/predictions.jl',PREB1).splitlines()))
 assert len(IDS)==len(FIELDS)==len(B1)==177
 with concurrent.futures.ProcessPoolExecutor(max_workers=3)as pool:
  rows=[]
  for j,out in enumerate(pool.map(work,range(177)),1):
   rows.append(out);print(js(out),flush=True)
   if j%30==0:print(j,file=sys.stderr)
 print(json.dumps(precheck(rows),sort_keys=True),file=sys.stderr,flush=True)
if __name__=='__main__':main()
