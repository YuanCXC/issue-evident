"""Anonymous, offline, stdlib-only replay from predictions and original-function labels."""
from pathlib import Path
import sys,math,collections,json,zlib,base64
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parent))
from decide import chk,h,ARM,GATE,REF,precheck
def read(k):
 packed=''.join(f.read_text()for f in sorted(Path('.').glob(k+'-*.z64')))
 b=zlib.decompress(base64.b64decode(packed));assert h(b)==Path(k+'.sha256').read_text().split()[0]
 rows=list(map(json.loads,b.splitlines()));assert len(rows)==177
 return rows
def seal():
 chk('method.sha256');chk('prediction-lock.sha256')
 P=read('pred');screen=precheck(P)
 assert screen==json.loads(Path('precheck.json').read_bytes()) and screen['can_score']
 G=read('gold')
 assert sum(x[0]for x in G)==186
 return P,G
def pvalue(w,l):
 n=w+l
 return min(1.0,2*sum(math.comb(n,i)for i in range(min(w,l)+1))/2**n)if n else None
def main():
 assert __debug__
 P,G=seal()
 names=ARM+tuple('open_'+a for a in ARM[1:])+REF
 c=Counter();by=defaultdict(Counter);scores=Counter();pair=defaultdict(Counter)
 repo={r['group']for r in P};pool=defaultdict(Counter);budget=defaultdict(Counter)
 proof=Counter();change=defaultdict(Counter)
 for r,(count,t)in zip(P,G,strict=True):
  y=set(t);hist=r['hist'];q=hist['Qfree'];ref=r['base'];off=r['offers'];n=r['ct']['keys']
  active='DS1'in off;g=r['group'];assert len(set(ref))==len(ref) in(25,26)
  assert len(y)==len(t)<=count and all(0<=v<n for v in y|set(ref))
  assert set(hist)==set(REF)
  c.update(rows=1,targets=count,in_194=len(y),no_targets=int(not count),active=int(active),active_y=count if active else 0)
  cert={int(k):v for k,v in r['witness'].items()};mask={int(k):v for k,v in r['support'].items()}
  assert set(cert)=={k for k,v in mask.items()if v&1}
  assert not set(ref)&set(mask)
  assert len(mask)==r['ct'].get('seatable',0)
  for ident,(ret,field,depth,span) in cert.items():
   assert 2<=depth<=4 and span>=2 and (ret or field)
   proof.update(reached_return=ret,reached_property=field,both=ret*field)
   proof['depth'+str(depth)]+=1;proof['raw_visible_term_owners']+=int(r['raw_support'][str(ident)][2]>0)
  if active:
   assert set(off)==set(ARM)
   chosen=off['DS1'][0][1][-1][1]
   assert chosen in cert
   ret,field,depth,span=cert[chosen]
   proof.update(picked_return=ret,picked_property=field,picked_both=ret*field,picked_visible=int(r['raw_support'][str(chosen)][2]>0))
   proof['picked_depth'+str(depth)]+=1
  def material(record):
   tok,edits=record;z=ref.copy();assert 0<tok<=hist['D'][0] and len({x[0]for x in edits})==len(edits)<=2
   for u,j,fee,cap in edits:
    assert 0<=u<len(z) and 0<=j<n and len(fee)==len(cap)==3 and all(0<a<=b for a,b in zip(fee,cap))
    z[u]=j
   assert len(z)==len(set(z))
   return set(z)
  choices=dict(hist)
  for a in ARM:
   offered=off.get(a);use=offered is not None
   if use:
    rec,pos,tag=offered;assert len(tag)==64
    assert len(rec[1])==len(q[1])==2 and rec[1][0]==q[1][0] and rec[1][1][0]==q[1][1][0] and rec[1][1][3]==q[1][1][3]
    k=rec[1][1][1];assert k in mask and ((mask[k]>>ARM.index(a))&1)==pos
    material(rec)
   choices[a]=offered[0]if active else q
   if a!='DS1':choices['open_'+a]=offered[0]if use and offered[1]else q
  results={a:material(choices[a])for a in names}
  full=results['DS1'];original=results['Qfree']
  assert active or full==original
  if active:
   assert full-original<={chosen} and len(full-original)<=1
   c.update(selected_target=int(chosen in y),new_over_Qfree=len((full-original)&y),lost_over_Qfree=len((original-full)&y),same_pick=int(full==original))
   removed=q[1][1][1];fixed=original-{removed}
   c.update(fixed_active=len(fixed&y),max_forced_active=len(fixed&y)+int(bool(set(cert)&y)),
            max_hold_active=len(fixed&y)+int(bool((set(cert)|{removed})&y)))
  else:c['inactive_hit']+=len(full&y)
  all_pools={a:{k for k,v in mask.items()if v&(1<<z)}for z,a in enumerate(ARM)}
  all_pools['all']=set(mask)
  all_pools['raw']=set(map(int,r['raw_support']))
  for a,opts in all_pools.items():
   cnt=pool[a]
   cnt.update(offers=len(opts),cases=int(bool(opts)),targets=len(opts&y),uncovered=len((opts-original)&y))
   if active:cnt.update(active=len(opts),active_targets=len(opts&y),active_uncovered=len((opts-original)&y))
  for a in names:
   z=results[a];hit=len(z&y);scores[a]+=hit;by[g][a]+=hit
   add=len((full-z)&y);loss=len((z-full)&y);c1=pair[a]
   c1.update(different=int(full!=z),added=add,lost=loss,win=int(add>loss),defeat=int(add<loss),net=add-loss,
             active_hits=hit if active else 0,active_delta=(add-loss)if active else 0)
   if count==1:c1['single']+=hit
   if count>1:c1['multi_complete']+=int(hit==count)
   fees=budget[a];tok,edits=choices[a];fees.update(prompt=tok,relative_D=tok-hist['D'][0],relative_Qfree=tok-q[0])
   if active and a in ARM:
    fee,cap=edits[1][2:];fees.update(active_rows=fee[0],active_source=fee[1],active_card=fee[2],active_prompt=tok)
    for l,k in enumerate(('rows','source','card')):fees['worst_over_'+k]=max(fees.get('worst_over_'+k,-10**9),fee[l]-cap[l])
    fees['worst_over_prompt']=max(fees.get('worst_over_prompt',-10**9),tok-hist['D'][0])
  if count==1:c['single']+=1
  if count>1:c['multi']+=1
 for a in names:
  k=pair[a];assert scores['DS1']-scores[a]==k['net']
  k['p']=pvalue(k['win'],k['defeat'])
  omitted=[k['net']-(by[j]['DS1']-by[j][a]) for j in sorted(repo)]
  k['omit_min']=min(omitted);k['omit_max']=max(omitted)
  assert all(0<=scores[z]<=c['targets']for z in names)
 c['max_forced']=c['max_forced_active']+c['inactive_hit']
 c['max_with_hold']=c['max_hold_active']+c['inactive_hit']
 assert c['max_with_hold']>=c['max_forced']>=scores['DS1']
 assert c['max_with_hold']>=scores['Qfree']
 verdict=all(scores['DS1']>scores[a]and pair[a]['omit_min']>=0 for a in names if a!='DS1')and c['new_over_Qfree']>0
 return dict(totals=c,proof=proof,hits=scores,DS1_vs=pair,opportunity=pool,by_repository=by,costs=budget,pass_criteria=verdict)
if __name__=='__main__':print(json.dumps(main(),sort_keys=True,indent=1))
