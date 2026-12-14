from bench import *
def check(label):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 path=Path('results/'+label+'.jsonl')
 assert filehash(path)==Path('results/'+label+'.sha256').read_text().split()[0]
 R=readmap(path);Ss=readmap(DATA);d=Data()
 assert set(R)=={i for i,s in Ss.items() if not s['excluded'] and not is_prior(i)} and len(R)==263
 total=Counter();delta=Counter()
 for iid,r in R.items():
  s=Ss[iid];assert all(r['arms'][key]==arm for key,arm in old_choices(s).items())
  p=d.packet(iid);t=p['table'];lib=p['lib'];base=p['base']
  assert s['hash']==p['sha'] and s['cost']==p['estimate'] and len(base)==s['width']
  total['baseline']+=1;unique=set()
  for name,a in r['arms'].items():
   if a is None:continue
   n,j=a['seat'],a['index'];old=t[n];k=base[n]
   total['actions']+=1;delta[name]+=a['tokens']-s['cost']
   assert n>=len(p['fallback']) and old not in p['fallback'] and str(old) not in p['facts']
   assert not re.search(r'(?<!\w)'+re.escape(k[1].rsplit('.',1)[-1])+r'(?!\w)',p['issue'])
   assert tuple(a['key'])==p['keys'][j] and tuple(a['key']) not in base
   if label=='N':assert n==s['seat']
   before=render(lib[old],n);after=render(lib[j],n)
   assert 0<len(after['lines'])==a['lines']<=len(before['lines'])
   assert d.m.count(after['source'])==a['srctokens']<=d.m.count(before['source'])
   assert d.m.count(compact(after))==a['card']<=d.m.count(compact(before))
   if (n,j,a['hash'],a['tokens']) in unique:continue
   unique.add((n,j,a['hash'],a['tokens']));total['changed_prompts']+=1
   q=t.copy();q[n]=j
   assert len(set(p['keys'][i] for i in q))==s['width']
   assert d.m.meter(iid,p['issue'],lib,q)==(a['hash'],a['tokens']) and a['tokens']<=s['cost']
 print('verified',dict(total),'token deltas',dict(delta))
if __name__=='__main__':check(sys.argv[1])
