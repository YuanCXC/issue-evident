"""T8: only projected ranks and pre-fix action indicators plus frozen historical decisions."""
from pathlib import Path
from collections import Counter,defaultdict
import json,hashlib
def dump(r):return json.dumps(r,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def rows(p):return list(map(json.loads,Path(p).read_bytes().splitlines()))
def score_inputs(r):
 O=set(r['original']);T=set(r['base']);V=r['victim']
 assert len(O)==len(T)==10 and len(T-O)<=1 and V in O
 J=set(range(len(r['pos'])))-O-set(r['old_eligible'])
 assert not J&T
 pos=lambda j:(-r['pos'][j][1],-r['pos'][j][0],-j)
 def arms(scores):
  pools=sorted(scores)
  if not scores:return dict(pool=[],actions=[])
  actions=[max(scores,key=lambda j:(scores[j][k],*pos(j)))for k in range(len(scores[pools[0]]))]
  return dict(pool=pools,actions=actions)
 # Q: re-open an otherwise ineligible residual if its operation relevance jumps
 # when the Issue evidence changes, not just if it ranks highly everywhere.
 roles=defaultdict(list)
 for c in r['op']:roles[c['kind']].append(c)
 Q={};S={}
 for j in J:
  gains=[];br=[];tr=[];tot=[]
  for items in roles.values():
   allv=[p['beh'].get(str(j))for p in items]
   tot.extend([1/a for a in allv if a])
   if len(items)!=2:continue
   h,q=sorted(items,key=lambda o:o['line'])
   if h['line']==q['line']:continue
   a=h['beh'].get(str(j));b=q['beh'].get(str(j))
   title=1/a if a else 0;quote=1/b if b else 0
   if b and b<=5 and quote>title:
    gains.append(quote-title);br.append(quote);tr.append(title)
  if gains:Q[j]=[max(gains),max(br),max(tr),max(tot),0]
  st=[x for x in r['state'] if x[0]==j]
  if st:
   others=(max(x[3]for x in st),max(x[2]for x in st),len({x[1]for x in st}))
   S[j]=[(max(x[4]for x in st),*others),others,len(st),0]
 return dict(iid=r['iid'],Q=arms(Q),S=arms(S))
def save(name,s):
 p=Path(name)
 if p.exists():assert p.read_bytes()==s
 else:p.write_bytes(s)
if __name__=='__main__':
 X=rows('inputs.jsonl');assert len(X)==291
 Y=list(map(score_inputs,X))
 save('offers.jsonl',''.join(dump(x)+'\n'for x in Y).encode())
 save('sealed.json',(dump({k:sha(k)for k in ['PLAN.md','inputs.jsonl','t8.py','offers.jsonl']})+'\n').encode())
 for a in ('Q','S'):
  p=[r[a]for r in Y if r[a]['actions']]
  print(a,'active',len(p),'fork',sum(y['actions'][0]!=y['actions'][1] for y in p))
