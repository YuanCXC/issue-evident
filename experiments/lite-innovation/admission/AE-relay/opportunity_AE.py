"""After scoring only. Confirm whether any originally missing target existed anywhere in either full generator's proposal support."""
from relay_source import *
def KH(k):return hashlib.sha256(json.dumps(k,separators=(',',':')).encode()).hexdigest()
def main():
 verify('freeze_AE.sha256')
 up=Path(os.environ.get('AE_UPSTREAM','decisions.jl'));assert filehash(up)==Path('upstream_AE.sha256').read_text().strip()
 pred=Path('results/AE.jsonl');assert filehash(pred)==Path('results/AE.sha256').read_text().split()[0]
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 U=readmap(up);R=readmap(pred);G=readmap(lab)
 assert U.keys()==SCOPE.keys()==R.keys()
 out={}
 for split in ('all','discovery','audit'):
  z=out[split]={'I1':Counter(),'I2':Counter(),'union':Counter()}
  for i,t in SCOPE.items():
   if split!='all' and t!=split:continue
   p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()))
   assert G[i]['snapshot_id']==U[i]['snapshot_id']==R[i]['snapshot']==p['snapshot_id']
   old=set(map(tuple,p['bound']));missing=set(map(KH,set(map(tuple,G[i]['targets']))-old))
   raw=set();fit=set()
   for group in z:
    if group!='union':
     u=U[i][group];a,b=set(u['raw']),set(u['fit'])
     assert b<=a and len(a)==len(u['raw']) and len(b)==len(u['fit'])
     assert bool(u['arms']['full'])==bool(b)
     if b:assert KH(u['arms']['full']['key']) in b
     raw|=a;fit|=b
    else:a,b=raw,fit
    eligible=R[i]['seat'] is not None
    z[group].update(dict(issues=1,missing=len(missing),raw=len(a),fitting=len(b),raw_issues=int(bool(a)),fitting_issues=int(bool(b)),
      raw_missing=len(missing&a),fitting_missing=len(missing&b),with_S_slot_fitting=len(b)*int(eligible),
      with_S_slot_missing=len(missing&b)*int(eligible)))
 outpath=Path('results/AE_opportunity.json')
 outpath.write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out['all'])
if __name__=='__main__':main()
