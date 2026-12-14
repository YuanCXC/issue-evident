"""Independent end-to-end rendering and token recount for every distinct prompt substitution."""
from context import *
def main(labels):
 d=Data();data={z:readmap(Path('results/'+z+'.jsonl')) for z in labels};counts=Counter();changes=Counter();delta=Counter()
 for iid in sorted(d.ref):
  if iid in SKIP:
   assert all(v[iid]['excluded'] and 'methods' not in v[iid] for v in data.values())
   continue
  p=d.packet(iid);counts['baseline']+=1;cache={}
  for label,rows in data.items():
   r=rows[iid];assert list(map(tuple,r['base']))==p['base'] and r['cost']==p['estimate'] and r['hash']==p['sha']
   for z,m in r.get('methods',{}).items():
    for arm,a in m.get('arms',{}).items():
     i=r['seat'];j=a['index'];t=p['table'].copy();old=t[i];t[i]=j
     assert i>=len(p['fallback']) and old not in p['fallback'] and str(old) not in p['facts']
     assert not re.search(r'(?<!\w)'+re.escape(p['keys'][old][1].split('.')[-1])+r'(?!\w)',p['issue'])
     if 'slice' in a:
      source,lo,hi=a['slice'];assert 0<=source<len(p['lib']) and j==len(p['lib'])
      section=lines(p['lib'][source])[lo:hi];assert len(section)==hi-lo>0
      assert len(section)==section[-1][0]-section[0][0]+1
      newcard={'key':p['lib'][source]['key'],'text':'\n'.join(f'{n}: {s}' for n,s in section)}
      p['lib'].append(newcard);p['keys'].append(p['keys'][source])
     assert p['keys'][j] not in p['base'] and p['keys'][j]==tuple(a['key']) and len(set(p['keys'][k] for k in t))==len(p['table'])
     assert tuple(a['key']) in {p['keys'][j0] for j0 in m['pool']}
     ck=(i,j,tuple(a.get('slice',[])))
     if ck not in cache:
      before,after=[render(p['lib'][k],i) for k in (old,j)]
      assert len(after['lines'])<=len(before['lines']) and len(after['lines'])==a['lines']
      assert d.m.count(after['source'])<=d.m.count(before['source']) and d.m.count(after['source'])==a['srctokens']
      assert d.m.count(compact(after))<=d.m.count(compact(before)) and d.m.count(compact(after))==a['card']
      cache[ck]=d.m.meter(iid,p['issue'],p['lib'],t);counts['distinct_prompts']+=1
     h,rate=cache[ck];assert h==a['hash'] and rate==a['tokens']<=r['cost']
     if 'slice' in a:p['lib'].pop();p['keys'].pop()
     counts['arm_swaps']+=1
     if arm=='full':changes[z]+=1;delta[z]+=rate-r['cost']
 print('verified',dict(counts),'triggered',dict(changes),'token_delta',dict(delta))
if __name__=='__main__':main(sys.argv[1:])
