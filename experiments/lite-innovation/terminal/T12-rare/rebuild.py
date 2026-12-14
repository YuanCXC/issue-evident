"""Optional reconstruction of the 56 numeric columns from same-revision 194 packets, no remote requests."""
from base import *
from observe import project
import sys,gzip,re,base64,zlib
def rebuild(root):
 z=json.loads(Path('metadata.json').read_bytes());X=[];Y=rows('input.jsonl');assert len(z)==len(Y)==263
 for y in Y:
  i=y['iid'];h,K,markers,snapshot,order_digest=z[i]
  assert re.fullmatch(r'[A-Za-z0-9._-]+',i)
  b=(root/(i+'.json.gz')).read_bytes();assert digest(b)==h
  p=json.loads(gzip.decompress(b));assert p['iid']==i and p['snapshot_id']==snapshot
  issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
  n=len(p['bound']);lib=p['library'];L=[];ids={}
  for j,u in enumerate(lib[:n]):
   k=tuple(u['key']);v='\n'.join(re.findall(r'^\d+: (.*)$',u['text'],re.M));q=u['source_lines'];assert q and k not in ids
   L.append((*k,min(q),max(q),v));ids[k]=j
  assert set(ids)==set(map(tuple,p['bound']))
  hashes=[digest(dump([i,*L[j][:2]]).encode())for j in K]
  assert digest(dump(hashes).encode())==order_digest
  order=[None]*(1+max(map(int,markers),default=-1))
  for k,v in markers.items():order[int(k)]=L[v][0]
  roles={}
  for w in p['options']:
   arm=w['arms']['behavior']
   for t,id in enumerate(arm['heads']+arm['rest']):
    j=ids[tuple(lib[id]['key'])];roles[j]=min(roles.get(j,10**6),t)
  U,M,nearest=project(i,issue,L,K,y['D'],order,roles)
  assert len(U)==len(M)==y['n'] and all(len(v)==56 for v in M)
  assert all(y['ref'][name]==len(K)+t for name,t in nearest.items())
  X.extend(M)
 print('restored',len(Y),'issues',len(X),'outsiders')
 proof=json.loads(Path('freeze.json').read_bytes())
 for h,j in enumerate(range(0,56,7)):
  b=b''.join(bytes(x[j:j+7])for x in X)
  code=base64.b64encode(zlib.compress(b,9)).decode()
  name='matrix%d.z64'%h;data='\n'.join(code[a:a+120]for a in range(0,len(code),120))+'\n'
  assert digest(data.encode())==proof[name],name
  seal(name,data)
if __name__=='__main__':rebuild(Path(sys.argv[1]))
