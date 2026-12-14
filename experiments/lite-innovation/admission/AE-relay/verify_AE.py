"""Independent selected-table reconstruction using unaltered declared upstream line numbers."""
from relay_source import *
def restored(i,new,donor):
 wanted={c['key'][0] for c in new};root=A/(i+'.tgz')
 assert filehash(root)==SHA[i]
 blobs={}
 with tarfile.open(root,'r:gz') as tf:
  for m in tf:
   top,_,part=m.name.partition('/')
   if not m.isfile() or part not in wanted:continue
   assert part.endswith('.py') and top.endswith('-'+MAN[i][1]) and not part.startswith('/') and '..' not in part.split('/')
   assert m.size<3000001 and part not in blobs
   blobs[part]=tf.extractfile(m).read().decode('utf-8','replace').splitlines()
   if set(blobs)==wanted:break
 assert set(blobs)==wanted
 cards={}
 for c in new:
  path,name=c['key'];nums=c['source_lines'];src=blobs[path]
  assert 0<len(nums)<=donor['lines'] and c['tokens']<=donor['tokens']
  assert nums==sorted(set(nums)) and nums[0]==c['span'][0] and nums[-1]<=min(c['span'][1],nums[0]+7)
  assert c['ranges']==[[nums[0],min(c['span'][1],nums[0]+7)]]
  text=donor['id']+' '+path+'::'+name+'\n'+''.join(str(n)+': '+src[n-1]+'\n' for n in nums)+'\n'
  assert digest(text)==c['text_digest']
  idx=sid(i,c['key']);v={'text':text,'key':c['key']}
  assert idx not in cards or cards[idx]==v
  cards[idx]=v
 return cards
def main():
 verify('freeze_AE.sha256');u=Path(os.environ.get('AE_UPSTREAM','decisions.jl'));assert filehash(u)==Path('upstream_AE.sha256').read_text().strip()
 f=Path('results/AE.jsonl');assert filehash(f)==Path('results/AE.sha256').read_text().split()[0]
 d=Data();R=readmap(f);U=readmap(u);S=readmap(DATA);cnt=Counter()
 assert R.keys()==U.keys()==SCOPE.keys()
 for i,r in R.items():
  p=d.packet(i);lib=p['lib'];s=S[i];src=U[i];base=p['table'];slot=r['seat'];memo=set()
  assert r['arms']['D']['hash']==s['hash']==p['sha'];cnt['original_prompts']+=1
  cand=[]
  for fam,nm in CAT.items():
   for arm in nm:
    v=src[fam]['arms'][arm];name=fam+'_'+arm;e=r['evidence'][name]
    if v:
     assert e['incoming']==sid(i,v['key']) and v['id']==src['donor']['id'] and tuple(v['key']) not in set(map(tuple,p['bound']))
    else:assert e['stage']=='upstream_inactive'
    if e['stage']=='fit':
     cand.append(v);assert r['arms'][name]['new']==e['incoming'];cnt['admissions']+=1
    else:assert r['arms'][name]==r['arms']['near']
   assert r['common'][fam]==all(r['evidence'][fam+'_'+k]['stage']=='fit' for k in nm)
   for arm in nm:
    name=fam+'_'+arm
    assert r['arms'][name+'_common']==r['arms'][name if r['common'][fam] else 'near']
   for mode in ('near','interval','lex'):
    tag=fam+'_by_'+mode
    assert r['arms'][tag]==r['arms'][fam+'_full' if r['controls'][tag] else mode]
  cards=restored(i,cand,src['donor']) if cand else {}
  if cards:
   cnt['with_new_cards']+=1
   assert src['donor']['key'] not in [list(k) for k in p['base']]
  for mode,a in r['arms'].items():
   if a['slot'] is None:
    assert a==r['arms']['D'];continue
   assert slot==a['slot']==s['seat']
   old=base[slot];assert slot>=len(p['fallback']) and old not in p['fallback'] and str(old) not in p['facts']
   assert not re.search(r'(?<!\w)'+re.escape(p['keys'][old][1].rsplit('.',1)[-1])+r'(?!\w)',p['issue'])
   cnt['changed_arms']+=1
   if a['hash'] in memo:continue
   memo.add(a['hash']);oldcard=render(lib[old],slot)
   if a['new'] in cards:
    new=cards[a['new']];cnt['distinct_new_prompts']+=1
    assert tuple(new['key']) not in set(p['keys'])
   else:
    indices={v['index'] for v in s['methods']['S']['arms'].values() if v['hash']==a['hash']}
    assert len(indices)==1;new=lib[indices.pop()]
   assert sid(i,new['key'])==a['new'] and tuple(new['key']) not in p['base']
   c=render(new,slot);cost=d.m.count
   assert 0<len(c['lines'])==a['lines']<=len(oldcard['lines'])
   assert cost(c['source'])==a['source']<=cost(oldcard['source'])
   assert cost(compact(c))==a['card']<=cost(compact(oldcard))
   alt=base.copy();alt[slot]=len(lib)
   assert d.m.meter(i,p['issue'],lib+[new],alt)==(a['hash'],a['tokens']) and a['tokens']<=p['estimate']
   ids=[sid(i,k) for k in p['base']];ids[slot]=a['new'];assert len(set(ids))==r['width'] and digest(compact(ids))==a['ordered']
   cnt['distinct_replaced_prompts']+=1
 print('verified',dict(cnt))
if __name__=='__main__':main()
