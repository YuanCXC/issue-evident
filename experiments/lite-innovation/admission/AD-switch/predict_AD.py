"""Stress test the already-known full-vs-interval table routing result; outputs always reuse an original, sealed table."""
from predict_AC import ARCHIVE,decide
from project_AC import *
from bench import *
SCALES=('full','end','center','interval','ordinal','visible_center','first5','first20','lex')
PAIRS=list(itertools.combinations(SCALES,2))
TARGET=('full','interval')
def name(pair):return pair[0]+'__'+pair[1]
def mismatch(row,pair):
 if not row['meta']['eligible']:return False
 ks=row['meta']['nominations']
 return ks[pair[0]]!=ks[pair[1]]
def run():
 verify('freeze_AD.sha256');assert filehash(DATA)==PREV
 S=readmap(DATA);d=Data();rows=[];t=time.time();expected={}
 for i,s in sorted(S.items()):
  if s['excluded'] or is_prior(i):continue
  arms,info=decide(d,i,s,ARCHIVE[i]);arms.pop('alternative',None)
  expected[i]={'arms':{n:{f:arms[n][f] for f in ('swaps','hash','tokens')} for n in BASE_ARMS}}
  arms['AA']=arms.pop('full')
  # Anonymous integer equivalence labels for source nominations on this question.
  anon={}
  ids={}
  if info['eligible']:
   for n in SCALES:
    k=tuple(s['methods']['S']['arms'][n]['key']);ids[n]=anon.setdefault(k,len(anon))
   assert info['disagree']==int(ids['full']!=ids['interval'])
  rows.append(dict(iid=i,repo=i.split('__')[0],split=s['split'],arms=arms,meta={'eligible':info['eligible'],'nominations':ids}))
  if len(rows)%50==0:print(len(rows),round(time.time()-t,1),flush=True)
 assert seal(expected)==Path('parent_AC.sha256').read_text().strip()
 eligible=[r for r in rows if r['meta']['eligible']]
 k=sum(mismatch(r,TARGET) for r in eligible)
 assert len(eligible)==179 and k==59
 for pair in PAIRS:
  order=sorted(eligible,key=lambda r:(not mismatch(r,pair),digest('AD-share-cut:'+r['iid'])))
  selected={r['iid'] for r in order[:k]}
  for r in rows:
   a=r['arms'];natural=bool(mismatch(r,pair))
   a['natural_'+name(pair)]=a['prior_top' if natural else 'AA']
   a['matched_'+name(pair)]=a['prior_top' if r['iid'] in selected else 'AA']
   if pair==TARGET:
    a['full']=a['prior_top' if natural else 'AA']
    r['meta']['active']={'full':int(natural)}
    assert a['full']==a['matched_'+name(pair)]
 dest=Path('results/AD.jsonl');dest.write_text(''.join(compact(r)+'\n' for r in rows))
 h=filehash(dest);Path('results/AD.sha256').write_text(h+'  '+str(dest)+'\n')
 print(h,len(rows),len(eligible),len(PAIRS),k)
if __name__=='__main__':run()
