"""Project public frozen records to scoring fields only; create zero-network audit fixtures. Never call model or repository code."""
import hashlib,json,gzip
from pathlib import Path
R=Path(__file__).resolve().parent
def cut(x,names):return {k:x[k] for k in names.split()}
def slimmer(k,x):
 if k=='gold':return cut(x,'iid targets repo snapshot_id')
 if k=='baseline':return dict(cut(x,'iid keys locked'),picks=cut(x['picks'],'original'))
 if k=='terminal':return cut(x,'iid hits selected reference')
 if k=='candidates':return cut(x,'iid covered reference')
 if k=='exchange':
  u=cut(x,'iid original orders')
  for n in ['text_new','checked_new']:u[n]=list(x[n])
  u['arms']={a:dict(cut(q,'table sha256 estimate'),move=cut(q['move'],'old new slot') if q['move'] else None) for a,q in x['arms'].items()}
  return u
 raise ValueError(k)
def verified(p,sha):
 v=p.read_bytes();assert hashlib.sha256(v).hexdigest()==sha
 return [json.loads(s) for s in v.splitlines() if s.strip()]
def save(x,name):
 b=json.dumps(x,ensure_ascii=False,separators=(',',':')).encode()
 (R/name).write_bytes(gzip.compress(b,compresslevel=9,mtime=0))
 print(name,'uncompressed',hashlib.sha256(b).hexdigest())
def make():
 d={}
 for x in json.loads((R/'sources.json').read_text()):
  k=x['name'];rows=verified(R/'raw'/(k+'.jsonl'),x['sha256']);assert len(rows)==299
  d[k]={r['iid']:slimmer(k,r) for r in rows}
  assert len(d[k])==299 and set(d[k])==set(d['gold'])
 save(d,'audit_inputs.json.gz')
 t=R.parent/'terminal'
 m=json.loads((t/'inputs.json').read_text())
 A=verified(t/'data/pre.jsonl',m['pre.jsonl']['sha256'])
 P=verified(t/'data/plan.jsonl',m['plan.jsonl']['sha256'])
 candidates={r['iid']:{k:[[o['path'],o['qname']] for o in r['cand'][k]] for k in 'AB'} for r in A}
 plans={r['iid']:[[o['path'],o['symbol']] for o in r['checks']] for r in P}
 assert len(A)==len(P)==299 and set(plans)==set(candidates)==set(d['gold'])
 save({i:dict(candidates[i],P=plans[i]) for i in sorted(plans)},'terminal_signals.json.gz')
if __name__=='__main__':make()
