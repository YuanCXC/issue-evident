"""Post-seal only: verify request rows, bits, and exposure budgets from frozen artifacts."""
from data import *
from collections import defaultdict,Counter
def build(C,F,W,T,U,Q):
 verify('freeze.sha256');verify('sealed.sha256')
 assert sha(Path('sealed.sha256').read_bytes())=='7c42bb83954e3aac6bf4f40c39ddb0d6240126af78f85ffc6e7ca2f5293aa2d7'
 R=cohort(C);B=manifest(F)
 def rows(k,d):return {iid(s):json.loads(s)for s in check(k,d).splitlines()if iid(s)in R}
 A=rows(W,'8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a')
 H=rows(T/'history.jsonl','42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992')
 G=rows(T/'score_only.jsonl','5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c')
 P={z['id']:z for z in get('candidate.b64')};assert len(P)==len(H)==len(G)==len(A)==263
 actual=defaultdict(list)
 for file,(_,h) in B.items():
  if not file.endswith('_requests.jsonl')or file.startswith('125'):continue
  assert re.fullmatch(r'[0-9A-Za-z_.-]+',file)
  for no,line in enumerate(blob(U/file,h).splitlines()):
   i=iid(line)
   if i not in R:continue
   entry=json.loads(line);assert entry['iid']==i
   if entry['stage']!='final' or entry['status']!='ok':continue
   loc=json.loads(entry['text'])['locations'];assert len(loc)==len(set(loc))==10 and all(re.fullmatch(r'LOC_[A-Z]',v)for v in loc)
   actual[i,entry['prompt_sha256']].append((file,no,[ord(v[-1])-65 for v in loc],entry['prompt_tokens'],entry['completion_tokens'],entry['estimated_prompt_tokens']))
 tally=Counter();derived=defaultdict(dict);truth={};records=set();costs=Counter()
 for i in sorted(R,key=aid):
  code=aid(i);r=P[code];ref={k:(q,kh,sel)for k,q,kh,sel in H[i]['known']};g=sorted(G[i]['targets']);assert len(g)==len(set(g))
  arms={}
  for method,index in zip(M,r['alias']):
   v=A[i]['arms'][method];q,est,features=r['tables'][index];assert q==v['h']
   ids=[sha(dump([i,*u]))for u in v['keys']]
   assert (q,sha(dump(ids)),v['sel'])==ref[method] and len(ids)==len(set(ids))==len(features)
   (f,no,answer,inp,out,claimed),=actual[i,q]
   assert answer==v['sel']and inp+out==v['t']and 0<=min(answer)<=max(answer)<len(ids)
   assert est==claimed
   records.add((f,no))
   z=[sum(1<<j for j in answer),[ids.index(h)if h in ids else -1 for h in g],inp,out]
   assert arms.setdefault(index,z)==z
  truth[code]=[arms[j]for j in range(len(arms))]
  if r['dev']:derived[r['repo']][code]={v[0]:arms[k][0]for k,v in enumerate(r['tables'])}
  for j,(chosen,_,inp,out)in arms.items():costs[inp-r['tables'][j][1]]+=1
  for a,b,u,_,rel in r['pairs']:
   mask=sum(1<<j for j in range(len(r['disp']))if j!=u)
   tally[r['dev']]+=((arms[a][0]^arms[b][0])&mask).bit_count()
  assert len(arms)==len(r['tables'])
 assert tally[1]==431 and len(records)==sum(map(len,truth.values()))
 for name,d in derived.items():assert get(Q/(name+'.json'))==d
 print('strict actual records:',len(records),'dev/audit bit flips:',dict(tally),'actual-estimated prompt tokens',costs)
 store('truth.b64',truth)
if __name__=='__main__':
 import sys
 build(*map(Path,sys.argv[1:7]))
