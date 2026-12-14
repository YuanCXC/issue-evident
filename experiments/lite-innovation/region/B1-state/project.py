"""After local prediction lock, project only the 177 historical evaluation keys."""
import sys,json,gzip,re
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from b1 import check,provenance,cohort_order,hide_order,js,blob,S3,P
def field(line,key):
 m=re.search(r'"'+key+r'"\s*:\s*',line)
 assert m
 return json.JSONDecoder().raw_decode(line,m.end())[0]
def main(root,cohort,tree,path):
 expected=Path("pred.sha256").read_text().split()[0]
 preds=[json.loads(x)for x in check(path,expected).splitlines()]
 assert len(preds)==177
 cases,pins=provenance(cohort,tree)
 dev={i:m for i,m in cases.items()if m['split']=='discovery'}
 rel=S3+'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 labels={}
 for raw in blob(root/rel,pins[rel]).splitlines():
  line=raw.decode('utf8')
  iid=field(line,'iid')
  if iid not in dev:continue
  assert iid not in labels and field(line,'snapshot_id')==dev[iid]['snapshot_id']
  targets=field(line,'targets')
  y={tuple(t)for t in targets};assert len(y)==len(targets)
  labels[iid]=y
 assert len(labels)==len(dev)==177
 for iid,row in zip(cohort_order(dev),preds,strict=True):
  p=P+iid+'.json.gz'
  obj=json.loads(gzip.decompress(blob(root/p,pins[p])))
  assert obj['snapshot_id']==dev[iid]['snapshot_id']
  n=len(obj['bound']);assert n==row['limits']['keys']
  perm=hide_order(iid,n)
  keys={tuple(c['key']):perm[j]for j,c in enumerate(obj['library'][:n])}
  assert len(keys)==n
  y=labels[iid]
  print(js([len(y),sorted(keys[k]for k in y if k in keys)]))
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
