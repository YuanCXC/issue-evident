"""Read labels for the sealed 177-case cohort, after rendering verification, and export only aggregates."""
from common import *
LABELS=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
def sign(w,l):
 n=w+l
 return min(1.,2*sum(math.comb(n,j) for j in range(min(w,l)+1))/2**n) if n else None
def paired(rows,a,b):
 gain=harm=w=l=trade=shared=0
 for r in rows:
  x,y=r['hits'][a],r['hits'][b];gain+=len(x-y);harm+=len(y-x);w+=int(len(x)>len(y));l+=int(len(y)>len(x));trade+=int(x!=y and len(x)==len(y))
  shared+=len(x&y)
 return dict(added=gain,displaced=harm,shared=shared,net=gain-harm,wins=w,losses=l,equal_trade=trade,sign_p=sign(w,l))
def ledger(rows):
 hits={a:sum(len(r['hits'][a]) for r in rows) for a in ('194','D','S',*ARMS)}
 return dict(n=len(rows),targets=sum(r['targets'] for r in rows),hits=hits,
  vs_D={n:paired(rows,n,'D') for n in ['S',*ARMS]},full_vs={n:paired(rows,'full',n) for n in ('S',*ARMS) if n!='full'},
  tight_vs_no_pool=paired(rows,'tight','no_pool'))
def solo(p,m,oldpos,candidate):
 # Count exact feasibility, independent of the S file and top-ten ranking rules.
 old=p['lib'][p['table'][oldpos]]
 if not fits(scalar(render(candidate,oldpos),m),scalar(render(old,oldpos),m)):return False
 t=p['table'].copy();t[oldpos]=len(p['lib'])
 return m.meter(p['iid'],p['issue'],p['lib']+[candidate],t)[1]<=p['estimate']
def qualify(p,m,r,k,j,amount,by,c):
 baseline=r['ref']
 adopted=clip(p['lib'][j],amount);primary=p['lib'][j]
 c['recovered']+=1
 if j not in r['union']['private']:c['outside_private_support']+=1
 if j not in r['union']['equal']:c['outside_equal_support']+=1
 if not any(solo(p,m,n,adopted) for n in r['seats']):c['chosen_prefix_too_large_at_each_original_slot']+=1
 if not any(solo(p,m,n,clip(primary,length)) for n in r['eligible'] for length in range(2,min(8,len(primary['source_lines']))+1)):c['no_prefix_fits_any_mutable_tail']+=1
 if not baseline:
  c['no_S_seat']+=1;return
 n,b=baseline
 c['S_seat']+=1;c['already_S_hit']+=int(p['keys'][b]==k)
 c['S_file_unrepresented']+=int(k[0] not in {k0[0] for k0 in p['base']})
 old=any(solo(p,m,n,p['lib'][a]) for a in by[k] if p['lib'][a]['source_lines'])
 c['any_archived_card_fits_S']+=int(old)
 c['not_installable_archived_S']+=int(not old)
 same=solo(p,m,n,adopted);c['chosen_prefix_fits_S']+=int(same)
 c['only_prefix_helps_selected_S']+=int(same and not old)
 anyprefix=any(solo(p,m,n,clip(primary,length)) for length in range(2,min(8,len(primary['source_lines']))+1))
 c['any_prefix_fits_S']+=int(anyprefix)
 c['inaccessible_S_both_archived_and_prefix']+=int(not old and not anyprefix)
def main():
 verify_files();check_file('method.sha256');check_file('verify.sha256');check_file('results/prediction.sha256')
 verified=json.loads(Path('results/verification.json').read_text());assert verified['prediction']==filehash('results/decisions.jl')
 meta=json.loads(Path('results/design.json').read_text());assert verified['cases']['verified_interventions']==len(ARMS)*meta['active']
 assert filehash(LABELS)==DIGEST[str(LABELS)]
 G=select(LABELS);d=Reader()
 R={r['id']:r for r in map(json.loads,Path('results/decisions.jl').read_text().splitlines())};assert R.keys()==SCOPE
 rows=[];counts=Counter();by_arm={a:Counter() for a in ('full','no_pool','tight','equal','no_protect')}
 for i in sorted(d.ref):
  r=R[kh(i)];p=d.packet(i);assert G[i]['snapshot_id']==p['snapshot_id']
  g=set(map(tuple,G[i]['targets']));B=set(map(tuple,p['bound']));base=set(p['base'])
  hits={'D':base&g,'S':base&g,'194':B&g}
  if r['ref']:
   n,j=r['ref'];hits['S']=((base-{p['base'][n]})|{p['keys'][j]})&g
  for name in ARMS:hits[name]=hits['D']
  omitted=(g&B)-base;counts['raw_missing']+=len(omitted)
  if r['draw']:
   by=archived(p)
   counts['active_missing']+=len(omitted);counts['active_with_missing']+=int(bool(omitted))
   sets={'shortlist':r['offers'],**r['union']}
   eligible={name:{p['keys'][j] for j in q}&omitted for name,q in sets.items()}
   for name,vs in eligible.items():
    counts[name+'_targets']+=len(vs);counts[name+'_candidate_issues']+=int(bool(vs))
   for a in ('private','equal'):
    counts['shared_outside_'+a]+=len(eligible['shared']-eligible[a])
    counts['shared_outside_'+a+'_issues']+=int(bool(eligible['shared']-eligible[a]))
   retired={p['base'][n] for n in r['seats']};counts['retired_targets']+=len(g&retired);counts['retired_target_issues']+=int(bool(g&retired))
   for name,a in r['draw'].items():
    ins={p['keys'][j] for n,j,h in a['swaps']};assert len(ins)==3 and not (base&ins)
    hits[name]=((base-retired)|ins)&g
    assert hits['D']-hits[name]==retired&g
    if name in by_arm:
     for n,j,h in a['swaps']:
      k=p['keys'][j]
      if k in g:qualify(p,d.m,r,k,j,h,by,by_arm[name])
  rows.append(dict(repo=i.split('__')[0],targets=len(g),hits=hits,active=bool(r['draw']),has_slot=bool(r['ref'])))
 allg=ledger(rows)
 assert (allg['n'],allg['targets'],allg['hits']['194'],allg['hits']['D'],allg['hits']['S'])==(177,186,170,135,137)
 groups={'development':allg,'active':ledger([r for r in rows if r['active']]),'active_S':ledger([r for r in rows if r['active'] and r['has_slot']]),'active_without_S':ledger([r for r in rows if r['active'] and not r['has_slot']])}
 cuts={};repos={r['repo'] for r in rows}
 for a in ('D','S',*ARMS):
  if a=='full':continue
  vals=[paired([r for r in rows if r['repo']!=repo],'full',a)['net'] for repo in repos]
  cuts[a]=dict(min=min(vals),max=max(vals),positive=sum(t>0 for t in vals),ties=vals.count(0),negative=sum(t<0 for t in vals))
 screens={'opportunity':meta['active']>=20 and min(meta['different'][n] for n in ('no_pool','no_protect','equal'))>=5,
 'stronger_than_D_S_and_controls':all(allg['hits']['full']>allg['hits'][a] for a in ('D','S',*ARMS) if a not in ('full','tight')),
 'new_target_needs_sharing':by_arm['full']['outside_private_support']>0,
 'tight_wins':allg['tight_vs_no_pool']['net']>0}
 out=dict(prediction=verified['prediction'],aggregate=groups,opportunity=dict(counts),actual_installation={a:dict(c) for a,c in by_arm.items()},repositories=len(repos),remove_one=cuts,gates=screens,passed=all(screens.values()))
 Path('results/summary.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print('development',allg['hits']);print('pools',dict(counts));print('full qualification',dict(by_arm['full']));print('gates',screens)
if __name__=='__main__':main()
