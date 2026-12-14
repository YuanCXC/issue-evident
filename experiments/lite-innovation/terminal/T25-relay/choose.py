from capture import *
def load():
 digest=json.loads(Path('intake.json').read_bytes())['projection']
 b=zlib.decompress(base64.b64decode(Path('projection.z64').read_bytes()))
 assert sha(b)==digest;return json.loads(b)
def assign(R,m):
 active=[j for j,r in enumerate(R)if r[m]and not r['blocked']]
 full={j for j in active if R[j][m]['full'][1]>0}
 plain={j for j in active if R[j][m]['full'][2]>0}
 def matched(score):
  out=set()
  for repo in sorted(set(r['repo']for r in R)):
   s=[i for i in active if R[i]['repo']==repo];n=len(full&set(s))
   out.update(sorted(s,key=lambda i:(-score(i),sha(('T25:'+R[i]['iid']).encode())))[:n])
  return out
 arms={'full':full,'direct':plain,'forced':set(active),'plain_quota':matched(lambda i:R[i][m]['full'][2]),'alert':matched(lambda i:R[i]['alert']),'random':matched(lambda i:0),'unchanged':set()}
 P=[]
 for i,r in enumerate(R):
  v=r[m];z={k:(v['full'][0]if i in use else None) for k,use in arms.items()}
  for name in ['minus','bm25','rank']+(['local']if m=='I2'else[]):
   z[name]=v[name][0]if i in full else None
   z['forced_'+name]=v[name][0]if i in active else None
  P.append(z)
 return P
def run():
 R=load();S={m:assign(R,m)for m in ('I1','I2')}
 for m,V in S.items():
  print(m,'support',sum(bool(r[m])for r in R),'actions',sum(bool(r['full'])for r in V),'forced',sum(bool(r['forced'])for r in V),'full forks',{k:sum(v['full']!=v[k]for v in V)for k in V[0]})
 write('actions.z64',base64.b64encode(zlib.compress(dump(S).encode(),9))+b'\n')
 write('freeze.json',(dump({f:sha(Path(f).read_bytes())for f in ['first.sha256','PLAN.md','capture.py','choose.py','projection.z64','intake.json','actions.z64']})+'\n').encode())
if __name__=='__main__':run()
