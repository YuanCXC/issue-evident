"""Frozen-S extension harness: prediction only; no labels."""
from policy import *
DATA=Path('results/S.jsonl')
PREV='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
def old_choices(s):
 items=s.get('methods',{}).get('S',{}).get('arms',{})
 if not items:return {'near':None,'interval':None}
 return {'near':dict(items['full'],seat=s['seat']),'interval':dict(items['interval'],seat=s['seat'])}
def row(x,key):
 return {**x.encode(key),'seat':x.seat}
def at(x,n):
 # same historical upper bounds at a different seat; no assignment of a new card yet
 x.seat=n;x.old=old=render(x.lib[x.table[n]],n);x.lim=x.d.m.count(compact(old));x.smax=x.d.m.count(old['source']);x.lmax=len(old['lines']);x.known={};x.memo={}
def protect(x,n):
 k=x.base[n];idx=x.table[n]
 return n<len(x.p['fallback']) or idx in x.p['fallback'] or str(idx) in x.p['facts'] or bool(re.search(r'(?<!\w)'+re.escape(k[1].rsplit('.',1)[-1])+r'(?!\w)',x.p['issue']))
def one_key(a):return None if a is None else (a['seat'],tuple(a['key']))
def main(label,fn):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 S=readmap(DATA);d=Data();rows=[];diag=Counter();start=time.time()
 assert len(S)==299 and sum(is_prior(t) for t in S)==28
 for iid,s in sorted(S.items()):
  if is_prior(iid) or s['excluded']:continue
  arms=old_choices(s);old=arms['near']
  extra,meta,eligible=fn(d,iid,s,arms)
  for name,value in extra.items():arms[name]=value
  assert 'full' in arms
  for arm,a in arms.items():
   if a:diag[arm+'_on']+=1
   if one_key(a)!=one_key(old):diag[arm+'_different']+=1
  rows.append(dict(iid=iid,split=s['split'],repo=iid.split('__')[0],arms=arms,meta=meta,pool=eligible))
  if len(rows)%50==0:print(len(rows),round(time.time()-start,1),flush=True)
 assert len(rows)==263
 path=Path('results/'+label+'.jsonl')
 path.write_text(''.join(compact(r)+'\n' for r in rows),encoding='utf8')
 h=filehash(path);print(h,dict(diag),flush=True)
 Path('results/'+label+'.sha256').write_text(h+'  '+str(path)+'\n')
