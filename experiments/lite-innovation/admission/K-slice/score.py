"""Read 159 labels only after validating sealed, route-specific predictions."""
from context import *
def pair(a,b):
 n=a+b
 return min(1.,2*sum(math.comb(n,i) for i in range(min(a,b)+1))/2**n) if n else None
def score(label):
 out=Path('results');verify('frozen_'+label+'.sha256')
 pred=out/(label+'.jsonl');h=filehash(pred)
 assert h==(out/(label+'.sha256')).read_text().split()[0]
 rows=list(readmap(pred).values())
 p=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(p)==json.loads(Path('digests.json').read_text())[str(p)]
 gg=readmap(p);assert len(rows)==len(gg)==299 and set(gg)=={z['iid'] for z in rows}
 dev='--dev' in sys.argv
 if dev:rows=[r for r in rows if r['split']=='discovery' and not r['excluded']]
 armnames={z:sorted({arm for r in rows for arm in r.get('methods',{}).get(z,{}).get('arms',{})}|{'full'}) for z in label}
 for r in rows:
  iid=r['iid'];gold=set(map(tuple,gg[iid]['targets']));base=list(map(tuple,r['base']));assert len(set(base))==len(base) in (25,26)
  r['targets']=len(gold);r['original']=len(gold&set(base))
  if not r['excluded']:
   packet=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
   keys=[tuple(z['key']) for z in packet['library'][:len(packet['bound'])]]
  for z in label:
   fam=r.get('methods',{}).get(z,{})
   arms=fam.get('arms',{});assert not arms or set(arms)==set(armnames[z])
   opportunity={keys[j] for j in fam.get('pool',[])}&gold-set(base)
   g=r[z]=dict(active=bool(arms),opportunity=len(opportunity),incoming={},triggered_gold=int(bool(arms and opportunity)),coverage={},gain={},harm={},costdelta={})
   for name in armnames[z]:
    sel=base.copy();g['incoming'][name]=None;g['costdelta'][name]=0
    if name in arms:
     member=arms[name];i=r['seat']
     if member.get('keep'):
      assert member['key']==r['old']==list(base[i])
     else:
      assert not r['excluded'] and list(base[i])==r['old'] and tuple(member['key']) not in set(base)
      assert member['tokens']<=r['cost'] and member['card']<=r['oldcard'] and member['srctokens']<=r['oldtokens'] and member['lines']<=r['oldlines']
      sel[i]=tuple(member['key']);g['incoming'][name]=member['key'];g['costdelta'][name]=member['tokens']-r['cost']
      assert len(set(sel))==r['width']
    g['coverage'][name]=len(gold&set(sel));g['gain'][name]=len((set(sel)-set(base))&gold);g['harm'][name]=len((set(base)-set(sel))&gold)
    assert g['coverage'][name]==r['original']+g['gain'][name]-g['harm'][name]
 methods=['all','eligible','protected','eligible_non_design','design','discovery','audit','non_design_carry','audit_carry']
 if dev:methods=['discovery']
 ss={'predictions':h,'groups':{}}
 for region in methods:
  grp=[r for r in rows if {'all':True,'eligible':not r['excluded'],'protected':r['excluded'],'eligible_non_design':not r['excluded'] and r['split']!='design','non_design_carry':r['split']!='design','audit_carry':r['split']=='audit'}.get(region,not r['excluded'] and r['split']==region)]
  g=ss['groups'][region]=dict(n=len(grp),targets=sum(r['targets'] for r in grp),original=sum(r['original'] for r in grp))
  print(region,g['n'],g['targets'],g['original'])
  for z in label:
   fam=g[z]={'trigger':sum(r[z]['active'] for r in grp),'opportunity':sum(bool(r[z]['opportunity']) for r in grp),'triggered_gold':sum(r[z]['triggered_gold'] for r in grp),'arms':{},'paired':{}}
   for a in armnames[z]:
    f=fam['arms'][a]={k:sum(r[z][k][a] for r in grp) for k in ('coverage','gain','harm','costdelta')}
    f['swap']=sum(bool(r[z]['incoming'][a]) for r in grp)
   for a in ['original']+[k for k in armnames[z] if k!='full']:
    diff=[r[z]['coverage']['full']-(r['original'] if a=='original' else r[z]['coverage'][a]) for r in grp]
    wins=sum(x>0 for x in diff);loss=sum(x<0 for x in diff)
    fam['paired'][a]=dict(different=sum(r[z]['incoming']['full']!=(None if a=='original' else r[z]['incoming'][a]) for r in grp),wins=wins,losses=loss,net=sum(diff),p=pair(wins,loss))
   print(z,'trigger',fam['trigger'],'opportunity',fam['opportunity'],'triggered_gold',fam['triggered_gold'],'score',{n:(v['coverage'],v['gain'],v['harm']) for n,v in fam['arms'].items()},'vs',{n:(v['different'],v['net']) for n,v in fam['paired'].items()})
 if dev:return
 assert ss['groups']['all']['targets']==321 and ss['groups']['all']['original']==236
 (out/(label+'_metrics.json')).write_text(json.dumps(ss,ensure_ascii=False,indent=2)+'\n')
 (out/(label+'_scored.jsonl')).write_text(''.join(compact({k:r[k] for k in ['iid','split','excluded','targets','original',*label]})+'\n' for r in rows))
if __name__=='__main__':score(sys.argv[1])
