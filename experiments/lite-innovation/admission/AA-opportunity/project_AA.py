"""Feature projection only. Inputs: completed R2 T U V Y Z reproduction directories; S baseline and 194 in R2."""
from bench import *
FILES=('R2','T','U','V','Y','Z')
HASH=('f5fa703fc3c8e2c96ecd36e31bdd9aa2c7d7b9e37f32d6335d0a17a72e2456d1','b7b401c303ce05c2d35e4747586ec2843b206fa488e166a58f6b132700cd14b1','593096673f1b77e540d3a397b7115f376e4c87b7b1874095492923c76b5be014','c273a751c28a5ac7e02fab80e5daad085a5c7e99b066cee6be302233441e04ab','eeccc7105de9a921014553a6381822903f70aa6291731dc25f9eef8efd8a1ca2','b28a953c779125dfb8dde77f4697789ae843d3282653f6a7d0f580fc1dbe5f62')
def main(args):
 assert len(args)==6
 root=Path(args[0]);s=root/DATA;assert filehash(s)==PREV
 S=readmap(s);R={}
 for name,d,h in zip(FILES,args,HASH):
  f=Path(d)/'results'/(name+'.jsonl');assert filehash(f)==h
  R[name]=readmap(f)
 out={};total=0
 for i,r in sorted(R['Z'].items()):
  if len(r['arms']['full']['swaps'])!=2:continue
  assert all(row[i]['arms']['near']==r['arms']['near'] and [n for n,j in row[i]['arms']['full']['swaps']]==[n for n,j in r['arms']['full']['swaps']] for row in R.values())
  assert i not in SKIP and not is_prior(i)
  p=json.loads(gzip.decompress((root/P194/(i+'.json.gz')).read_bytes()))
  A,T,U,V,Y,Z=[R[tag][i]['meta'] for tag in FILES]
  sets=list(map(set,[A['A_pool'],T['pool'],U['pools']['keyword_words'],V['pools']['any_call'],Y['pools']['name_only'],Z['pools']['doc_rank'],Z['pools']['code_rank'],Z['pools']['shared_only']]))
  head={f for f,k in S[i]['base'][:10]};owner={(f,k.rpartition('.')[0]) for f,k in S[i]['base'][:10] if '.' in k}
  rows=[]
  for j in sorted(Z['pools']['union_rank']):
   f,k=p['library'][j]['key'];assert j<len(p['bound'])
   bits=[j in a for a in sets]+[f in head,(f,k.rpartition('.')[0]) in owner]
   rows.append([j,sum(int(val)<<n for n,val in enumerate(bits))])
  out[i]=rows;total+=len(rows)
 assert len(out)==187 and total==59046
 Path('features_AA.json').write_text(compact(out)+'\n')
if __name__=='__main__':main(sys.argv[1:])
