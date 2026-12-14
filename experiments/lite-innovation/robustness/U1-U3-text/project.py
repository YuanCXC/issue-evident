"""Read-only, label-free projection from the fixed local public replay and Lite snapshots.
Run from a separate work directory. Never import, extract to disk, compile or execute upstream code.
"""
from pathlib import Path
from collections import Counter, defaultdict
from itertools import combinations
import json, gzip, hashlib, re, math, sys, tarfile

PIN="e136f62d289b4b92af3a233667f77d8f6e83e987"
def sha(x):return hashlib.sha256(x).hexdigest()
def key(i):return sha(('consistency-2026:'+i).encode())[:12]
def code(i):return int(sha(i.encode()),16)
def read(p):return {x['iid']:x for x in map(json.loads,open(p,encoding='utf8'))}
def dump(x):return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False)
def write(p,rows):
 raw=''.join(dump(r)+'\n' for r in rows).encode()
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
 return sha(raw)
def dev(i):return code('candidate-20261214:'+i)%3!=0
def rk(k):return [1/k,1/math.sqrt(k),int(k<=3),int(k==1),1] if k else [0,0,0,0,0]
def cohort(root):
 ids=sorted(read(root/'cross.jl'))
 assert len(ids)==len(set(ids))==263 and sum(dev(i) for i in ids)==177
 assert len(set(map(key,ids)))==263
 return ids
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
def safe(p):
 name=p.rsplit('/',1)[-1]
 return p.endswith('.py') and not (deny.search(p) or name.startswith(('test_','conftest')) or name.endswith('_test.py'))

stop=set('the are and not that from for with but about using there here have this they could into any issue why first work other one all each self cls return true false none self super object example file python line has when its can which does new before after try list some code what use class elif else def model get set function would should call traceback error print except raise import case method def yield pass name data type str int value will was just than then only should expected would current version tests test example see also using without below however default while test django sympy pytest numpy scipy astropy sklearn pandas matplotlib sphinx pylint problem like above path result output behavior assertequal arguments kwargs args actual missing result object pip python package install library latest need more problem description bug environment versions system additional information operating please current possible want example traceback most recent last following running used such that may note run how now way you can any same help methods request working operation returned expected instead for look'.split())
lex=re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
def words(t):return tuple(z for w in lex.findall(t) if 3<=len(z:=w.lower().strip('_'))<=70 and z not in stop)
def normalize(txt):
 # Neutralize display markers, not code contents. Ignore pure markdown borders.
 lines=[]
 for s in txt.splitlines():
  t=re.sub(r'^\s*(?:>|\|\s|\.\.\.\s|>>>)\s*','',s)
  x=words(t)
  if x:lines.append(x)
 return tuple(dict.fromkeys(lines))
def stress(txt):
 # Exact self-quotation plus neutral Markdown quoting; does not edit original observations.
 return txt+'\n\n'+'\n'.join('> '+s for s in txt.splitlines())
def unwrap(txt):return txt.replace('\\','/').replace('`',' ').replace('~~~','').replace('\r\n','\n')
def stresscheck(txt):
 q=normalize(txt)
 assert q==normalize(stress(txt))==normalize(unwrap(txt))
 return q
def rotate(lines,seed):
 universe=sorted(set(x for z in lines for x in z))
 if len(universe)<2:return lines
 # Permute token->provenance, preserving the incidence graph and all distinct unigrams.
 sh=sorted(universe,key=lambda t:sha((seed+':'+t).encode()))
 d=dict(zip(universe,sh))
 return tuple(tuple(d[t] for t in x) for x in lines)
def readsource(ar,commit,files):
 filelist=set(p for p in files if safe(p));seen={};budget=0
 with tarfile.open(ar,'r:gz') as tf:
  for item in tf:
   root,_,p=item.name.partition('/')
   assert root.endswith('-'+commit) and '..' not in p.split('/') and not p.startswith('/')
   if p not in filelist or not item.isfile() or item.size>3000000:continue
   budget+=item.size;assert budget<150000000
   assert p not in seen
   raw=tf.extractfile(item).read()
   seen[p]=parse(raw)
 return [seen.get(p,([],Counter())) for p in files]
CACHE={}
def parse(raw):
 h=sha(raw)
 if h not in CACHE:
  text=raw.decode('utf-8','replace')
  lines=[words(t) for t in text.splitlines()]
  bag=Counter(t for line in lines for t in line)
  CACHE[h]=(lines,bag)
 return CACHE[h]

def encode(lines,corpus,seed):
 # Projection is local to a single issue and source pool. No labels or across-task statistics.
 n=len(corpus);q=set(t for line in lines for t in line)
 df=Counter(t for _,idx in corpus for t in q&idx.keys())
 weight={t:math.log((n+1)/(ct+.5)) for t,ct in df.items()}
 def mass(hit):return sum(weight[t] for t in sorted(hit))/10
 def peak(it):return max(it,default=0.)
 avg=sum(sum(idx.values()) for _,idx in corpus)/n or 1.
 blocks=[];single=[];ordered=[];pairs=[];adj=[]
 for rows,bag in corpus:
  # Contiguous 12-line blocks, not AST or execution evidence.
  blocks.append([set(t for row in rows[k:k+12] for t in row if t in q) for k in range(0,len(rows),12)])
  single.append([q.intersection(row) for row in rows if q.intersection(row)])
  pair=set((a,b) for row in rows for a,b in zip(row,row[1:]) if a!=b and a in q and b in q)
  ordered.append(pair)
  adj.append({tuple(sorted(z)) for z in pair})
  pairs.append({z for b in blocks[-1] for z in combinations(sorted(b),2)})
 pdocs=Counter(z for v in pairs for z in v)
 freq=Counter(t for line in lines for t in set(line))
 sw=rotate(lines,seed)
 def pairgeom(g):
  qp={(a,b) for line in g for a,b in zip(line,line[1:]) if a!=b}
  both={tuple(sorted(z)) for z in qp}
  # Basis shared by all ordered-pair arms, including the unordered proximity control.
  return qp,both
 qp,both=pairgeom(lines);qps,boths=pairgeom(sw)
 def qualify(g):
  # Independent witnesses: each token is in a disjoint set of issue lines.
  loc=defaultdict(set)
  for u,line in enumerate(g):
   for t in line:loc[t].add(u)
  return loc
 loc=qualify(lines);slo=qualify(sw)
 def pairvec(P):
  t=set(x for z in P for x in z)
  return [mass(t),math.log1p(len(P))/3,peak(mass(z) for z in P),int(bool(P))]
 def deletion(g,hit):
  # Exact lower envelope after deleting the identifying words of the most damaging line.
  losses=[mass(hit.intersection(l)) for l in g]
  return max(0.,mass(hit)-peak(losses))
 def unique_deletion(hit,g):
  # Delete one line occurrence, preserving words backed elsewhere.
  return max(0.,mass(hit)-peak(mass({t for t in hit.intersection(l) if freq[t]==1}) for l in g))
 def pairwise(g,hit,blk):
  pairsets=[{z for z in combinations(sorted(b),2) if not g[z[0]]&g[z[1]]} for b in blk if len(b)>=2]
  return [peak(mass(set(x for z in sets for x in z)) for sets in pairsets),peak(math.log1p(len(sets))/3 for sets in pairsets),peak(peak(mass(z) for z in sets) for sets in pairsets),int(any(pairsets))]
 out=[]
 for k,((rows,bag),blk,sl) in enumerate(zip(corpus,blocks,single)):
  hit=q.intersection(bag)
  norm=.25+.75*sum(bag.values())/avg
  bm=sum(weight[t]*2.2*bag[t]/(bag[t]+1.2*norm) for t in sorted(hit))/20
  simple=[int(bool(rows)),math.log1p(sum(bag.values()))/10,bm,mass(hit),peak(mass(b) for b in blk),peak(mass(b) for b in sl),peak(mass(hit.intersection(l)) for l in lines),mass({t for t in hit if df[t]==1})]
  weak=pairvec(pairs[k]&both)
  adjacent=pairvec(adj[k]&both)
  seq=pairvec(ordered[k]&qp)
  rev=pairvec(ordered[k]&{(b,a) for a,b in qp})
  rot=pairvec(ordered[k]&qps)
  brief=[b for b in blk if b]
  mask=lambda g:[deletion(g,hit),peak(deletion(g,b) for b in brief),sum(deletion(g,b) for b in brief)/max(1,len(brief)),int(any(deletion(g,b)>1.e-8 for b in brief))]
  leave=[unique_deletion(hit,lines),peak(unique_deletion(b,lines) for b in brief),sum(unique_deletion(b,lines) for b in brief)/max(1,len(brief)),int(any(unique_deletion(b,lines)>1.e-8 for b in brief))]
  support={z for z in pairs[k] if min(df[t] for t in z)>1}
  unique={z for z in support if pdocs[z]==1}
  disjoint=lambda cand,m:{z for z in cand if m[z[0]].isdisjoint(m[z[1]])}
  allcross=pairvec(disjoint(support,loc)); general=pairvec(unique)
  proof=pairvec(disjoint(unique,loc)); placebo=pairvec(disjoint(unique,slo))
  vals=dict(lex=simple,bag=weak,adj=adjacent,seq=seq,rev=rev,rot=rot,
            mask=mask(lines),sham=mask(sw),loo=leave,
            pairs=pairvec(support),cross=allcross,uniq=general,proof=proof,placebo=placebo)
  out.append({k:[round(v,7) for v in a] for k,a in vals.items()})
 return out

def main(root,pack,archives,meta,digest,part,mod,j):
 ids=cohort(root);assert part in ['dev','check'] and mod>0 and 0<=j<mod
 inp=[i for i in ids if dev(i)==(part=='dev')][j::mod]
 pool=read(root/'pool.jl');old=read(root/'source.jl');fields=read(root/'fields.jl')
 blobs=json.loads((root/'lineage.json').read_text());assert blobs['commit']==PIN
 provenance={Path(k).name:val for k,val in blobs['inputs'].items() if k.endswith('.json.gz')}
 # Only the three public metadata fields are used, never historical target flags.
 routes={i:(z.get('base_commit',z.get('commit')),z['snapshot_id']) for i,z in read(meta).items() if i in inp}
 arcsha={i:x['sha256'] for path in sorted(digest.glob('doc-*.jl')) for i,x in read(path).items() if i in inp}
 assert set(routes)==set(arcsha)==set(inp)
 rows=[]
 for idx,i in enumerate(inp):
  assert re.fullmatch(r'[a-zA-Z0-9_-]+',i)
  fs=pool[i]['files'];obj=pool[i]['obs'];n=len(fs)
  assert n==len(set(fs))==len(obj)==len(old[i]['x'])==len(fields[i]['x']) and 10<=n<=50
  f=pack/(i+'.json.gz');raw=f.read_bytes()
  assert hashlib.sha1(b'blob %d\0'%len(raw)+raw).hexdigest()==provenance[f.name]
  packet=json.loads(gzip.decompress(raw))
  commit,snap=routes[i]
  assert packet['iid']==i and packet['snapshot_id']==snap
  issue=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue']
  lines=stresscheck(issue)
  tgz=archives/(i+'.tgz');assert sha(tgz.read_bytes())==arcsha[i]
  C=readsource(tgz,commit,fs)
  projected=encode(lines,C,key(i))
  for k,o in enumerate(projected):
   mr,four,*_=obj[k][0];s=old[i]['x'][k]
   o['prior']=rk(k+1)+rk(mr)+rk(four)+s[0]+s[1]
   o['fields']=fields[i]['x'][k];o['role']=s[2]
  rows.append(dict(id=key(i),repo=sha(i.split('__')[0].encode())[:8],fold=code('file-fold-v1:'+i)%5,part=part,
                   width=n,source=sum(bool(a) for a,b in C),txt_changed=int(issue!=unwrap(issue)),
                   data=projected))
  if idx%10==0:print(part,j,idx,len(inp),flush=True)
 r=write(Path('features-'+part+'-'+str(j)+'.jl'),rows)
 print(part,j,'projected',len(rows),r)
if __name__=='__main__':
 assert not sys.flags.optimize
 main(*(Path(v) for v in sys.argv[1:6]),sys.argv[6],*map(int,sys.argv[7:]))
