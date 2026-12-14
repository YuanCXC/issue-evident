"""Independent decoder of sealed index triples. No target access."""
from common import *
def evidence(cards,weights):
 f=defaultdict(set)
 for c in cards:
  for t in (words(c['qname'])|words(c['source'])) & weights.keys():f[t].add(c['path'])
 return {w:min(2,len(f[w])) for w in weights}
def meter(m,p,deck):
 order=list(range(len(deck)));random.Random('198-source-final-'+p['iid']).shuffle(order)
 txt=m.instruction+json.dumps({'issue':p['issue'],'candidates':[deck[z] for z in order]},ensure_ascii=False,separators=(',',':'))
 return digest(txt),m.count(m.header+txt+m.end)
def main():
 verify_files();check_file('method.sha256');check_file('results/prediction.sha256')
 rows={r['id']:r for r in map(json.loads,Path('results/decisions.jl').read_text().splitlines())}
 assert rows.keys()==SCOPE
 d=Reader();m=d.m;info=Counter();counts=defaultdict(Counter);diff=defaultdict(Counter)
 for i in sorted(d.ref):
  p=d.packet(i);r=rows[kh(i)];lib=p['lib'];t=p['table'];width=len(t)
  old=[render(lib[j],n) for n,j in enumerate(t)];raw={tuple(c['key']) for c in lib[:len(p['bound'])]}
  assert raw==set(map(tuple,p['bound'])) and width==r['width']
  origcosts=[scalar(c,m) for c in old];base=total(origcosts)
  assert list(base)==r['base'] and meter(m,p,old)==(r['original'],r['tokens'])
  allowed=[]
  for a,c in enumerate(old):
   if a<len(p['fallback']) or t[a] in p['fallback'] or str(t[a]) in p['facts']:continue
   if re.search(r'(?<!\w)'+re.escape(c['qname'].split('.')[-1])+r'(?!\w)',p['issue']):continue
   allowed.append(a)
  assert allowed==r['eligible'];info['verified_D']+=1
  if r['ref']:
   n,j,h,z=SREF[kh(i)];deck=old.copy();deck[n]=render(lib[j],n)
   assert [n,j]==r['ref'] and n in allowed and meter(m,p,deck)==(h,z)
   info['verified_S_active']+=1
  if not r['draw']:
   assert not r['seats'] and r['reason']!='active';continue
  info['active']+=1
  assert r['reason']=='active' and set(r['draw'])==set(ARMS)
  slots=r['seats'];caps=r['caps']
  assert slots==sorted(sorted(allowed,key=lambda j:(origcosts[j][0],origcosts[j][2],j),reverse=True)[:3])
  assert [list(origcosts[a]) for a in slots]==caps and len(slots)==3
  weights=dictionary(p,archived(p));past=evidence(old,weights);allcost={};dedup=set()
  for name,a in r['draw'].items():
   assert [k for k,j,n in a['swaps']]==slots
   deck=old.copy();new=[]
   for k,j,n in a['swaps']:
    assert j in r['offers'] and 0<=j<len(raw) and p['keys'][j] not in set(p['base'])
    rows194=lib[j]['text'].split('\n')
    code=[(int(s.split(': ',1)[0]),s.split(': ',1)[1]) for s in rows194 if re.match(r'^[0-9]+: ',s)]
    assert 2<=n<=min(8,len(code)) and [v for v,_ in code]==lib[j]['source_lines']
    assert re.match(r'^\s*(async )?def\s+',code[0][1])
    qpath,qname=lib[j]['key']; c={'id':old[k]['id'],'path':qpath,'qname':qname,'lines':[e for e,_ in code[:n]],'source':'\n'.join(t for _,t in code[:n])}
    deck[k]=c;new.append(scalar(c,m))
   assert len(set((c['path'],c['qname']) for c in deck))==width
   assert [n for n,c in enumerate(deck) if old[n]!=c]==slots
   assert list(total(new))==a['edit'] and fits(total(new),total(caps)) and a['edit'][0]==3*r['q']
   assert meter(m,p,deck)==(a['hash'],a['tokens']) and a['tokens']<=r['tokens']
   possible=any(all(fits(new[u],caps[w]) for u,w in enumerate(pm)) for pm in itertools.permutations(range(3)))
   assert a['nonlocal_set']==(not possible)
   if name=='no_pool':assert all(fits(u,v) for u,v in zip(new,caps))
   if name=='equal':assert all(x[0]==r['q'] for x in new)
   present=evidence(deck,weights);protected=all(present[t]>=past[t] for t in weights)
   if name in ('full','no_pool','equal','presence','tight'):assert protected
   if name=='full':assert any(present[t]>past[t] for t in weights)
   if not protected:diff[name]['lost_old_support']+=1
   if not possible:diff[name]['needs_shared_slots']+=1
   if any(not any(fits(u,c) for c in caps) for u in new):diff[name]['has_oversize_card']+=1
   diff[name]['oversize_at_actual_position']+=sum(not fits(x,y) for x,y in zip(new,caps))
   allcost[name]=(*[b-c+v for b,c,v in zip(base,total(caps),total(new))],a['tokens'])
   dedup.add(a['hash']);info['verified_interventions']+=1
  assert fits(allcost['tight'],allcost['no_pool'])
  assert len({v[0] for v in allcost.values()})==1
  info['different_changed_prompts_within_issue']+=len(dedup)
  allcost['D']=(*base,r['tokens'])
  for name,values in allcost.items():
   counts[name].update(dict(zip(('visible','source','serialized','prompt'),values)))
   if allcost['full'][-1]>values[-1]:diff[name]['full_more_prompt']+=1
   if not fits(allcost['full'],values):diff[name]['full_exceeds_any']+=1
 out={'prediction':filehash('results/decisions.jl'),'cases':dict(info),'active_spending':dict(counts),'checks':dict(diff)}
 assert info['verified_D']==177 and info['verified_S_active']==130
 Path('results/verification.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(dict(info),dict(counts['D']),dict(counts['full']),dict(counts['no_pool']))
if __name__=='__main__':main()
