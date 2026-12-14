from bench import *
def scope(label):
 path=Path('results/'+label+'.jsonl');meas=json.loads(Path('results/'+label+'_metrics.json').read_text())
 assert filehash(path)==meas['forecast_sha256'] and filehash(DATA)==PREV
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 R,S,G=readmap(path),readmap(DATA),readmap(lab);c=Counter();stats=Counter()
 for iid,row in R.items():
  meta=row['meta']
  if 'pool' not in meta:continue
  stats.update(meta['stats']);stats['processed']+=int(bool(meta['stats'].get('files') or meta['stats'].get('tests')))
  p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()));lib=p['library'];base=list(map(tuple,S[iid]['base']));sel=old_choices(S[iid])['near'];base[sel['seat']]=tuple(sel['key'])
  gap=set(map(tuple,G[iid]['targets']))-set(base)
  all_pool=set()
  for name,pool in meta['pools'].items():
   keys={tuple(lib[j]['key']) for j in pool};all_pool.update(keys)
   c[name+'_n']+=len(keys);c[name+'_gain']+=len(keys&gap);c[name+'_gain_'+row['split']]+=len(keys&gap)
  c['union_n']+=len(all_pool);c['union_gain']+=len(all_pool&gap);c['union_gain_'+row['split']]+=len(all_pool&gap)
 assert c['full_gain']==meas['groups']['clean']['potential']
 print(json.dumps({'scope':c,'stats':stats},sort_keys=True))
if __name__=='__main__':scope(sys.argv[1])
