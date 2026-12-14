"""Only unlabelled input structure. Only the score module opens the target file."""
import math,functools,time,collections
from collections import Counter,defaultdict
from core import *
from lex import words
SCOPE=frozenset(json.loads(Path('scope_ah.json').read_text()))
DIGEST=json.loads(Path('inputs_ah.json').read_text())
SREF={h:(n,j,f,t) for h,n,j,f,t in map(json.loads,Path('base_S.json').read_text().splitlines())}
assert len(SCOPE)==177 and len(SREF)==130 and SREF.keys()<=SCOPE
def kh(i):return digest('AH|'+i)
def filehash(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def check_file(file):
 for line in Path(file).read_text().splitlines():
  h,p=line.split();assert filehash(p)==h,p
def verify_files():
 check_file('plan.sha256')
 for p,h in DIGEST.items():
  if '/159-' not in p:assert filehash(p)==h,p
def select(p):
 rows={}
 with Path(p).open('r',encoding='utf8') as f:
  for raw in f:
   mat=re.search(r'"iid"\s*:\s*"([A-Za-z0-9_\-]+)"',raw)
   assert mat is not None
   i=mat[1]
   if kh(i) not in SCOPE:continue
   assert i not in rows
   rows[i]=json.loads(raw);assert rows[i]['iid']==i
 assert len(rows)==177 and {kh(i) for i in rows}==SCOPE
 return rows
class Reader(Data):
 def __init__(self):
  self.m=Budget();self.ref=select(P214);self.add=select(P200);self.check=select(P220)
def locked(p,n):
 j=p['table'][n];k=p['base'][n]
 return n<len(p['fallback']) or j in p['fallback'] or str(j) in p['facts'] or bool(re.search(r'(?<!\w)'+re.escape(k[1].rsplit('.',1)[-1])+r'(?!\w)',p['issue']))
def clip(card,n):
 # Only the first n already-visible rows of the unchanged primary excerpt.
 rows=lines(card)[:n];assert len(rows)==n and n>=2
 return dict(key=card['key'],text='\n'.join(str(i)+': '+v for i,v in rows)+'\n',source_lines=[i for i,_ in rows])
def scalar(c,m):return (len(c['lines']),m.count(c['source']),m.count(compact(c)))
def total(rows):return tuple(map(sum,zip(*rows)))
def fits(a,b):return all(x<=y for x,y in zip(a,b))
def show(m,p,slots,proposals):
 table=p['table'].copy();lib=p['lib'].copy()
 for n,(j,cnt) in zip(slots,proposals):
  assert not locked(p,n) and j<len(p['bound']) and p['keys'][j] not in p['base']
  table[n]=len(lib);lib.append(clip(lib[j],cnt))
 assert len(set(tuple(lib[j]['key']) for j in table))==len(table)==len(p['base'])
 h,t=m.meter(p['iid'],p['issue'],lib,table)
 costs=total(scalar(render(lib[table[k]],k),m) for k in slots) if slots else (0,0,0)
 return dict(swaps=[[n,j,cnt] for n,(j,cnt) in zip(slots,proposals)],hash=h,tokens=t,edit=costs)
def archived(p):
 n=len(p['bound']);by=defaultdict(list)
 for j,k in enumerate(p['keys'][:n]):by[k].append(j)
 assert len(by)==n and set(by)==set(map(tuple,p['bound']))
 for j,k in enumerate(p['keys'][n:],n):
  if k in by:by[k].append(j)
 return by
def dictionary(p,by):
 q=words(p['issue']);lib=p['lib']
 freq=Counter()
 for k,ranks in by.items():freq.update(q&(words(k[1])|words('\n'.join(lib[j]['text'].split('\n',1)[1] for j in ranks))))
 n=len(by)
 return {t:round(1_000_000*math.log((n+1)/(1+freq[t]))) for t in sorted(freq) if freq[t]<=max(4,n//10)}
def shown(c):return words(c['qname'])|words(c['source'])
def coverage(cs,weights):
 v={w:set() for w in weights}
 for c in cs:
  for w in shown(c)&weights.keys():v[w].add(c['path'])
 return v
def ref_S(p,m):
 rec=SREF.get(kh(p['iid']))
 if rec is None:return None
 n,j,h,t=rec;assert not locked(p,n)
 idx=p['table'].copy();idx[n]=j
 assert len({p['keys'][a] for a in idx})==len(idx)
 assert m.meter(p['iid'],p['issue'],p['lib'],idx)==(h,t) and t<=p['estimate']
 return n,j
ARMS=('full','no_pool','equal','no_protect','presence','near','interval','lex','order','tight')
