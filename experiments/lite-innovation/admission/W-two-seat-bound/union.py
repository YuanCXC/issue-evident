"""Only post-hoc bounds from sealed action sets, not predictions. Arguments: Q R2 T U V directories."""
from pathlib import Path
from collections import Counter,defaultdict
import json,gzip,sys,hashlib
ORDER=['Q','R2','T','U','V']
EXPECTED=['e1ac59a6d9f786e5d29324f23ea0182b4668b47bd8e6ad6f7b1af92dd9219d48','f5fa703fc3c8e2c96ecd36e31bdd9aa2c7d7b9e37f32d6335d0a17a72e2456d1','b7b401c303ce05c2d35e4747586ec2843b206fa488e166a58f6b132700cd14b1','593096673f1b77e540d3a397b7115f376e4c87b7b1874095492923c76b5be014','c273a751c28a5ac7e02fab80e5daad085a5c7e99b066cee6be302233441e04ab']
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def records(f):
 rows=[json.loads(z) for z in f.read_text().splitlines()];r={t['iid']:t for t in rows};assert len(r)==len(rows);return r
def read_all(paths):
 assert len(paths)==5
 r={}
 for name,folder,h in zip(ORDER,paths,EXPECTED):
  f=folder/'results'/(name+'.jsonl');assert sha(f)==h
  r[name]=records(f);assert len(r[name])==263 and r[name].keys()==r['Q'].keys()
 root=paths[0];s=root/'results/S.jsonl'
 assert sha(s)=='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
 s=records(s)
 base=root/'cache/runs/s3-function-locator'
 g=base/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert sha(g)=='cddb68207baacd5a810ebf84ae4ebbddcc426a952630c3fe6ea33cf7e530174a'
 extra=base/'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
 dig=json.loads((root/'digests.json').read_text());assert sha(extra)==dig[str(extra.relative_to(root))]
 return r,s,records(g),records(extra),dig,base,root
def arm_keys(arr,lib,base):
 t=base.copy()
 for pos,j in arr:t[pos]=lib[j]
 assert len(set(t))==len(base)
 return set(t)
def pools(r,i,lib):
 out={}
 for tag in ORDER:
  meta=r[tag][i]['meta']
  if tag in ('Q','T'):idx=meta['pool']
  elif tag=='R2':idx=meta['A_pool']
  else:idx={j for v in meta['pools'].values() for j in v}
  out[tag]={lib[j] for j in idx}
 return out
def collect(paths):
 R,S,G,Extra,digs,path,root=read_all(paths)
 rows=[]
 for i,r in R['Q'].items():
  s=S[i];f=path/'194-s3-behavior-evidence-planning/20261206-bound-verified/packets'/(i+'.json.gz')
  assert sha(f)==digs[str(f.relative_to(root))]
  p=json.loads(gzip.decompress(f.read_bytes()))
  lib=[tuple(c['key']) for c in p['library']+Extra[i]['extra']]
  base=list(map(tuple,s['base']));gold=set(map(tuple,G[i]['targets']))
  near=arm_keys(r['arms']['near']['swaps'],lib,base);active=len(r['arms']['full']['swaps'])==2
  near_n=len(near&gold)
  z=Counter(n=1,dual=int(active),targets=len(gold),near=near_n,original=len(set(base)&gold))
  rows.append((r['split'],z))
  if not active:
   z['best_arm']=z['upper_pool']=z['upper_two_groups']=near_n
   continue
  decisions=set();allids=set();seconds=set();poolmax=0;witness=pools(R,i,lib)
  for tag in ORDER:
   for nm,a in R[tag][i]['arms'].items():
    if nm in ('near','interval'):continue
    ab=a['swaps'];assert len(ab)==2 and [n for n,j in ab]==[n for n,j in r['arms']['full']['swaps']]
    decisions.add(tuple(tuple(x) for x in ab));seconds.add(lib[ab[-1][1]]);allids.update(lib[j] for n,j in ab)
  chosen=[arm_keys(a,lib,base) for a in decisions]
  z['distinct_selected']=len(allids);z['distinct_second']=len(seconds);z['choices']=len(decisions)
  z['novel_selected']=len((allids&gold)-near)
  z['best_arm']=max([near_n]+[len(t&gold) for t in chosen])
  z['gain_arm_issues']=int(z['best_arm']>near_n)
  removed=base[r['arms']['full']['swaps'][1][0]];kept=near-{removed}
  by=Counter(k for ws in witness.values() for k in ws);pool=set(by);double={k for k,v in by.items() if v>=2}
  assert not pool&near
  for tag,ks in [('pool',pool),('two_groups',double),('noQ',set().union(*(witness[t] for t in ORDER[1:]))),('noQ_two',{k for k,v in by.items() if v-int(k in witness['Q'])>=2})]:
   z['n_'+tag]=len(ks);z['extra_'+tag]=len(ks&gold)
   z['unique_not_selected_'+tag]=len((ks&gold)-allids)
   z['upper_'+tag]=max(near_n,len(kept&gold)+int(bool(ks&gold)))
   z['plus_arms_'+tag]=max(z['best_arm'],z['upper_'+tag])
  for tag,ws in witness.items():
   z['n_source_'+tag]=len(ws);z['extra_source_'+tag]=len(ws&gold)
  for tag in ('noQ','noQ_two'):
   z['upper_'+tag]-=near_n
  for tag in ('pool','two_groups','noQ','noQ_two'):
   z['plus_arms_'+tag]-=near_n
  z['swapped_out_was_gold']=int(removed in gold)
 out={}
 for split in ('discovery','audit','clean'):
  group=[x for name,x in rows if name==split or split=='clean'];stats=Counter()
  for r in group:stats.update(r)
  for tag in ('noQ','noQ_two'):stats['upper_'+tag]+=stats['near']
  for tag in ('pool','two_groups','noQ','noQ_two'):stats['plus_arms_'+tag]+=stats['near']
  out[split]=dict(stats)
 assert out['clean']['near']==199 and out['audit']['near']==62 and out['clean']['dual']==187
 return out
if __name__=='__main__':print(json.dumps(collect([Path(x) for x in sys.argv[1:]]),indent=1,sort_keys=True))
