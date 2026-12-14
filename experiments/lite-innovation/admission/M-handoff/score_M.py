"""Gold arrives only after global candidate prediction sealing. Scans are not selected by gold."""
from policy import *
from score import pair
def main():
 path=Path('results/M.jsonl');seal=Path('results/M.sha256').read_text().split()[0]
 assert filehash(path)==seal
 P=readmap(path);S=readmap(Path('results/S.jsonl'));assert len(P)==189
 assert filehash('results/S.jsonl')=='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
 label=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(label)==json.loads(Path('digests.json').read_text())[str(label)]
 G=readmap(label);names=list(next(iter(P.values()))['arms'])
 metrics={'predictions':seal,'groups':{}}
 for group in ['clean','discovery','audit','carried299']:
  obs=[]
  for iid,s in S.items():
   if group!='carried299' and (is_prior(iid) or s['excluded'] or group!='clean' and s['split']!=group):continue
   g=set(map(tuple,G[iid]['targets']));base=list(map(tuple,s['base']));miss=g-set(base)
   old=len(g&set(base));orig=s.get('methods',{}).get('S',{}).get('arms',{}).get('full')
   r=P.get(iid);assert bool(r)==bool(orig and not is_prior(iid) and not s['excluded'])
   acts={};hits={};new={}
   for name in names:
    a=r['arms'][name] if r else orig
    sel=base.copy()
    if a:sel[s['seat']]=tuple(a['key'])
    acts[name]=tuple(a['key']) if a else None
    hits[name]=len(g&set(sel));new[name]=bool(a and a.get('expanded'))
   mhash={digest(compact(k)) for k in miss}
   potential={}
   if r:
    cut={k:v for k,v in r['admissible']};newtargets=mhash&set(cut)
    potential=dict(r['stats'])
    potential.update({'expanded_universe_target_count':len(mhash&set(r['allhash'])),'local_cap_target_count':len(newtargets),'local_cap_possible_issue_gain':int(bool(newtargets) and hits['near']==old)})
    for i,name in enumerate(['full','no_role','no_owner','neither']):
     support={k for k,v in cut.items() if v[i]}
     potential[name+'_support']=len(support);potential[name+'_supported_targets']=len(support&mhash)
     potential[name+'_potential_gain']=int(bool(support&mhash) and hits['near']==old)
   obs.append(dict(labels=len(g),base=old,actions=acts,hits=hits,expanded=new,potential=potential))
  total=Counter()
  for o in obs:total.update(o['potential'])
  m=metrics['groups'][group]=dict(questions=len(obs),targets=sum(o['labels'] for o in obs),base=sum(o['base'] for o in obs),scan=sum(bool(o['potential']) for o in obs),opportunity=dict(total),arms={})
  for name in names:
   delta=[o['hits'][name]-o['hits']['near'] for o in obs]
   a=sum(d>0 for d in delta);b=sum(d<0 for d in delta)
   compare=[o['hits']['full']-o['hits'][name] for o in obs];p=sum(x>0 for x in compare);q=sum(x<0 for x in compare)
   m['arms'][name]=dict(hit=sum(o['hits'][name] for o in obs),used=sum(o['expanded'][name] for o in obs),changed_vs_near=sum(o['actions'][name]!=o['actions']['near'] for o in obs),arm_vs_near=[a,b,pair(a,b)],full_vs_arm=[p,q,pair(p,q)],newly_hit_from_expansion=sum(o['expanded'][name] and o['hits'][name]>o['base'] for o in obs))
  print(group,m['questions'],m['targets'],m['base'],m['scan'],dict(total))
  print({k:(v['hit'],v['used'],v['newly_hit_from_expansion']) for k,v in m['arms'].items()})
 clean=metrics['groups']['clean']
 assert (clean['questions'],clean['targets'],clean['base'],clean['scan'],clean['arms']['near']['hit'],clean['arms']['interval']['hit'])==(263,276,195,189,199,199)
 assert metrics['groups']['carried299']['arms']['near']['hit']==240
 Path('results/M_summary.json').write_text(json.dumps(metrics,indent=1)+'\n')
if __name__=='__main__':main()
