"""Report totals, direct paired tests and known strong-control rescue retention. No source text."""
from policy import *
from score import pair
def main(label):
 rows=readmap(Path('results/'+label+'_scored.jsonl'))
 out={}
 for z in label:
  arms=list(next(iter(rows.values()))[z]['coverage'])
  baseline='full' if z=='S' else 'near'
  totals={}
  for name in ['full_archive','not_abstained','clean263','dev_clean','audit_clean']:
   grp=[r for r in rows.values() if name=='full_archive' or (not r['excluded'] and (name=='not_abstained' or not is_prior(r['iid']) and (name=='clean263' or r['split']==('audit' if name=='audit_clean' else 'discovery'))))]
   entry=totals[name]={'n':len(grp),'targets':sum(r['targets'] for r in grp),'original':sum(r['original'] for r in grp),'swaps':sum(r[z]['active'] for r in grp),'arms':{}}
   def recovered(r,key):return bool(r[z]['gain'][key])
   for arm in arms:
    diffs=[r[z]['coverage'][arm]-r[z]['coverage'][baseline] for r in grp];w=sum(v>0 for v in diffs);l=sum(v<0 for v in diffs)
    main=[r[z]['coverage']['full']-r[z]['coverage'][arm] for r in grp];x=sum(v>0 for v in main);y=sum(v<0 for v in main)
    a=entry['arms'][arm]=dict(hit=sum(r[z]['coverage'][arm] for r in grp),new=sum(r[z]['gain'][arm] for r in grp),lost=sum(r[z]['harm'][arm] for r in grp),retained=sum(recovered(r,arm) and recovered(r,baseline) for r in grp),changed=sum(r[z]['incoming'][arm]!=r[z]['incoming'][baseline] for r in grp),vs_near=[w,l,pair(w,l)],full_vs_this=[x,y,pair(x,y)])
   print(name,entry['n'],entry['targets'],entry['original'],entry['swaps'],{arm:(a['hit'],a['new'],a['lost'],a['retained']) for arm,a in entry['arms'].items()})
  gains=[r for r in rows.values() if r[z]['gain'][baseline]]
  assert len(gains)==4
  out[z]={'groups':totals,'prior_gain_matrix':{r['iid']:[a for a in arms if r[z]['gain'][a]] for r in gains}}
  print(out[z]['prior_gain_matrix'])
 Path('results/'+label+'_summary.json').write_text(json.dumps(out,indent=2,ensure_ascii=False)+'\n')
if __name__=='__main__':main(sys.argv[1])
