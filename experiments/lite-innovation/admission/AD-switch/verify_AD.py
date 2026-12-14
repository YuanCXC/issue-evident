"""Recount route effects by issue, ceiling and exact tie-breaking probabilities."""
from predict_AD import *
from fractions import Fraction
def main():
 verify('freeze_AD.sha256');f=Path('results/AD.jsonl')
 assert filehash(f)==Path('results/AD.sha256').read_text().split()[0]
 r=readmap(f);s=readmap(DATA);assert filehash(DATA)==PREV
 g=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(g)==json.loads(Path('digests.json').read_text())[str(g)]
 gold=readmap(g);extra=readmap(P200);meas=json.loads(Path('results/AD_metrics.json').read_text())
 assert meas['forecast_sha256']==filehash(f)
 groups={};eligible=set();gain=set();harm=set();total=0;opt=0;refchanged=set()
 for i,t in r.items():
  p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()))
  lib=[tuple(c['key']) for c in p['library']+extra[i]['extra']]
  truth=set(map(tuple,gold[i]['targets']));base=list(map(tuple,s[i]['base']));a=t['arms']
  def fill(n):
   table=base.copy()
   for pos,j in a[n]['swaps']:table[pos]=lib[j]
   return table
  aa=fill('AA');q=fill('prior_top');ha=set(aa)&truth;hq=set(q)&truth
  total+=len(ha);opt+=max(len(ha),len(hq))
  assert len(ha|hq)==max(len(ha),len(hq))
  if aa!=q:eligible.add(i)
  assert bool(aa!=q)==t['meta']['eligible']
  if hq-ha:gain.add(i)
  if ha-hq:harm.add(i)
  if a['full']!=a['AA']:refchanged.add(i)
 assert (total,opt,len(eligible),len(gain),len(harm),len(refchanged))==(200,202,179,2,2,59)
 n=len(refchanged);freq={mode:Counter() for mode in ('natural','matched')};same={mode:0 for mode in freq};possible=0;guaranteed=0
 for pair in PAIRS:
  key=name(pair);ds=set()
  for i in eligible:
   m=s[i]['methods']['S']['arms']
   if m[pair[0]]['key']!=m[pair[1]]['key']:ds.add(i)
  if len(ds)>=n:locked=set();free=ds
  else:locked=ds;free=eligible-ds
  need=n-len(locked);must_include=gain-locked;must_avoid=harm&free
  if locked&harm or not must_include<=free or need<len(must_include) or len(free)-need<len(must_avoid):p=Fraction(0)
  else:p=Fraction(math.comb(len(free)-len(must_include)-len(must_avoid),need-len(must_include)),math.comb(len(free),need))
  possible+=int(bool(p));guaranteed+=int(p==1);row={'p_match_given_uniform_ties':str(p)}
  for mode in ('natural','matched'):
   arm=mode+'_'+key;chosen=set()
   for i,t in r.items():
    a=t['arms'];assert a[arm] in (a['AA'],a['prior_top'])
    if a[arm]!=a['AA']:chosen.add(i)
   if mode=='natural':assert chosen==ds
   else:assert len(chosen)==n and locked<=chosen<=locked|free
   quality=total+len(chosen&gain)-len(chosen&harm)
   assert quality==meas['groups']['clean']['arms'][arm]['covered']
   freq[mode][quality]+=1;same[mode]+=chosen==refchanged
   row[mode]=dict(count=len(chosen),hits=quality,different_from_ref=len(chosen^refchanged),
     discovery=meas['groups']['discovery']['arms'][arm]['covered'],audit=meas['groups']['audit']['arms'][arm]['covered'])
  groups[key]=row
 info={'eligible':len(eligible),'max':opt,'reference_switches':n,'beneficial':len(gain),'damaging':len(harm),'frequency':freq,'exact_same_assignment':same,'can_reach_under_some_tie_choice':possible,'reaches_under_all_tie_choices':guaranteed,'pairs':groups}
 Path('results/AD_recheck.json').write_text(json.dumps(info,sort_keys=True,indent=1)+'\n')
 print({k:v for k,v in info.items() if k!='pairs'})
 for mode in ['natural','matched']:
  print(mode,[(k,t[mode]['count'],t[mode]['different_from_ref']) for k,t in groups.items() if t[mode]['hits']==opt])
if __name__=='__main__':main()
