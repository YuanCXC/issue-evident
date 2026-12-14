"""B1. Offline static retrieval only; no target imports, network or labels."""
from __future__ import annotations
import ast, concurrent.futures, gzip, hashlib, io, json, keyword, math, os
from pathlib import Path
import random, re, sys, tarfile, tokenize, warnings
from collections import Counter, defaultdict
warnings.simplefilter('ignore',SyntaxWarning)
REV='e136f62d289b4b92af3a233667f77d8f6e83e987'
COHORT='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
TREE='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
QHASH='e1ac59a6d9f786e5d29324f23ea0182b4668b47bd8e6ad6f7b1af92dd9219d48'
ACHASH='1e5dc94ed33b1e39d41b0309914cece173d74141c23d339d713a888014294c9e'
THASH='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
S3='runs/s3-function-locator/'
D=S3+'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
E=S3+'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P=S3+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
INT=S3+'168-s3-string-ids/20261203T143256-pilot/interface.json'
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def h(b):return hashlib.sha256(b).hexdigest()
def check(p,digest):
 b=p.read_bytes()
 assert h(b)==digest
 return b
def blob(p,digest):
 b=p.read_bytes()
 assert hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()==digest
 return b
def provenance(cohort,tree):
 cases=json.loads(check(cohort,COHORT))
 assert Counter(x['split']for x in cases.values())==dict(discovery=177,audit=86)
 t=json.loads(tree.read_bytes())
 assert t['sha']==REV and not t['truncated']
 pins={q['path']:q['sha']for q in t['tree'] if q['type']=='blob'}
 assert h(js(sorted(pins.items())).encode())==TREE
 return cases,pins
def table(b,cases,fn):
 out={}
 for ln in b.splitlines():
  x=json.loads(ln)
  if x['iid'] in cases:
   assert x['iid'] not in out
   out[x['iid']]=fn(x)
 assert cases.keys()==out.keys()
 return out
def cohort_order(cases):return sorted(cases,key=lambda i:h(('b1rows/'+i).encode()))
def hide_order(iid,n):
 perm=list(range(n));random.Random('b1-local/'+iid).shuffle(perm)
 return perm
def root_group(cases,iid):
 return sorted({x['repo'] for x in cases.values()},key=lambda r:h(('b1group/'+r).encode())).index(cases[iid]['repo'])

# Q's normalization policy. Each matching source identifier is counted once per occurrence.
RX=re.compile(r'[A-Za-z_]\w*',re.ASCII)
STOP=set(keyword.kwlist)|set('self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following'.split())
def words(s):
 return {a for w in RX.findall(s.lower().replace('-','_')) if len(a:=w.strip('_'))>=3 and a not in STOP}
SKIP=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)')
def safe(p):
 return p.endswith('.py') and not SKIP.search(p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def render(c,pos):
 rows=[(int(m[1]),m[2])for line in c['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',line))]
 assert c['source_lines']==[r[0]for r in rows] and rows
 return dict(id='LOC_'+chr(65+pos),path=c['key'][0],qname=c['key'][1],lines=c['source_lines'],source='\n'.join(r[1]for r in rows))
def count(s):return len(TOK.encode(s,add_special_tokens=False).ids)
def costs(c):return [len(c['lines']),count(c['source']),count(js(c))]
def meter(iid,issue,lib,tab):
 cards=[render(lib[j],i)for i,j in enumerate(tab)]
 random.Random('198-source-final-'+iid).shuffle(cards)
 m=IFACE['instruction']+js(dict(issue=issue,candidates=cards))
 return h(m.encode()),count(HEADER+m+END)
def batches(lib,n,q):
 keys=[tuple(v['key'])for v in lib]
 index={k:j for j,k in enumerate(keys[:n])}
 assert len(index)==n and set(index)==set(keys)
 by=[[] for _ in index]
 for j,k in enumerate(keys):by[index[k]].append(j)
 union=[words(k[1])|words('\n'.join(lib[j]['text'].split('\n',1)[1]for j in by[i]))for i,k in enumerate(keys[:n])]
 freq=Counter(t for a in union for t in a&q)
 rare={t for t,v in freq.items()if v<=max(4,n//10)}
 lids=[index[k]for k in keys]
 return keys[:n],lids,by,union,rare
def legal(lib,jslots,seat,limit,rare):
 choices=[]
 for j in jslots:
  c=render(lib[j],seat)
  if len(c['lines'])>limit[0]:continue
  v=words(c['source'])|words(c['qname'])
  choices.append((-len(v&rare),-len(c['lines']),j,c,v))
 for _,_,j,c,v in sorted(choices):
  if count(js(c))<=limit[2] and count(c['source'])<=limit[1]:
   return j,v,frozenset(c['lines'])
 return None

FN=ast.FunctionDef,ast.AsyncFunctionDef
NESTED=(*FN,ast.ClassDef,ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)
def parse(src):
 text=src.decode(tokenize.detect_encoding(io.BytesIO(src).readline)[0])
 lines=text.replace('\r\n','\n').replace('\r','\n').split('\n')
 root=ast.parse(text);db=defaultdict(list)
 def walk(node,p):
  if isinstance(node,(*FN,ast.ClassDef)):
   p=(*p,node.name)
   if isinstance(node,FN):db[node.name].append(('.'.join(p),node))
  for ch in ast.iter_child_nodes(node):walk(ch,p)
 walk(root,())
 return lines,db
def bind(lines,db,k,cards):
 q=k[1];lo=10**8;hi=0
 for c in cards:
  lo=min(lo,min(c['source_lines']));hi=max(hi,max(c['source_lines']))
  for s in c['text'].split('\n'):
   m=re.fullmatch(r'(\d+): (.*)',s)
   if m and not (1<=int(m[1])<=len(lines) and lines[int(m[1])-1]==m[2]):return
 found=[f for name,f in db[q.split('.')[-1]] if (name==q or name.endswith('.'+q))and f.lineno<=lo<=hi<=f.end_lineno]
 if len(found)==1:return found[0]
def statement_features(fn,query):
 # The lexical owner is a direct suite. Headers own their expressions, not their descendants.
 args=fn.args
 declared={n.arg for n in [*args.posonlyargs,*args.args,*args.kwonlyargs,args.vararg,args.kwarg]if n}
 banned={'self','cls'};rows=[];suite_count=0
 first=fn.body[0]
 doc=first if isinstance(first,ast.Expr)and isinstance(first.value,ast.Constant)and isinstance(first.value.value,str)else None
 def suite(body):
  nonlocal suite_count
  suite_count+=1;s=suite_count
  for z in body:
   if z is doc or isinstance(z,NESTED):continue
   lo=hi=z.lineno;desc=[];todo=[z];keys=set();tf=Counter();token_count=0
   while todo:
    n=todo.pop()
    if n is not z and isinstance(n,(*NESTED,ast.stmt,ast.ExceptHandler,ast.match_case)):continue
    if n is not z:hi=max(hi,getattr(n,'end_lineno',None) or lo)
    atom=None
    if isinstance(n,ast.Name):
     keys.add(n.id);atom=n.id
     if isinstance(n.ctx,ast.Store):declared.add(n.id)
    elif isinstance(n,ast.Attribute):
     atom=n.attr
     if isinstance(n.value,ast.Name)and n.value.id in ('self','cls'):keys.add(n.value.id+'.'+n.attr)
    elif isinstance(n,ast.keyword):atom=n.arg
    elif isinstance(n,ast.Constant)and isinstance(n.value,str):atom=n.value
    elif isinstance(n,(ast.Global,ast.Nonlocal)):banned.update(n.names)
    if atom:
     ws=words(atom);token_count+=len(ws);tf.update(ws&query)
    todo.extend(ast.iter_child_nodes(n))
   for attr,val in ast.iter_fields(z):
    if not isinstance(val,list)or not val:continue
    if isinstance(val[0],ast.stmt):desc.append(val)
    elif isinstance(val[0],(ast.ExceptHandler,ast.match_case)):desc.extend(a.body for a in val)
   if not desc:hi=z.end_lineno
   rows.append((lo,hi,s,keys,tf,token_count))
   for nested in desc:suite(nested)
 suite(fn.body);valid=declared-banned
 bag=Counter();total=0;events=[]
 for lo,hi,s,keys,tf,c in rows:
  bag.update(tf);total+=c
  events.append((lo,hi,s,{x for x in keys if x in valid or '.' in x},frozenset(tf)))
 return fn.end_lineno-fn.lineno+1,events,bag,total
def index(iid,meta,keys,by,lib,q,ct):
 target=ARCH/(iid+'.tgz');assert target.stat().st_size<80000000
 raw=check(target,meta['archive']);ct['archives']+=1
 files=defaultdict(list);db={}
 for r,k in enumerate(keys):
  if safe(k[0]):files[k[0]].append(r)
  else:ct['filtered']+=1
 seen=set();size=0
 with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as tar:
  for o in tar:
   root,_,p=o.name.partition('/')
   assert root==meta['repo'].split('/')[-1]+'-'+meta['commit'] and '..' not in p.split('/')and not p.startswith('/')
   if p not in files or not o.isfile()or o.size>4000000:continue
   assert not o.issym() and not o.islnk() and p not in seen
   seen.add(p);size+=o.size;assert size<=180000000
   try:lines,lookup=parse(tar.extractfile(o).read())
   except (SyntaxError,ValueError,LookupError,RecursionError,UnicodeError):
    ct['parse_skips']+=1;continue
   ct['files']+=1
   for r in files[p]:
    f=bind(lines,lookup,keys[r],[lib[j]for j in by[r]])
    if f is None:ct['ambiguous']+=1;continue
    db[r]=statement_features(f,q)
   if len(seen)==len(files):break
 ct['definitions']+=len(db);ct['length_gt8']+=sum(v[0]>8 for v in db.values())
 ct['statements']+=sum(len(v[1])for v in db.values())
 return db

ARMS=('B1','scatter','no_suite','no_state','free_pair','any_visibility','visible_only','nearest',
      'whole_idf','bm25','bm25_b0','window8','suite8','two8','two_any')
HIST=('D','S','near2','interval2','Q','Qfree','ACalt')
def evidence(row,visible,all_visible,idf,average):
 # Post all evidence to a single owner. The pair rank is the sum of two distinct
 # atom IDFs, with a deterministic strongest pair; no extra vote for many regions.
 length,seq,bag,wc=row
 (j,old,lines)=visible
 def mass(a):return round(math.fsum(idf[w]for w in sorted(a)),9)
 def bm(b):
  return round(math.fsum(idf[w]*2.2*bag[w]/(bag[w]+1.2*(1-b+b*wc/average))for w in sorted(bag)),9)
 out={a:0.0 for a in ARMS}
 out.update(whole_idf=mass(bag),bm25=bm(.75),bm25_b0=bm(0))
 def add(label,v):out[label]=max(out[label],v)
 def pairs(x,y,restrict=frozenset()):
  for left in sorted(x-restrict):
   for right in sorted(y-restrict):
    if left!=right:
     yield round(idf[left]+idf[right],9),left,right
 def fresh(a,b):return a not in old or b not in old
 chosen=None;missing_all=False;strongest=False
 # Sliding an 8-physical-line aperture: all atoms in a statement are owned
 # by that statement, admitted only if its entire span falls inside.
 ev=[(pos,*v)for pos,v in enumerate(seq)if v[4]]
 for i,(pos,a,b,s,k,x)in enumerate(ev):
  window=set();local=set()
  for p0,c,d,t,m,y in ev[i:]:
   if c-a>=8:break
   if d-a<8:
    window.update(y)
    if t==s:local.update(y)
  add('window8',mass(window));add('suite8',mass(local))
  for val,u,v in pairs(window,window):
   if fresh(u,v):add('two8',val)
  if length<=8:continue
  for p1,c,d,t,m,y in ev[i+1:]:
   near=max(b,d)-a<8
   together=near and t==s
   shared=k&m
   for val,u,v in pairs(x,y):
    if fresh(u,v):
     add('free_pair',val)
     if together:add('no_state',val)
   if not shared:continue
   stop=words(' '.join(l.split('.')[-1]for l in sorted(shared)))
   for val,u,v in pairs(x,y,stop):
    if together:
     add('any_visibility',val)
     if all(ln in lines for ln in (*range(a,b+1),*range(c,d+1)))and u in old and v in old:
      add('visible_only',val)
    if not fresh(u,v):continue
    add('scatter',val)
    if near:add('no_suite',val)
    if p1==pos+1:add('nearest',val)
    if together:
     hidden=(u not in all_visible or v not in all_visible)
     missing_all|=hidden
     if val>out['B1']:
      chosen=(a,b,c,d,len(shared),int(u not in old)+int(v not in old),int(hidden))
      strongest=hidden
     add('B1',val)
 for val,u,v in pairs(set(bag),set(bag)):
  if fresh(u,v):add('two_any',val)
 assert out['scatter']>=out['no_suite']>=out['B1'] and out['free_pair']>=out['no_state']>=out['B1']
 assert out['two_any']>=out['two8']>=out['B1'] and out['any_visibility']>=out['visible_only']
 witness=None
 if chosen:
  a,b,c,d,n,fresh_count,hid=chosen
  witness=[max(b,d)-a+1,c-a,n,fresh_count,int(strongest),int(missing_all),length]
 return out,witness

def run(iid):
 meta=CASES[iid];tag=meta['split'];ct=Counter(issues=1)
 assert tag=='discovery' and re.fullmatch(r'[\w-]+',iid,re.ASCII)
 rel=P+iid+'.json.gz'
 p=json.loads(gzip.decompress(blob(ROOT/rel,PINS[rel])))
 assert p['iid']==iid and p['snapshot_id']==meta['snapshot_id']
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 q=words(issue);old=ORIG[iid];lib=p['library']+EXTRA[iid]
 bound=list(map(tuple,p['bound']));n=len(bound)
 keys,lids,by,union,rare=batches(lib,n,q)
 assert sorted(set(keys))==bound and n==len(keys)
 ids={k:'F'+str(i)for i,k in enumerate(bound,1)}
 assert all(c['id']==ids[tuple(c['key'])]for c in lib)
 perm=hide_order(iid,n)
 def key(j):return perm[lids[j]]
 tab=old['table'];base=[key(j)for j in tab]
 assert len(set(base))==len(base)in (25,26)
 ct.update(width=len(base),keys=n,cards=len(lib))
 qa=Q[iid];aa=AC[iid]
 selected={'S':qa['near'],'near2':qa['two_near'],'interval2':qa['two_interval'],'Q':qa['full'],'Qfree':qa['no_missing'],'ACalt':aa['other_default']}
 verified={};dhash,cap=meter(iid,issue,lib,tab)
 assert dhash==old['sha256']and cap==old['estimate']
 verified[tuple(tab)]=(dhash,cap)
 oldcost={}
 def budget(z):
  if z not in oldcost:oldcost[z]=costs(render(lib[tab[z]],z))
  return oldcost[z]
 def fill(swaps,orig=None):
  fresh=tab.copy();edits=[];used=set()
  for u,j in swaps:
   assert u not in used;used.add(u);fresh[u]=j
   fee=costs(render(lib[j],u));lim=budget(u)
   assert all(x<=y for x,y in zip(fee,lim))
   edits.append([u,key(j),fee,lim])
  assert len(set(lids[j]for j in fresh))==len(base)
  z=tuple(fresh)
  if z not in verified:verified[z]=meter(iid,issue,lib,fresh)
  dig,tok=verified[z];assert tok<=cap
  if orig:assert tok==orig['tokens']and dig==orig['hash']
  return [tok,edits]
 hist={'D':[cap,[]]}
 for name,record in selected.items():hist[name]=fill(record['swaps'],record)
 anchor=selected['Qfree']['swaps'];dual=len(anchor)==2
 ct['dual']+=dual
 corpus=index(iid,meta,keys,by,lib,q,ct)
 freq=Counter(w for v in corpus.values()for w in v[2])
 avg=max(1,sum(v[3]for v in corpus.values())/max(len(corpus),1))
 idf={w:math.log((len(corpus)+1)/(v+.5))for w,v in freq.items()}
 scores={};witness={};legal_cards={}
 if dual:
  first=anchor[0];seat=anchor[1][0];lim=budget(seat)
  assert first==selected['near2']['swaps'][0] and first==selected['S']['swaps'][0]
  reserved={lids[v]for v in tab}|{lids[first[1]]}
  for r in sorted(corpus):
   if r in reserved:continue
   v=legal(lib,by[r],seat,lim,rare)
   if v is None:continue
   legal_cards[r]=v[0]
   sc,cert=evidence(corpus[r],v,union[r],idf,avg)
   scores[r]=sc
   if cert:witness[perm[r]]=cert
  # Q proves the legality of its own contender if included in the source subset.
  qid=lids[anchor[1][1]]
  if qid in corpus:assert legal_cards.get(qid)==anchor[1][1]
  ct['seatable']+=len(legal_cards)
  ct['seatable_long']+=sum(corpus[r][0]>8 for r in legal_cards)
  ct['extra_lex']+=sum(bool(sc['two_any'])for sc in scores.values())
  ct['source_has_oldQ']+=int(qid in corpus)
 ct['activated']+=int(bool(witness));ct['state_regions']+=len(witness)
 ct['strong_hidden_all']+=sum(x[4]for x in witness.values())
 ct['potential_hidden_all']+=sum(x[5]for x in witness.values())
 offers={};trace=hashlib.sha256()
 # For each eligible owner publish the membership bitmask (not text or issue ID).
 # The full numerical ranking fingerprint remains reproducible against trusted inputs.
 bits={}
 for r,sc in scores.items():
  ident=perm[r];mask=sum(1<<j for j,a in enumerate(ARMS) if sc[a]>0)
  bits[ident]=mask
  trace.update(js([ident,[sc[a]for a in ARMS]]).encode())
 for a in ARMS:
  opts=[r for r,v in scores.items()if v[a]>0]
  if not opts:continue
  r=max(opts,key=lambda r:(scores[r][a],scores[r]['whole_idf'],-r))
  made=fill([first,[seat,legal_cards[r]]])
  offers[a]=made
 ct['prompts']+=len(verified)
 return dict(group=root_group(CASES,iid),base=base,hist=hist,offers=offers,
             limits=ct,bits=bits,proof=witness,trace=trace.hexdigest())
def setup(args):
 global ROOT,ARCH,CASES,PINS,Q,AC,ORIG,EXTRA,IFACE,HEADER,END,TOK
 ROOT,ARCH,cohort,tree,q,ac,token,dev=map(Path,args)
 assert __debug__ and sys.version_info[:2]==(3,12)
 if str(dev)!='-':sys.path.insert(0,str(dev.resolve()))
 import tokenizers
 assert tokenizers.__version__=='0.22.1'
 check(token,THASH);TOK=tokenizers.Tokenizer.from_file(str(token))
 cases,PINS=provenance(cohort,tree)
 CASES={i:v for i,v in cases.items()if v['split']=='discovery'}
 Q=table(check(q,QHASH),CASES,lambda x:x['arms'])
 AC=table(check(ac,ACHASH),CASES,lambda x:x['arms'])
 ORIG=table(blob(ROOT/D,PINS[D]),CASES,lambda x:{k:x['arms']['D'][k]for k in ('table','estimate','sha256')})
 EXTRA=table(blob(ROOT/E,PINS[E]),CASES,lambda x:x['extra'])
 IFACE=json.loads(blob(ROOT/INT,PINS[INT]))
 HEADER='<|im_start|>system\n'+IFACE['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
 END='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 return cohort_order(CASES)
if __name__=='__main__':
 ids=setup(sys.argv[1:])
 workers=max(1,min(4,int(os.environ.get('B1_WORKERS',2))))
 with concurrent.futures.ProcessPoolExecutor(workers)as pool:
  for n,r in enumerate(pool.map(run,ids),1):
   print(js(r),flush=True)
   if n%20==0:print('sealed rows',n,file=sys.stderr,flush=True)
 assert n==177

