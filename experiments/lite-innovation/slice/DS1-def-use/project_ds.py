"""Use only archived 159 target identities for the sealed 177 dev task rows."""
from pathlib import Path
import sys,os,json,re,gzip
sys.path.insert(0,str(Path(__file__).resolve().parent))
import io_ds as b,decide as d
def field(line,key):
 m=re.search(r'"'+key+r'"\s*:\s*',line);assert m
 return json.JSONDecoder().raw_decode(line,m.end())[0]
def main():
 d.chk('method.sha256');d.chk('prediction-lock.sha256')
 root=Path(os.environ.get('ROOT','../..'))
 path=Path(os.environ.get('PRED','../private/pred.jl'))
 predictions=list(map(json.loads,b.check(path,Path('pred.sha256').read_text().split()[0]).splitlines()))
 assert d.precheck(predictions)['can_score']
 cases,pins=b.provenance(root/'terminal/origin/cohort.json',root/'retrieval/git-tree.json')
 dev={k:v for k,v in cases.items()if v['split']=='discovery'}
 cache=root/'admission-ai/cache'
 rel=b.S3+'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 gold={}
 for raw in b.blob(cache/rel,pins[rel]).splitlines():
  line=raw.decode();i=field(line,'iid')
  if i not in dev:continue
  assert field(line,'snapshot_id')==dev[i]['snapshot_id'] and i not in gold
  t=field(line,'targets');gold[i]=set(map(tuple,t));assert len(gold[i])==len(t)
 assert len(dev)==len(predictions)==len(gold)==177
 for row,i in zip(predictions,b.cohort_order(dev),strict=True):
  rel=b.P+i+'.json.gz';p=json.loads(gzip.decompress(b.blob(cache/rel,pins[rel])))
  assert p['iid']==i and p['snapshot_id']==dev[i]['snapshot_id']
  n=len(p['bound']);assert row['ct']['keys']==n
  perm=b.hide_order(i,n);ids={tuple(c['key']):perm[j]for j,c in enumerate(p['library'][:n])}
  assert len(ids)==n
  print(b.js([len(gold[i]),sorted(ids[k]for k in gold[i]if k in ids)]))
if __name__=='__main__':main()
