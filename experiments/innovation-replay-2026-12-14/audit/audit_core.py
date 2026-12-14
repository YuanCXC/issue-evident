"""Read-only evaluator, no imported experiment code. Computationally independent of reported counts."""
from pathlib import Path
import json,hashlib,collections,math,sys,statistics
from fractions import Fraction
from decimal import Decimal
root=Path(__file__).resolve().parent
lab=root.parent
def rows(p):
 with open(p,encoding='utf-8-sig') as f:
  return [json.loads(x) for x in f if x.strip()]
def keys(raw):
 return tuple(tuple(x) for x in raw)
def fixture(name,sha):
 import gzip
 b=gzip.decompress((root/name).read_bytes())
 assert hashlib.sha256(b).hexdigest()==sha
 return json.loads(b)
def fetch():
 if not (root/'raw/gold.jsonl').exists():
  out=fixture('audit_inputs.json.gz','ef88d3c1f4d07a269700cf67c501e0d84245834e0a369b9be91e675aea882521')
  for a in out.values():assert len(a)==299 and set(a)==set(out['gold'])
  return out
 out={}
 for x in json.loads((root/'sources.json').read_text()):
  p=root/'raw'/f"{x['name']}.jsonl"
  if not p.is_file(): raise FileNotFoundError(f'Run python fetch.py first: {p.name}')
  assert hashlib.sha256(p.read_bytes()).hexdigest()==x['sha256']
  r=rows(p)
  out[x['name']]={a['iid']:a for a in r}
  assert len(r)==len(out[x['name']])==299
  assert set(out[x['name']])==set(out['gold'])
 return out
data=fetch()
I=list(data['gold'])
G={i:frozenset(keys(data['gold'][i]['targets'])) for i in I}
C={i:keys(data['baseline'][i]['keys']) for i in I}
T={i:keys(data['terminal'][i]['selected']) for i in I}
R={i:data['gold'][i]['repo'] for i in I}
def anyhits(d,i):return set(d[i])&G[i]
def exact(a,b):
 n=a+b
 return min(1.0,sum(math.comb(n,i) for i in range(min(a,b)+1))*2/(2**n)) if n else None
def score(d,ids=I):
 ids=list(ids)
 single=[i for i in ids if len(G[i])==1]
 multi=[i for i in ids if len(G[i])>1]
 scored=single+multi
 n=sum(len(G[i]) for i in scored)
 hits={i:len(anyhits(d,i)) for i in scored}
 return {'issues':len(ids),'scored':len(scored),'singles':len(single),'multi':len(multi),'targets':n,
         'hits':sum(hits.values()),'single_hits':sum(hits[i] for i in single),
         'multi_complete':sum(hits[i]==len(G[i]) for i in multi),
         'multi_partial':sum(0<hits[i]<len(G[i]) for i in multi),
         'macro_recall':round(float(sum(Fraction(hits[i],len(G[i])) for i in scored)/len(scored)),10) if scored else None,
         'micro_recall':round(sum(hits.values())/n,10) if n else None}
def paired(d,b,ids=I):
 ids=list(ids)
 g=w=l=lost=mixed=0
 rep={}
 for i in ids:
  h1=anyhits(d,i); h0=anyhits(b,i)
  g+=len(h1-h0);lost+=len(h0-h1)
  w+=len(h1)>len(h0);l+=len(h1)<len(h0)
  mixed+=bool(h1!=h0 and len(h1)==len(h0))
  if h1!=h0:
   rep[R[i]]=rep.get(R[i],0)+len(h1)-len(h0)
 return {'issues':len(ids),'changed_members':sum(set(d[i])!=set(b[i]) for i in ids),
  'changed_members_scored':sum(bool(G[i]) and set(d[i])!=set(b[i]) for i in ids),
  'added_targets':g,'lost_targets':lost,'net':g-lost,'better_issues':w,'worse_issues':l,
  'tied_count_changed_hits':mixed,'sign_p_descriptive':exact(w,l),
  'repo_delta':dict(sorted(rep.items()))}
def validate():
 for i in I:
  assert set(T[i])<=set(C[i]),i
  assert len(set(T[i]))==len(T[i])==10,i
  assert len(set(C[i]))==len(C[i]) in (25,26),i
  assert set(keys(data['terminal'][i]['hits']))==anyhits(T,i),i
  assert set(keys(data['candidates'][i]['covered']['D']))==anyhits(C,i),i
  assert T[i]==tuple(C[i][j] for j in data['baseline'][i]['picks']['original']),i
  assert len(C[i])==len(data['exchange'][i]['arms']['D']['table']),i
 stats={'sha':'7674e774490021bcc6aea71b467d92a869484ae2','repos':dict(collections.Counter(R.values())),'widths':dict(collections.Counter(map(len,C.values()))),'target_counts':dict(collections.Counter(map(len,G.values()))),'candidate':score(C),'terminal':score(T)}
 assert stats['candidate']['hits']==236 and stats['terminal']['hits']==208
 assert stats['terminal']['single_hits']==157 and stats['terminal']['multi_complete']==17
 print(json.dumps(stats,indent=2,ensure_ascii=False))
 return stats
def dump(name,payload):
 (root/name).write_text(json.dumps(payload,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
if __name__=='__main__':dump('baseline.json',validate())
