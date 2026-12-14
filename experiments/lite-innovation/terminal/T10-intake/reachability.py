"""Offline candidate-set reachability only. No model response is simulated."""
from pathlib import Path
from collections import Counter
import argparse,json,hashlib,re
HERE=Path(__file__).resolve().parent
def dump(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def h(x):return hashlib.sha256(x).hexdigest()
def require(ok,msg):
 if not ok:raise ValueError(msg)
def get(file):
 result={}
 for n,line in enumerate(Path(file).read_bytes().splitlines(),1):
  r=json.loads(line)
  require(type(r)==dict and type(r.get('iid'))==str,'bad row '+str(n))
  require(r['iid']not in result,'duplicate ID at row '+str(n));result[r['iid']]=r
 return result
def is_sha(x):return type(x)==str and bool(re.fullmatch('[0-9a-f]{64}',x))
def item(i,v):
 if is_sha(v):return v
 require(type(v)==list and len(v)==2 and all(type(s)==str and 0<len(s)<=2048 for s in v),'expected [path,qname] or SHA256')
 return h(dump([i,*v]).encode())
def ingest(R,path,sparse):
 proposals={} if path is None else get(path)
 require(set(proposals)<=set(R),'outside locked cohort')
 require(sparse or path is None or R.keys()==proposals.keys(),'supply --sparse when absent rows intentionally retain baseline')
 out={}
 for i,b in R.items():
  if i not in proposals:
   out[i]=(b['base'],b['base_hash'],b['base_tokens']);continue
  p=proposals[i]
  require(set(p)<={'iid','snapshot_id','keys','changes','prompt_sha256','prompt_tokens'},'unexpected or outcome-bearing field')
  require(p.get('snapshot_id')==b['snapshot_id'],'snapshot mismatch')
  require(('keys'in p)!=('changes'in p),'need exactly one of keys, changes')
  if 'keys'in p:
   require(type(p['keys'])==list,'keys not list')
   keys=[item(i,x)for x in p['keys']]
  else:
   require(type(p['changes'])==list,'changes not list')
   keys=b['base'].copy();seen=set()
   for pair in p['changes']:
    require(type(pair)==list and len(pair)==2,'expected [slot,key]')
    j,x=pair
    require(type(j)==int and 0<=j<len(keys) and j not in seen,'slot out of range or repeated')
    seen.add(j);keys[j]=item(i,x)
  require(len(keys)==len(set(keys))==len(b['base']),'width changed or candidate duplicates')
  ph=p.get('prompt_sha256');tok=p.get('prompt_tokens')
  require(('prompt_sha256'in p)==('prompt_tokens'in p),'pass both prompt fields or neither')
  if 'prompt_sha256'in p:
   require(is_sha(ph) and type(tok)==int and 0<tok<=b['base_tokens'],'bad digest or declared prompt budget')
   if ph==b['base_hash']:require(keys==b['base'] and tok==b['base_tokens'],'stale baseline prompt hash')
  out[i]=(keys,ph,tok)
 return out
def groups(r):
 return ['all','original_'+r['split'],'terminal_'+r['secondary'],'repo:'+r['iid'].split('__')[0]]
def one(B,L,A,U):
 out=Counter()
 for i,b in B.items():
  g=set(L[i]['targets']);base=set(b['base']);keys,ph,tok=A[i];k=set(keys);c=len(g&k)
  d={b['base'][j] for j in b['D']}; t={b['base'][j] for j in b['T7']}
  same=(ph==b['base_hash']);possible=min(c,10);guaranteed=max(0,10-len(k)+c)
  lo=hi=len(g&d) if same else None
  if not same:lo,hi=guaranteed,possible
  out.update(n=1,targets=len(g),base_coverage=len(base&g),new_coverage=c,added=len((k-base)&g),lost=len((base-k)&g),
   changed_set=int(k!=base),changed_order_or_set=int(keys!=b['base']),new_target_cases=int(bool((k-base)&g)),
   old_D=len(d&g),old_T7=len(t&g),old_T7_hit_now_unavailable=len((t-k)&g),
   top10_cap=possible,missing_prompt_metadata=int(ph is None),declared_hash_changed=int(ph is not None and not same),
   changed_rows_where_answer_can_alter_hit_count=int(ph is not None and not same and possible>guaranteed),
   lower_sum_conditional_on_same_raw_D=lo,upper_sum_conditional_on_same_raw_D=hi)
  if U is not None:
   uk,up,ut=U[i]; samepair=(ph is not None and ph==up)
   if samepair:require(keys==uk and tok==ut,'identical hash with nonmatching order or cost')
   out.update(other_coverage=len(g&set(uk)),pair_set_diff=int(k!=set(uk)),pair_target_set_diff=int(k&g!=set(uk)&g),pair_hash_diff=int(bool(ph and up and ph!=up)))
   if ph and up and not samepair:
    for ids,dig in ((k,ph),(set(uk),up)):
     n=len(ids&g)
     if dig!=b['base_hash'] and min(n,10)>max(0,10-len(ids)+n):out['scorable_unmatched_pair_hashes']+=1
 if out['missing_prompt_metadata']:
  for k in ['lower_sum_conditional_on_same_raw_D','upper_sum_conditional_on_same_raw_D','changed_rows_where_answer_can_alter_hit_count','declared_hash_changed']:out.pop(k,None)
 return out
def run(first=None,second=None,sparse=False):
 R=get(HERE/'reference.jsonl');require(len(R)==263,'bad reference')
 A=ingest(R,first,sparse);U=ingest(R,second,sparse) if second is not None else None
 # Freeze normalized proposals before opening protected scoring-only data.
 dig=h(dump([A,U]).encode())
 L=get(HERE/'score_only.jsonl');require(R.keys()==L.keys(),'label alignment')
 return dict(proposal_sha256=dig,groups={g:one({i:r for i,r in R.items()if g in groups(r)},L,A,U)for g in sorted({k for r in R.values()for k in groups(r)})})
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('proposal',nargs='?');p.add_argument('--opponent');p.add_argument('--sparse',action='store_true');p.add_argument('--json',action='store_true')
 a=p.parse_args();z=run(a.proposal,a.opponent,a.sparse)
 if a.json:print(dump(z))
 else:
  print('Input seal:',z['proposal_sha256'])
  for group in ['all','original_audit','terminal_transfer']:print(group,dump(z['groups'][group]))
