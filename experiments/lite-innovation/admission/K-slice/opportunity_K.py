"""Post-score reach bounds for the fixed archived identity catalogue only."""
from policy import *
def main():
 pred=Path('results/K.jsonl')
 assert filehash(pred)==Path('results/K.sha256').read_text().split()[0]
 pp=readmap(pred);gg=readmap(BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl')
 agg={}
 for iid,row in pp.items():
  if is_prior(iid) or row['excluded']:continue
  k=row.get('methods',{}).get('K',{})
  if 'arms' not in k:continue
  packet=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  gold=set(map(tuple,gg[iid]['targets']));near=tuple(k['arms']['near']['key']);unfit=set(k['unfit']);base=set(map(tuple,row['base']))
  group=[('all_unfit',k['unfit']),*list(k['proposals'].items())]
  for arm,new in group:
   assert set(new)<=unfit
   candidates={tuple(packet['library'][j]['key']) for j in new}
   assert not (candidates&base)
   for g in ['clean263',row['split']]:
    v=agg.setdefault(g,{}).setdefault(arm,Counter())
    v['n']+=1;v['new_candidate_issues']+=bool(new)
    v['new_candidates']+=len(new)
    v['new_gold_candidates']+=len(candidates&gold)
    v['possible_net_gain_over_near']+=bool(candidates&gold) and near not in gold
    v['used_issues']+=int(arm in k['arms'] and 'slice' in k['arms'][arm])
    v['used_on_gold']+=int(arm in k['arms'] and 'slice' in k['arms'][arm] and tuple(k['arms'][arm]['key']) in gold)
 Path('results/K_opportunities.json').write_text(json.dumps(agg,indent=1)+'\n')
 print(json.dumps(agg['clean263'],indent=1))
if __name__=='__main__':main()
