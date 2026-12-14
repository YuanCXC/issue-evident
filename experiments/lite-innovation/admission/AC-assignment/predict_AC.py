"""Two-slot assignment under fixed first- and second-card resource constraints."""
from bench import *
from project_AC import BASE_ARMS
ARCHIVE=json.loads(Path('actions_AC.json').read_text())
def decide(d,iid,s,source):
 rec={};meta={'eligible':False,'reason':'not dual'}
 if not source['near']:
  assert not any(source.values())
  base=dict(swaps=[],tokens=s['cost'],hash=s['hash'])
  return {n:base for n in BASE_ARMS},meta
 p=d.packet(iid);lib=p['lib'];memo={}
 def render_pair(seq):
  ids=tuple(tuple(v) for v in seq)
  if ids not in memo:
   t=p['table'].copy()
   for pos,j in seq:t[pos]=j
   assert len(set(p['keys'][j] for j in t))==len(t)
   h,c=d.m.meter(iid,p['issue'],lib,t)
   memo[ids]=dict(swaps=seq,tokens=c,hash=h) if c<=s['cost'] else None
  return memo[ids]
 for key,seq in source.items():
  rec[key]=render_pair(seq);assert rec[key]
 a=source['full'];q=source['prior_top']
 if len(a)!=2:return rec,meta
 near=p['keys'][source['near'][0][1]];interval=p['keys'][source['interval'][0][1]]
 n1,n2=[n for n,j in q];assert [n for n,j in a]==[n1,n2]
 ak=p['keys'][a[1][1]];qk=p['keys'][q[1][1]]
 meta['disagree']=int(near!=interval)
 if ak==qk:meta['reason']='same nominee';return rec,meta
 assert near not in (ak,qk)
 x=Context(d,iid);at(x,n1)
 for name,first,second in [('AA_at_first',ak,q[1]),('Q_at_first',qk,a[1])]:
  b=x.feasible(first)
  if not b:continue
  row=render_pair([[n1,b[0]],second])
  if row:
   rec['alternative']=row
   return rec,{'eligible':True,'reason':name,'disagree':int(near!=interval)}
 meta['reason']='no joint fit'
 return rec,meta
def run():
 verify('freeze_AC.sha256');assert filehash(DATA)==PREV
 S=readmap(DATA);d=Data();rows=[];t=time.time()
 for iid,s in sorted(S.items()):
  if s['excluded'] or is_prior(iid):continue
  raw,meta=decide(d,iid,s,ARCHIVE[iid])
  rows.append(dict(iid=iid,repo=iid.split('__')[0],split=s['split'],arms=raw,meta=meta))
  if len(rows)%50==0:print(len(rows),round(time.time()-t,1),flush=True)
 eligible=[r['iid'] for r in rows if r['meta']['eligible']]
 n=sum(r['meta']['disagree'] for r in rows if r['meta']['eligible'])
 matched=set(sorted(eligible,key=lambda i:digest('position-collision-AC:'+i))[:n])
 for r in rows:
  m=r['meta'];a=r['arms'];aa=a.pop('full');q=a['prior_top'];a['AA']=aa
  proposal=a.pop('alternative',None)
  selected=m['eligible'] and m['disagree']
  if proposal is None:proposal=q
  a['full']=proposal if selected else q
  a['always_pair']=proposal
  a['reverse']=proposal if m['eligible'] and not m['disagree'] else q
  a['quota']=proposal if r['iid'] in matched else q
  a['switch_only']=aa if selected else q
  a['other_default']=proposal if selected else aa
  m['active']={'full':int(selected),'quota':int(r['iid'] in matched)}
  m['pool']=[j for pos,j in proposal['swaps']] if selected else []
 path=Path('results/AC.jsonl');path.write_text(''.join(compact(r)+'\n' for r in rows))
 h=filehash(path);Path('results/AC.sha256').write_text(h+'  '+str(path)+'\n')
 print(h,len(rows),Counter(r['meta']['reason'] for r in rows),n)
if __name__=='__main__':run()
