"""Post-hoc only. Never import this scorer from prediction."""
from predict_S import *
from collections import Counter,defaultdict
def main():
 verify('frozen_L.sha256')
 pred=Path('results/S.jsonl')
 assert filehash(pred)=='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
 assert fingerprint(pred,'S','full')==Path('prior_H.sha256').read_text().strip()
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 pp=readmap(pred);gg=readmap(lab);D=Data()
 region={z:{'totals':Counter(),'cross':Counter(),'breakdown':Counter(),'potential':Counter()} for z in ('clean','discovery','audit')}
 for iid,r in pp.items():
  if r['excluded'] or is_prior(iid):continue
  active=bool(r.get('methods',{}).get('S',{}).get('arms'))
  first=list(map(tuple,r['base']));old=set(first);new=old.copy()
  gold=set(map(tuple,gg[iid]['targets']));basehit=len(old&gold)
  if active:
   new.remove(first[r['seat']]);new.add(tuple(r['methods']['S']['arms']['full']['key']))
  assert old&gold<=new&gold and len(new)==len(old)
  now=len(new&gold);free=int(active and now==basehit)
  missing=gold-new
  pkt=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  wide={tuple(c['key']) for c in pkt['library'][:len(pkt['bound'])]};assert wide==set(map(tuple,pkt['bound']))
  W={k[0] for k in wide};N={k[0] for k in new};O={k[0] for k in old};F={k[0] for k in first[:10]}
  # Each incoming function is from a file already represented. An outgoing singleton may disappear.
  assert N<=O and F<=N
  rows=[];current=set();currentfit=set();crossfit=set();wideout=set();outside=set()
  if active and missing:
   x=Context(D,iid);assert x.active and reseat(x) and x.seat==r['seat']
  for k in sorted(missing):
   f=k[0];path='anchor10' if f in F else 'other_214D' if f in O else 'wide_file_only' if f in W else 'absent_file'
   identity='inside' if k in wide else 'outside'
   if k not in wide:
    access='unindexed';outside.add(k)
    if f in O:wideout.add(k)
   elif not active:access='no_fixed_action'
   else:
    fit=bool(x.feasible(k))
    access='fits' if fit else 'blocked'
    if fit:
     z=x.encode(k);assert z['tokens']<=x.result['cost']
     if f in O:currentfit.add(k)
     else:crossfit.add(k)
    if f in O:
     admitted=x.rank[k] in r['methods']['S']['pool']
     assert admitted==fit
     if admitted:current.add(k)
   rows.append((path,identity,access,f in N))
  assert currentfit==current
  for group in ('clean',r['split']):
   data=region[group];t=data['totals'];b=data['breakdown'];c=data['cross'];u=data['potential']
   t.update({'questions':1,'targets':len(gold),'base':basehit,'near':now,'active':int(active),'missing':len(missing),'missing_issues':int(bool(missing))})
   for path,identity,access,still in rows:
    c[(path,identity,access)]+=1
    b['same_file_214D' if path in ('anchor10','other_214D') else 'never_in_214D']+=1
    b['same_file_after_near' if still else 'absent_after_near']+=1
    b['identity_in_194' if identity=='inside' else 'identity_not_in_194']+=1
    b['no_194_file' if path=='absent_file' else 'has_194_file']+=1
    if not active:b['no_action_all']+=1
    elif identity=='outside':b['unindexed_all']+=1
    else:b['samefile_'+access if path in ('anchor10','other_214D') else 'otherfile_'+access]+=1
   t.update({'outside_194_in_214D_files':len(wideout),'outside_194_in_214D_files_active':len(wideout) if active else 0})
   u.update({'same_file_additional_issues':int(bool(currentfit) and free),'any_wide_file_additional_issues':int(bool(currentfit|crossfit) and free),'unindexed_samefile_issue_count_not_budget_checked':int(bool(wideout) and free),'otherfile_only_issue_count':int(bool(crossfit) and not currentfit and free),'all_missed_active_unfilled_issues_not_budget_checked':int(bool(missing) and free)})
 for key,data in region.items():
  t=data['totals'];b=data['breakdown'];u=data['potential']
  assert t['targets']-t['near']==t['missing']==sum(data['cross'].values())==b['same_file_214D']+b['never_in_214D']==b['identity_in_194']+b['identity_not_in_194']
  assert sum(b[k] for k in ('no_action_all','unindexed_all','samefile_fits','samefile_blocked','otherfile_fits','otherfile_blocked'))==t['missing']
  u['same_file_oracle_ceiling']=t['near']+u['same_file_additional_issues']
  u['any_wide_file_oracle_ceiling']=t['near']+u['any_wide_file_additional_issues']
  assert u['same_file_oracle_ceiling']<=u['any_wide_file_oracle_ceiling']<=t['targets']
  data['cross']={'/'.join(k):v for k,v in sorted(data['cross'].items())}
 assert tuple(region['clean']['totals'][k] for k in ('questions','targets','base','near','active','missing'))==(263,276,195,199,189,77)
 assert region['clean']['breakdown']['samefile_blocked']==1
 for key in region['clean']:
  for field,v in region['clean'][key].items():assert v==sum(region[a][key].get(field,0) for a in ['discovery','audit'])
 print(json.dumps(region,indent=1))
 Path('results/L_summary.json').write_text(json.dumps(region,indent=1)+'\n')
if __name__=='__main__':main()
