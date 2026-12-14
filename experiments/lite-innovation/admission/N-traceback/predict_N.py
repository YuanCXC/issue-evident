from bench import *
TR=re.compile(r'(?:File\s+["\x27]([^\n"\x27]+?\.py)["\x27],\s+line\s+(\d+),\s+in\s+([\w<>]+)|([a-zA-Z0-9_/\\.\-]+\.py):(\d+):\s+in\s+([\w<>]+))')
def canon(s):return re.sub(r'\s+','',s.strip())
def frames(q,paths):
 lines_=q.splitlines();out=[]
 for j,line in enumerate(lines_):
  m=TR.search(line)
  if not m:continue
  path=(m[1] or m[4]).replace('\\','/');n=int(m[2] or m[5]);func=m[3] or m[6]
  candidates=[f for f in paths if path==f or ('/' in f and path.endswith('/'+f))]
  f=max(candidates,key=len) if candidates else None
  witness=canon(lines_[j+1]) if j+1<len(lines_) and not TR.search(lines_[j+1]) else ''
  out.append((f,n,func,witness))
 return out
NAMES=['full','no_boundary','no_source','deepest','first','number']
def run_n(d,iid,s,arms):
 start=arms['near'];extra={n:start for n in NAMES};meta=Counter();pool={}
 if not start:return extra,meta,pool
 p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
 q=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 fr=frames(q,{k[0] for k in p['bound']});basepaths={f for f,n in s['base']}
 if not fr:return extra,meta,pool
 meta['has_frame']=1;meta['frames']=len(fr)
 if not any(f and f not in basepaths for f,*_ in fr):return extra,meta,pool
 meta['has_unlisted_file']=1;x=Context(d,iid)
 assert x.active and reseat(x) and x.seat==s['seat']
 proposals=[]
 for j,(path,n,name,witness) in enumerate(fr):
  if not path or path in basepaths:continue
  cross=any(0<=i<len(fr) and fr[i][0] in basepaths for i in [j-1,j+1])
  for k in x.by:
   if k[0]!=path or k[1].rsplit('.',1)[-1]!=name:continue
   c=x.feasible(k)
   if not c:continue
   evidence=[pair for idx in x.by[k] for pair in lines(x.lib[idx])]
   same=len(witness)>=5 and any(canon(text)==witness for _,text in evidence)
   dist=min((abs(ln-n) for ln,text in evidence),default=10**7)
   proposals.append((k,cross,same,dist,j,x.info(c[2])))
 meta['file_name_pairs']=len(proposals)
 for arm in NAMES:
  options=[v for v in proposals if (arm not in ('full','no_source') or v[1]) and (arm not in ('full','no_boundary') or v[2] or v[3]==0)]
  pool[arm]=sorted(set(x.rank[v[0]] for v in options))
  if not options:continue
  meta[arm+'_trigger']=1
  def key(v):
   k,cross,same,dist,j,word=v
   rank=(same,dist==0,j) if arm in ('full','no_boundary') else ((-dist,j) if arm=='number' else ((-j,) if arm=='first' else (j,)))
   return (rank,word,-x.rank[k])
  k=max(options,key=key)[0]
  if arm=='full':assert k[0] not in x.paths
  extra[arm]=row(x,k)
 return extra,dict(meta),pool
if __name__=='__main__':main('N',run_n)
