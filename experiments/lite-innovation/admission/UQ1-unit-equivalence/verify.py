"""Recompute issue support counts from equivalence classes, not from answer keys."""
from collections import Counter,defaultdict
from pathlib import Path
from fractions import Fraction as F
import sys,json
def checks(rows):
 assert len(rows)==177 and [x['idx'] for x in rows]==list(range(177))
 guards=Counter(x['guard'] or 'eligible' for x in rows)
 assert guards['prior']==6
 groups=defaultdict(set)
 sizes=Counter()
 out={}
 def add(key,row,n=1):
  if n:groups[key].add((row['idx'],row['group']));sizes[key]+=n
 tests=['forms','unit_word','source_quantity','same_dimension','unequal_scale','raw','normalized','exact_cross_scale']
 channels=['seen','need','mixed','mention','any']
 totals=Counter()
 for x in rows:
  if x['guard']:continue
  totals['frozen_cards']+=x['ncards'];totals['identities']+=x['nkeys']
  if not x['q']:continue
  totals['cards_on_quantity_issues']+=x['ncards']
  totals['checked_identities']+=x['checked'];totals['filtered_cards']+=x['filtered'];totals['hidden_source_rows']+=x['hidden_source']
  scales=x['scales']
  assert len(scales)==len({(d,F(p,q))for d,p,q in scales})
  assert all(p>0 and q>0 and 0<=d<len(x['dims'])for d,p,q in scales)
  assert len(x['support'])<=x['checked']<=x['nkeys']
  for ch,nz,d,s,v,b,u,a in x['q']:
   assert ch in channels[:-1]and d==scales[s][0]
   cnt=Counter(forms=1)
   for us,records in x['support']:
    c=set()
    if u in us:c.add('unit_word')
    if records:c.add('source_quantity')
    for di,si,vi,bi,ui,ai in records:
     assert di==scales[si][0]
     if di==d:c.add('same_dimension')
     if di==d and s!=si:c.add('unequal_scale')
     if a==ai:
      assert (d,s,v,b,u)==(di,si,vi,bi,ui)
      c.add('raw')
     if b==bi:
      assert d==di
      c.add('normalized')
      if nz and s!=si:assert v!=vi;c.add('exact_cross_scale')
     if d==di and s==si:assert (b==bi)==(v==vi)
    cnt.update(c)
   for k,vv in cnt.items():
    for cc in [ch,'any']:add((cc,k),x,vv)
 for ch in channels:
  out[ch]={}
  for metric in tests:
   k=ch,metric;items=groups[k]
   out[ch][metric]=dict(issues=len(items),repositories=len({g for _,g in items}),count=sizes[k])
 gates={ch:out[ch]['exact_cross_scale']['issues']>=6 and out[ch]['exact_cross_scale']['repositories']>=2 for ch in ('seen','need','any')}
 return dict(positions=len(rows),guards=dict(guards),scans=dict(totals),channels=out,necessary=gates,unit='forms are issue occurrences; other counts are occurrence x distinct function identity, deduplicated across excerpts')
if __name__=='__main__':
 assert __debug__
 rows=[json.loads(s)for s in (Path(__file__).resolve().parent/'rows.jl').read_text().splitlines()]
 print(json.dumps(checks(rows),indent=2,sort_keys=True))
