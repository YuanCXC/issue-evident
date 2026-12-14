"""Rebuild a compact identity-only decision table from public T22, T22b, T23 and 194."""
from pathlib import Path
from collections import Counter
import hashlib,json,zlib,base64,gzip,argparse
def h(b):return hashlib.sha256(b).hexdigest()
def js(z):return json.dumps(z,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def parse(p,digest):
 b=p.read_bytes();assert h(b)==digest
 return json.loads(zlib.decompress(base64.decodebytes(b)))
def key(i,x):return h(js([i,*x]).encode())
def seal(f,b):
 p=Path(f)
 if p.exists():assert p.read_bytes()==b,f
 else:p.write_bytes(b)
def extract(X,Y,T,ref,m,packets):
 X=parse(X,'dc02edcf9bcb8bfa347d08a8372328b3ba2aa1a4f426c0a858c7d7dc45912ac7')
 Y=parse(Y,'cdf0ab545342dd77022a7271910f85d7000645cc8ffbdf34f14b1eac127162c0')
 T=parse(T,'c1ea8e81de89f3e66ecf03eaa5b8b0e3eb485e5417a504d8ddebb2ba8563672e')
 assert h(ref.read_bytes())=='2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23'
 assert h(m.read_bytes())=='d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'
 M=json.loads(m.read_bytes());R={v['iid']:v for v in map(json.loads,ref.read_text().splitlines())}
 assert X['issues'].keys()==Y['issues'].keys()==R.keys()==M.keys()=={r['iid']for r in T}
 P=[]
 for r in T:
  i=r['iid'];d,K,_,sid,kh=M[i];q=R[i]
  b=(packets/(i+'.json.gz')).read_bytes();assert h(b)==d
  p=json.loads(gzip.decompress(b))
  assert p['iid']==i and p['snapshot_id']==sid==q['snapshot_id']
  order=K+[j for j in range(len(p['bound']))if j not in K];L=p['library']
  hashes=[key(i,L[j]['key'])for j in order]
  assert hashes[:len(K)]==q['base'] and len(hashes)==len(set(hashes))==r['count']
  assert r['D']==q['D']
  D=r['D'];core=r['T21']
  def cost(j):
   a,b,t=r['pos'][j]
   return ((a<=10)+(b<=10)+t,-b,-a,-D.index(j))
  old=min(set(D[5:])&set(core),key=cost)
  votes={}
  for src in (X,Y):
   ids,props,code=src['issues'][i]
   for name,j in zip(src['names'],code):
    if not(name.endswith('.full')or name in ('Q.two_near','Q.no_missing','AC.other_default')):continue
    if name in ('E.full','F.full','X.full','AB.full','AC.full'):continue
    choice=[ids[k]for u,k in props[j][2]]
    assert not set(choice)&set(q['base'])
    if name in votes:assert votes[name]==choice
    votes[name]=choice
  allids=sorted(set([hashes[j]for j in core])|{k for v in votes.values() for k in v})
  slots=[allids.index(hashes[j])for j in core]
  P.append(dict(iid=i,repo=r['repo'],audit=r['audit'],transfer=r['transfer'],allids=allids,core=slots,old=allids.index(hashes[old]),votes={n:[allids.index(k)for k in a]for n,a in votes.items()}))
 seal('input.z64',base64.b64encode(zlib.compress(js(P).encode(),9))+b'\n')
 print(len(P),sorted(P[0]['votes']),h(Path('input.z64').read_bytes()))
if __name__=='__main__':
 a=argparse.ArgumentParser()
 for arg in 'p22 p22b p23 ref meta packets'.split():a.add_argument(arg,type=Path)
 x=a.parse_args();extract(x.p22,x.p22b,x.p23,x.ref,x.meta,x.packets)
