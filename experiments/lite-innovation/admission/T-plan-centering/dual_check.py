"""Verify every selected card against its own S-source seat; recompute complete one/two-swap prompts."""
from bench import *
def check(label):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 f=Path('results/'+label+'.jsonl');assert filehash(f)==Path('results/'+label+'.sha256').read_text().split()[0]
 R=readmap(f);S=readmap(DATA);d=Data();counts=Counter();delta=Counter()
 assert len(R)==263 and set(R)=={i for i,s in S.items() if not s['excluded'] and not is_prior(i)}
 for iid,r in R.items():
  s=S[iid];p=d.packet(iid);lib=p['lib'];old=p['table'];base=set(p['base'])
  counts['baseline']+=1
  assert s['hash']==p['sha'] and s['cost']==p['estimate']
  modes=r['arms'];arms=[a for a in modes if a not in ('near','interval')]
  assert len({tuple(n for n,j in modes[a]['swaps']) for a in arms})==1
  counts['two_slots']+=int(len(modes['full']['swaps'])==2)
  for arm,q in old_choices(s).items():assert modes[arm]['hash']==(q['hash'] if q else s['hash'])
  memo={}
  for arm,a in modes.items():
   swaps=a['swaps'];t=old.copy();assert len({n for n,j in swaps})==len(swaps)<=2
   if not swaps:
    assert (a['tokens'],a['hash'])==(s['cost'],s['hash']);continue
   for n,j in swaps:
    oldidx=old[n];k=p['keys'][oldidx]
    counts['verified_seats']+=1
    assert n>=len(p['fallback']) and oldidx not in p['fallback'] and str(oldidx) not in p['facts']
    assert not re.search(r'(?<!\w)'+re.escape(k[1].rsplit('.',1)[-1])+r'(?!\w)',p['issue'])
    assert p['keys'][j] not in base and oldidx!=j
    before=render(lib[oldidx],n);after=render(lib[j],n)
    assert 0<len(after['lines'])<=len(before['lines']) and d.m.count(after['source'])<=d.m.count(before['source'])
    assert d.m.count(compact(after))<=d.m.count(compact(before))
    t[n]=j
   assert len(set(p['keys'][j] for j in t))==s['width']
   if tuple(t) not in memo:
    memo[tuple(t)]=d.m.meter(iid,p['issue'],lib,t);counts['distinct_prompts']+=1
   assert memo[tuple(t)]==(a['hash'],a['tokens']) and a['tokens']<=s['cost']
   delta[arm]+=a['tokens']-s['cost']
 print('verified',dict(counts),'token deltas',dict(delta))
if __name__=='__main__':check(sys.argv[1])
