"""R1 score after blind-to-answer selector file sealed. Requires only derived ranks and the existing labels."""
import sys,json,hashlib
from pathlib import Path as P
from collections import Counter
def read(path):return {r['iid']:r for r in map(json.loads,open(path))}
def sha(path):return hashlib.sha256(P(path).read_bytes()).hexdigest()
def calc(d,labels):
 asserts=set(d)
 for i,r in d.items():
  assert not set(r['entry'])&set(r['files'])
  assert len(set(r['entry']))==10 and all(len(set(a))==len(a)==5 for a in r['a'].values())
  t=labels[i]['gold'];j=r['files'].index(t) if t in r['files'] else -1
  flags={k:int(t in r['entry'] or j in a) for k,a in r['a'].items()}
  flags['any_direct']=int(t in r['entry'] or str(j) in r['features']);flags['any_rank']=int(t in r['entry'] or j>=0)
  r['x']=flags
 o={}
 for split in ('all','discovery','audit'):
  chunk=[r for r in d.values() if split=='all' or split==r['split']]
  out={'n':len(chunk),'hits':dict(sum((Counter(r['x']) for r in chunk),Counter())),'differences':{}}
  for k in chunk[0]['a']:
   out['differences'][k]=dict(changed=sum(set(r['a'][k])!=set(r['a']['original']) for r in chunk),full_changed=sum(set(r['a'][k])!=set(r['a']['full']) for r in chunk),full_gain=sum(r['x'][k]<r['x']['full'] for r in chunk),full_loss=sum(r['x'][k]>r['x']['full'] for r in chunk))
  o[split]=out
 return o
if __name__=='__main__':
 for f in ('protocol.sha256','sealed.sha256'):
  for line in P(f).read_text().splitlines():
   h,n=line.split();assert sha(n)==h
 d=read('R1.local.jsonl'); assert len(d)==263
 labels=read(sys.argv[1]);assert set(d)==set(labels)
 result=calc(d,labels)
 print(json.dumps(result,ensure_ascii=False))

