"""SR1 offline preflight. Only stdlib, pinned helper code and local tokenizer; source as data."""
import tokenize,ast,concurrent.futures,hashlib,io,itertools,json,re,sys,tarfile
from collections import Counter,defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(HERE/'PLAN.md')=='0a0aa15d87b70d92daf9dde4d51d33d8bcd801d7296da04038a2991fdd9494ff'
def init(home,eh):
 global s,ix,b,facts
 assert digest(eh/'scan.py')=='420acdd70ff64fa91355219e2fd0b2fbcaf8e2bcda1470de8cf1b61978e558b2'
 sys.path.insert(0,str(eh))
 import scan as s
 ix=s.ix;work=ix.setup(home);b=ix.b
 facts=b.table(b.blob(b.ROOT/b.D,b.PINS[b.D]),{i:1 for i,r in work if not r['guard']},lambda x:set(x['facts']))
 return work
def safe(key):return b.safe(key[0])and not any(ix.BANNED.match(t)for t in key[1].split('.'))
def direct(n,p):
 if isinstance(p,(ast.Compare,ast.UnaryOp,ast.BinOp,ast.BoolOp,ast.Attribute,ast.Subscript)):return True
 return isinstance(p,(ast.If,ast.IfExp,ast.While,ast.Assert))and p.test is n
def body_start(f,lines):
 # Find the signature terminator itself, not the location of the first executable statement.
 # The latter would omit leading comments and include the signature of a one-line function.
 source='\n'.join(lines[f.lineno-1:f.body[0].lineno])+'\n'
 level=0
 for t in tokenize.generate_tokens(io.StringIO(source).readline):
  if t.type!=tokenize.OP:continue
  if t.string in '([{':level+=1
  elif t.string in ')]}':level-=1
  elif t.string==':' and level==0:
   return f.lineno+t.end[0]-1,t.end[1]
 raise AssertionError('unresolved signature boundary')
def features(f,lines,shown,raw):
 if not isinstance(f,ast.FunctionDef):return set()
 args={n.arg:n.lineno for n in (*f.args.posonlyargs,*f.args.args,*f.args.kwonlyargs) if n.arg not in ('self','cls')}
 hits={k for k,v in args.items()if k in raw and v in shown and k in set(b.RX.findall(lines[v-1]))}
 if not hits:return set()
 result={'formal'}
 lo,col=body_start(f,lines)
 def suffix(i):return lines[i-1][col:] if i==lo else lines[i-1]
 visbody={t for i in shown if i>=lo for t in b.RX.findall(suffix(i))}
 missing=hits-visbody
 if not missing:return result
 result.add('pending')
 body='\n'.join(suffix(i) for i in range(lo,f.end_lineno+1))
 if missing&set(b.RX.findall(body)):result.add('text')
 par,nodes=s.columns(f)
 rebound={a for u in f.body for n in ast.walk(u)for a in s.bindnames(n)}
 if '*'in rebound or any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in ('exec','eval','locals','globals','vars')for n in nodes):return result
 allowed=set(args)-rebound
 for u in nodes:
  if not isinstance(u,ast.Name)or not isinstance(u.ctx,ast.Load)or u.id not in allowed:continue
  if u.id in missing:result.add('read')
  if direct(u,par[u]):
   result.add('anyarg')
   if u.id in missing:result.add('full')
 assert not 'full'in result or result>={'read','anyarg','text','pending'}
 return result
def process(arg):
 i,old=arg
 row={'k':old['k'],'g':old['g'],'guard':old['guard']}
 if old['guard']:return row
 pkt=ix.load(i);text=ix.issue(pkt)
 assert not ix.PROTECT.search(text)
 lib=pkt['library']+b.EXTRA[i];q=b.words(text)
 raw={x for x in b.RX.findall(text)if x.lower().strip('_')in q and not ix.BANNED.match(x)}
 keys,lids,by,_,_=b.batches(lib,len(pkt['bound']),q)
 assert sorted(set(keys))==list(map(tuple,pkt['bound']))
 base=b.ORIG[i];orig=base['table'];seen={lids[j]for j in orig};fallback=pkt['fallback']
 assert len(seen)==len(orig)in(25,26)
 assert b.meter(i,text,lib,orig)==(base['sha256'],base['estimate'])
 def locked(pos):
  j=orig[pos];key=keys[lids[j]]
  return pos<max(10,len(fallback)) or j in fallback or str(j)in facts[i] or not safe(key) or re.search(r'(?<!\w)'+re.escape(key[1].split('.')[-1])+r'(?!\w)',text)
 choices=[pos for pos in range(len(orig))if not locked(pos)]
 row.update(width=len(orig),pool=[],bounds=[],pick={},stats={})
 if not choices:return row
 dcost={p:b.costs(b.render(lib[orig[p]],p))for p in choices}
 seat=max(choices,key=lambda p:(dcost[p][0],dcost[p][2],p));caps=dcost[seat]+[base['estimate']]
 row['bounds']=caps
 refs=defaultdict(list)
 for j in orig[:10]:refs[lib[j]['key'][0]].append(min(lib[j]['source_lines']))
 candidates={};byfile=defaultdict(list);num=Counter()
 for j,key in enumerate(keys):
  if j in seen or not safe(key):continue
  num['safe_other']+=1
  if len(lib[j]['source_lines'])>caps[0]:continue
  card=b.render(lib[j],seat);cost=b.costs(card)
  if not all(v<=c for v,c in zip(cost,caps)):continue
  num['local_fit']+=1
  lex=len((b.words(card['source'])|b.words(card['qname'])) &q)
  near=min((abs(min(card['lines'])-r)for r in refs.get(key[0],[])),default=10**8)
  candidates[j]=[lex,near,cost];byfile[key[0]].append(j)
 meta=b.CASES[i];target=b.ARCH/(i+'.tgz')
 assert target.stat().st_size<80000000
 source=b.check(target,meta['archive']);num['archives']+=1
 good={};opened=set()
 with tarfile.open(fileobj=io.BytesIO(source),mode='r:gz')as tf:
  for obj in tf:
   root,_,path=obj.name.partition('/')
   assert root==meta['repo'].split('/')[-1]+'-'+meta['commit'] and '..'not in path.split('/')and not path.startswith('/')
   if path not in byfile or not obj.isfile()or obj.size>4000000:continue
   assert path not in opened and not obj.issym() and not obj.islnk()
   opened.add(path);num['bytes']+=obj.size;num['files']+=1;assert num['bytes']<=180000000
   try:lines,lookup=b.parse(tf.extractfile(obj).read())
   except (SyntaxError,ValueError,LookupError,RecursionError,UnicodeError):num['parse_skip']+=len(byfile[path]);continue
   for j in byfile[path]:
    f=b.bind(lines,lookup,keys[j],[lib[j]])
    if f is None:num['ambiguous']+=1;continue
    num['verified']+=1
    feat=features(f,lines,set(lib[j]['source_lines']),raw)
    lex,near,cost=candidates[j]
    whole=len((b.words('\n'.join(lines[f.lineno-1:f.end_lineno]))|b.words(keys[j][1])) &q)
    good[j]=(feat,lex,whole,near,cost)
   if len(opened)==len(byfile):break
 num['missing']=sum(len(byfile[p])for p in byfile.keys()-opened)
 assert sum(num[z]for z in ('verified','ambiguous','missing','parse_skip'))==num['local_fit']
 queue=sorted(good,key=lambda j:(-good[j][1],j))
 # Local ordinal identifiers only. Do not expose paths, lines, prompt contents or task names.
 remap={j:p for p,j in enumerate(queue)}
 nearorder=sorted(queue,key=lambda j:(good[j][3],remap[j]))
 nearrank={j:k for k,j in enumerate(nearorder)}
 row['pool']=[[sorted(good[j][0]),good[j][1],good[j][2],nearrank[j],good[j][4],None]for j in queue]
 def select(method):
  if method=='whole':order=sorted(queue,key=lambda j:(-good[j][2],remap[j]))
  elif method=='near':order=nearorder
  elif method=='lex':order=queue
  else:order=[j for j in queue if method in good[j][0]]
  for j in order:
   r=remap[j];rec=row['pool'][r]
   if rec[5] is None:
    t=orig.copy();t[seat]=j
    assert t[:10]==orig[:10]and len({lids[z] for z in t})==len(orig)and not locked(seat)and j not in seen
    h,c=b.meter(i,text,lib,t)
    assert h!=base['sha256']
    rec[5]=c;num['metered']+=1
   if rec[5]<=caps[3]:return r
  return None
 full=select('full')
 if full is not None:
  row['pick']['full']=full
  for method in ('pending','text','read','anyarg','lex','whole','near'):
   choice=select(method)
   assert choice is not None
   row['pick'][method]=choice
 row['stats']=dict(num)
 return row
if __name__=='__main__':
 work=init(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for r in pool.map(process,work):print(b.js(r),flush=True)
