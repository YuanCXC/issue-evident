"""Recount only the anonymized projection. No original material, labels or third-party dependencies."""
from pathlib import Path
import json,sys,hashlib
from collections import Counter,defaultdict
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from contracts import collide,closed
from observe import STRICT
DIGEST='256522698c83c7e0cbccdd30e665b7c6fb8f3b582d75ba7e2112079605aa0c5f'
def nums(items):
 return dict(issues=len({u for u,g in items}),repositories=len({g for u,g in items}),units=len(items))
def count(rows,tag):
 flags=defaultdict(list);events=Counter();effects=Counter()
 def fire(k,n=1):
  if n:flags[k].extend([(i,z)]*n)
 stages=['syntax','d0','d1','d3']
 for row in rows:
  i=row['id'];z=row['repo']
  for group in row.get('groups',[]):
   evid=group['obs']
   obs=[(c,w)for c,w in evid if (tag=='all' or tag=='measured'and w is not None or tag=='linked' or tag==c)]
   if tag!='all' and not obs:continue
   if tag=='all' and not group['cand']:continue
   fire('groups');fire('records',len(obs))
   opt=group['cand'];auth=[v for v in opt if v['prop']]
   fit=[v for v in auth if v['fit']]
   relax=[v for v in auth if v['relax']]
   for name,pool in [('name',opt),('source',auth),('fit',fit),('relax',relax)]:
    fire(name,len(pool))
    fire(name+'_paired_group',int(len(pool)>=2))
    if pool:fire(name+'_records',len(obs))
    if len(pool)>=2:fire(name+'_paired_records',len(obs))
   if len(fit)>=2 and any(v['in_Q']for v in fit):fire('paired_current_Q')
   for v in auth:
    p=v['prop'];d=p['domains'];k=p['defs']
    assert len(d)==4 and k[0]==1 and 1<=k[1]<=32 and 1<=k[2]<=32
    assert 0<=p['upper']<=2
    if p['upper']==2:fire('raw2')
    if k[2]>1:fire('summarized')
    if k[2]>k[1]:fire('deeper')
    if d[1]!=d[2]:fire('bag_shift_01')
    if d[2]!=d[3]:fire('bag_shift_13')
    if d[1]!=d[2] and not closed(d[1])and not closed(d[2]):fire('still_open_01')
    if not closed(d[1])and closed(d[2]):fire('closed_01')
    if not closed(d[2])and closed(d[3]):fire('closed_13')
    if v['fit'] and len(fit)>=2:
     if k[2]>k[1]:fire('paired_fit_deeper')
     if d[1]!=d[2]:fire('paired_fit_shift_01')
     if not closed(d[1])and closed(d[2]):fire('paired_fit_closed_01')
     if d[2]!=d[3]:fire('paired_fit_shift_13')
    for a,x in zip(stages,d):
     if closed(x):fire(a+'_closed')
     if not x:fire(a+'_no_normal')
    for n in (0,1,2):
     effects[stages[n+1]+'_visits']+=k[n];effects[stages[n+1]+'_steps']+=p['nodes'][n]
   for ch,w in obs:
    events[ch]+=1
    if w is None:continue
    fire('actual')
    for aa,stage in enumerate(stages):
     incompatible=[v for v in auth if collide(v['prop']['domains'][aa],w)]
     possible=[v for v in auth if not collide(v['prop']['domains'][aa],w)]
     fire(stage+'_contradiction',len(incompatible))
     if incompatible and possible:fire(stage+'_contrast')
    for v in auth:
     d=v['prop']['domains'];hits=[collide(t,w)for t in d]
     assert not any(hit and not closed(out)for hit,out in zip(hits,d))
     if hits[-1]and not hits[1]and not hits[2]:
      fire('deep_only')
      if v in fit and any(u!=v and closed(u['prop']['domains'][-1])and not collide(u['prop']['domains'][-1],w)for u in fit):
       fire('ready')
 for name in ('name','source','fit','relax','groups','records','name_paired_group','source_paired_group','fit_paired_group','summarized','deeper','raw2','bag_shift_01','bag_shift_13','closed_01','closed_13','paired_fit_deeper','paired_fit_closed_01','paired_fit_shift_13','paired_current_Q'):
  flags[name]
 if tag=='measured':
  for name in [k+s for k in stages for s in ('_closed','_contradiction','_contrast')]+['deep_only','ready']:flags[name]
 return dict(units={k:nums(v)for k,v in flags.items()},records=events,work=effects)
def opportunity(active):
 # Post-count only: the primary gate is unchanged. Covered groups need not contain the incumbent.
 flat=[(r,g) for r in active for g in r['groups']]
 candidates=[v for r,g in flat for v in g['cand']]
 assert all(x['fit']==x['relax']for x in candidates)
 cur=[];hist=Counter()
 for r,g in flat:
  assert sum(v['in_Q']for v in g['cand'])<=1
  choices=[v for v in g['cand']if v['fit']and v['prop']]
  if any(v['in_Q'] for v in choices):
   cur.append(dict(issue=r['id'],repo=r['repo'],feasible_including_incumbent=len(choices),
       strict_records=sum(w is not None for c,w in g['obs']),any_records=len(g['obs']),
       changed_13=sum(v['prop']['domains'][2]!=v['prop']['domains'][3]for v in choices)))
  if any(w is not None for _,w in g['obs']):
   for v in g['cand']:
    if v['in_D']:hist['in_D']+=1
    elif v['in_Q']:hist['in_Q_seat2']+=1
    elif not r['caps']:hist['no_second_seat']+=1
    else:hist['other']+=1
 return dict(card_fit_before_source=sum(v['fit']for v in candidates),
   card_fit_excluded=sum(v['fit']and not v['prop']for v in candidates),
   relaxed_extra=sum(v['relax']and not v['fit']for v in candidates),
   measured_candidates=hist,incumbent_groups=cur)
def report(raw):
 assert hashlib.sha256(raw).hexdigest()==DIGEST
 rows=list(map(json.loads,raw.splitlines()));assert len(rows)==177
 assert [x['id'] for x in rows]==list(range(177))
 active=[r for r in rows if not r['guard']]
 trace=Counter();guards=Counter();events=Counter();times=Counter();seats=Counter()
 for r in rows:
  assert 0<=r['repo']<12
  if r['guard']:
   assert set(r)=={'id','repo','guard'}
   guards[r['guard']]+=1;continue
  trace.update(r['trace'])
  seats[r['nslots']]+=1
  assert (r['nslots']==2)==bool(r['caps'])
  assert sum(c['prop']is not None for g in r['groups']for c in g['cand'])==r['trace'].get('verified',0)
  for g in r['groups']:
   assert g['n']>=1
   for ch,w in g['obs']:
    assert (ch in STRICT)==(w is not None)
    events[ch]+=1
   for c in g['cand']:
    if c['fit']:assert not c['in_D'] and c['relax']
    if c['meter']:
     assert r['caps'] and all(x<=y for x,y in zip(c['meter'][:3],r['caps'][:3]))
     assert bool(c['relax'])==(c['meter'][3]<=r['caps'][3])
    else:assert not c['fit']and not c['relax']
    if c['prop']:times[','.join(map(str,c['prop']['defs']))]+=1
 assert len(active)+sum(guards.values())==177
 strata={k:count(active,k)for k in ['all','measured','linked','nonliteral','print','demand']}
 s=strata['measured']['units']['ready']
 return dict(scope=len(rows),active=len(active),guards=guards,repositories=len({r['repo']for r in active}),
             original_seats=seats,source=trace,old_seen_records=sum(r['old_seen']for r in active),
             old_seen_issues=sum(bool(r['old_seen'])for r in active),channels={x:events[x]for x in sorted(STRICT|events.keys())},
             strata=strata,postcount=opportunity(active),definitions_by_depth=times,feasible=s['issues']>=6 and s['repositories']>=2,
             scores=None,comparison_with_lexical=None,comparison_with_identity=None)
if __name__=='__main__':
 assert __debug__
 print(json.dumps(report((HERE/'rows.jl').read_bytes()),ensure_ascii=False,sort_keys=True,indent=1))

