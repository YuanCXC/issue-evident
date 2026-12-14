"""Source-position sensitivity. No target labels; never run a target repository."""
from project import *
def bind(t):
 r,c,m,packets,source=t;i=r['iid']
 b=(packets/(i+'.json.gz')).read_bytes();assert digest(b)==m[0]
 p=json.loads(gzip.decompress(b));assert p['iid']==i and c['snapshot_id']==p['snapshot_id']==m[3]
 K=m[1];U=K+[j for j in range(len(p['bound']))if j not in K];lib=p['library']
 assert digest(dump([digest(dump([i,*lib[j]['key']]).encode())for j in K]).encode())==m[4]
 used=set(r['D'])|set(r['T21']);paths={lib[U[j]]['key'][0]for j in used}
 docs=getdocs(i,source,c,paths);idx={path:definitions(a)for path,(v,a)in docs.items()};report=Counter();rows={}
 for j in sorted(used):
  card=lib[U[j]];path,name=card['key'];nums=card['source_lines']
  source=[(int(a),b)for a,b in re.findall(r'^(\d+): (.*)$',card['text'],re.M)]
  valid=path in docs and len(nums)>0 and [n for n,line in source]==nums
  candidates=idx[path][0].get(name,[])if path in idx else []
  matched=False
  if valid:
   src=docs[path][0]
   ok=all(1<=n<=len(src)and src[n-1].strip()==text.strip()for n,text in source)
   group=[(fn,pa)for k,values in idx[path][0].items()if k.split('.')[-1]==name.split('.')[-1]for fn,pa in values if all(start(fn)<=n<=fn.end_lineno for n in nums)]
   if ok and len(group)==1:
    if len(candidates)==1:assert candidates==group
    selected={path:({name:group},idx[path][1])}
    rows[j]=lineinfo(path,name,docs,selected,card)
    matched=True
  if not matched:
   u={(path,n)for n in nums};assert u
   rows[j]=(u,u,False)
  key='missing'if not matched else ('same'if len(candidates)==1 else 'other_qname'if not candidates else 'homonym')
  for mode in ['T21','D']:
   if j in r[mode]:report[mode+'_'+key]+=1
 for mode in ('D','T21'):
  for t,j in enumerate(r[mode]):
   a,b,exact=rows[j]
   r[mode+'_x'][t][-2:]=[unit(scale(len(a)/30)),unit(scale(len(b)/30))]
 for k,name in [(0,'bare'),(1,'rich')]:
  assert r[name]==[list(u)for u in incidence([rows[j][k]for j in r['T21']])]
  r['D_'+name]=incidence([rows[j][k]for j in r['D']])
 r['fallback']=report['T21_missing'];r['fallback_D']=report['D_missing']
 return r,report
def main(original,packets,source):
 assert sha(original)=='7df33731459cc4eb0b6068f2e4a31d08f127e273505ea4ceaa584b74208e13bd'
 assert sha('metadata.json')=='d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'
 assert sha('cohort.json')=='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
 R=json.loads(zlib.decompress(base64.b64decode(original.read_bytes())))
 C=json.loads(Path('cohort.json').read_bytes());M=json.loads(Path('metadata.json').read_bytes());out=[];audit=Counter()
 with ProcessPoolExecutor(max_workers=3)as pool:
  for v,c in pool.map(bind,[(r,C[r['iid']],M[r['iid']],packets,source)for r in R],chunksize=2):
   out.append(v);audit.update(c)
 assert all(not r['fallback'] and not r['fallback_D']for r in out)
 seal('numeric.z64',base64.b64encode(zlib.compress(dump(out).encode(),9)).decode()+'\n')
 seal('bindings.json',dump(audit)+'\n');print(len(out),audit,sha('numeric.z64'),flush=True)
if __name__=='__main__':main(*map(Path,sys.argv[1:4]))
