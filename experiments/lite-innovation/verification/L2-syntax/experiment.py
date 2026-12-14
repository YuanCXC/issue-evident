"""L2: original card + verified static continuation. No execution. Python 3.12."""
import sys,ast,io,tokenize,itertools,zlib,gzip,json,re,hashlib,warnings
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from project import load,source,scan,verify,parse,sha,line,gid,func,P194,P200,P214,PIN,BLOBS
MODES=['full','prefix','common','char','drop','fill']
LIMIT=64
def vi(n):
 b=bytearray()
 while n>127:b.append(128+n%128);n>>=7
 b.append(n);return bytes(b)
def packed(b):return vi(len(b))+b
def signature(a,visible):
 fn,names,strings=a
 assert fn is not None
 return (fn.name,fn.lineno,tuple(sorted((k,tuple(sorted(v))) for k,v in names.items())),
   tuple(sorted((text,tuple(sorted(rows))) for text,rows in strings)),tuple(i for i in visible if fn.lineno<=i<=fn.end_lineno))
def closure(prefix):
 """Standard generic syntax fillers computed from open delimiters, indentation and no issue facts."""
 pair={'(':')','[':']','{':'}'};S=[]
 try:
  stream=tokenize.generate_tokens(io.StringIO(prefix).readline)
  for tok in stream:
   if tok.type!=tokenize.OP:continue
   s=tok.string
   if s in pair:S.append(pair[s])
   elif S and S[-1]==s:S.pop()
 except (SyntaxError,tokenize.TokenError,IndentationError):pass
 closes=''.join(reversed(S))
 last=prefix.rstrip().split('\n')[-1];indent=len(last)-len(last.lstrip(' '))
 tails={'','0','pass',chr(34)*3,chr(39)*3}
 for begin in ('','0'):
  tails.update([begin+closes,begin+closes+':0',begin+closes+':pass'])
 for n in sorted({1,4,8,12,16,20,indent+1,indent+4}):
  tails.update([' '*n+'0',' '*n+'pass',' '*n+'except:pass'])
 return sorted(tails,key=lambda x:(len(x.encode()),x))
def size(s):return len(s.encode())
def reduce(start,check,how):
 """64 extra candidate parse budget per card. drop vs fill differ only in admitted replacements."""
 seen={start};args=[0];cur=start
 def attempt(t):
  if t in seen or size(t)>=size(cur) or args[0]>=LIMIT:return False
  seen.add(t);args[0]+=1
  return check(t)
 if how=='char':
  p=0
  while p<len(cur) and args[0]<LIMIT:
   t=cur[:p]+cur[p+1:]
   if attempt(t):cur=t
   else:p+=1
  return cur,args[0]
 edits=('',) if how=='drop' else ('','0',')',']','}',':0',' ')
 k=2
 while cur and args[0]<LIMIT:
  w=(len(cur)+k-1)//k;changed=False
  for p in range(0,len(cur),w):
   for atom in edits:
    t=cur[:p]+atom+cur[p+w:]
    if attempt(t):cur=t;changed=True;break
   if changed:break
  if changed:k=max(2,k-1)
  elif w<=1:break
  else:k=min(2*k,len(cur))
 return cur,args[0]
def decode_packet(buf,c,known):
 p=1
 def take():
  nonlocal p
  x=0;mult=1
  while True:
   t=buf[p];p+=1;x+=(t%128)*mult
   if t<128:return x
   mult*=128
 def chunk():
  nonlocal p
  n=take();p+=n;return buf[p-n:p].decode()
 lo=take();hi=take()
 part=[known[j] if j in known else chunk() for j in range(lo,max(known)+1)]
 tail=chunk()
 assert p==len(buf)
 return lo,hi,'\n'.join([*part,tail])
def skip(reas,cost,src=None):
 b=b'F'+vi(cost)
 return dict(reason=reas,bytes=[len(b)+cost]*len(MODES),static=[0]*len(MODES),reduction=[0,0,0],shared=0,visible=0,uncharged=0),None if src is None else [b+src.encode()]*len(MODES)
def candidate(c,facts,d,src):
 visible=sorted(set(c['source_lines']));known={int(m[1]):m[2] for l in c['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',l))}
 measured=scan(d,c)
 for f in facts:assert verify(measured,tuple(f['fact']))==f['lines']
 fn=measured[0];lines=src.splitlines();sz=size(src)
 def fail(w):return skip(w,sz,src)
 if fn is None:return fail('unresolved')
 a,b=fn.lineno,fn.end_lineno
 if not visible or visible[0]<a or visible[-1]>b:return fail('outside')
 if set(known)!=set(visible) or any(known[n]!=lines[n-1] for n in visible):return fail('literal_diff')
 hi=visible[-1];base='\n'.join(lines[a-1:hi])+'\n'
 # Bound function identity, span and visible lines survive. Hidden tail never becomes a visible row.
 expected=signature(measured,visible);qual=c['key'][1].replace('.<locals>.','.')
 def matches(function_text):
  wrap=function_text[0].isspace()
  try:
   tree=ast.parse(('if 1:\n' if wrap else '')+function_text)
   body=tree.body[0].body if wrap else tree.body
   if len(body)!=1 or not isinstance(body[0],func):return False
   node=ast.increment_lineno(body[0],a-1-int(wrap))
   now=scan({qual:[node]},c)
   return signature(now,visible)==expected
  except (SyntaxError,ValueError,RecursionError,IndexError,AttributeError):return False
 guard=lambda t:matches(base+t)
 tail='\n'.join(lines[hi:b])
 if not guard(tail):return fail('slice_parse')
 share=1;initial='';found=False
 for n in range(hi,b+1):
  x='\n'.join(lines[hi:n]);share+=1
  if guard(x):initial=x;found=True;break
 assert found
 best=initial
 if best:
  for z in closure(base):
   if size(z)>=size(best):break
   share+=1
   if guard(z):best=z;break
 rec=[tail,initial,best];tests=[]
 for m in MODES[3:]:
  t,calls=reduce(best,guard,m);tests.append(calls);rec.append(t)
 headers=vi(a)+vi(b)+b''.join(packed(lines[k-1].encode()) for k in range(a,hi+1) if k not in known)
 out=[];tags=[]
 for residual in rec:
  original=(not residual or residual==tail or tail.startswith(residual+'\n'))
  blob=(b'R' if original else b'S')+headers+packed(residual.encode())
  lo,last,text=decode_packet(blob,c,known)
  assert (lo,last)==(a,b) and matches(text)
  assert all(text.split('\n')[j-a]==known[j] for j in known)
  out.append(blob);tags.append(int(not original))
 vals=[len(v) for v in out]; assert max(vals)==vals[0]
 return dict(reason='parsed',bytes=vals,static=tags,reduction=tests,shared=share,visible=len(known),uncharged=sum(size(t) for t in known.values())),out
class Compress:
 def __init__(self):
  self.writers=[zlib.compressobj(9) for _ in MODES];self.bytes=[0]*len(MODES)
 def add(self,packets,fixed):
  for k,z in enumerate(self.writers):self.bytes[k]+=len(z.compress(packets[k])) if packets else fixed
 def close(self):return [self.bytes[k]+len(z.flush()) for k,z in enumerate(self.writers)]
def main(runs,down,docs,pool,out):
 src=load(down/'cases.jl',('repo','commit','snapshot_id'));spl=load(pool,('split','skip'),src)
 dig={}
 for p in sorted(docs.glob('doc-*.jl')):dig.update(load(p,('sha256',),src))
 assert len(src)==263 and src.keys()==dig.keys()==spl.keys()
 for path,h in BLOBS.items():assert gid(runs/path)==h
 ix=load(runs/P200,('extra',),src);audit=load(runs/P214,('facts',),src)
 out.mkdir(parents=True,exist_ok=True)
 compressed={k:Compress() for k in ('discovery','audit','all')}
 rows=[];ledger=[];stats=Counter()
 for no,i in enumerate(sorted(src)):
  if no%40==0:print('task',no,flush=True)
  r=src[i];assert not spl[i]['skip'] and re.fullmatch('[a-zA-Z0-9_.-]+',i)
  blob=(runs/P194/(i+'.json.gz')).read_bytes();z=json.loads(gzip.decompress(blob)); assert z['snapshot_id']==r['snapshot_id'] and z['iid']==i
  lib=z['library']+ix[i]['extra'];facts=audit[i]['facts']
  paths={lib[int(j)]['key'][0] for j in facts}
  lengths,sources=source(down/(i+'.tgz'),r['commit'],dig[i]['sha256'],paths)
  ds={k:parse(v) for k,v in sources.items()};result=[]
  for j,fs in facts.items():
   c=lib[int(j)];p=c['key'][0]
   if p in sources:
    stats['checked_atoms']+=len(fs)
    item,buf=candidate(c,fs,ds[p],sources[p])
   else:
    stats['historical_atoms']+=len(fs)
    item,buf=skip('metadata_only',lengths[p])
   item['n']=len(fs)
   for g in ('all',spl[i]['split']):compressed[g].add(buf,item['bytes'][0])
   result.append(item);stats[item['reason']]+=1
  key=sha(i.encode())[:16];ledger.append([key,sha(blob),dig[i]['sha256']])
  rows.append(dict(id=key,repo=r['repo'],split=spl[i]['split'],cards=result))
  if no%80==0:print('statuses',stats,flush=True)
 raw=''.join(map(line,rows)).encode()
 pkg=dict(commit=PIN,summary=dict(stats),packets_sha256=sha(line(ledger).encode()),rows_sha256=sha(raw),modes=MODES,zlib={g:o.close() for g,o in compressed.items()})
 (out/'cases.jsonl').write_bytes(raw);(out/'projection.json').write_text(json.dumps(pkg,indent=2,sort_keys=True)+'\n')
 print(pkg)
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
