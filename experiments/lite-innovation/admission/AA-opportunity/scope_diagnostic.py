"""Post-score aggregate opportunity check. Run only after reproducing predictions and metric hash."""
from bench import *
def diagnose(label):
 path=Path('results/'+label+'.jsonl');meas=json.loads(Path('results/'+label+'_metrics.json').read_text())
 assert filehash(path)==meas['forecast_sha256'] and filehash(DATA)==PREV
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 R,S,G=readmap(path),readmap(DATA),readmap(lab);c=Counter()
 for iid,row in sorted(R.items()):
  meta=row['meta']
  if 'pool' not in meta:continue
  c['dual']+=1;c['plans']+=meta.get('plan_count',0);c.update(meta.get('active',{}))
  p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()));lib=p['library'];base=list(map(tuple,S[iid]['base']));sel=old_choices(S[iid])['near'];base[sel['seat']]=tuple(sel['key'])
  gap=set(map(tuple,G[iid]['targets']))-set(base)
  for pool in ('pool','A_pool'):
   if pool not in meta:continue
   keys={tuple(lib[j]['key']) for j in meta[pool]};c[pool+'_n']+=len(keys);c[pool+'_gain']+=len(keys&gap);c[pool+'_gain_'+row['split']]+=len(keys&gap)
 assert c['pool_gain']==meas['groups']['clean']['potential']
 print(json.dumps(c,sort_keys=True))
if __name__=='__main__':diagnose(sys.argv[1])
