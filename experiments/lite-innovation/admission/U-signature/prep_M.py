"""Explicit opt-in to fetch immutable archive inputs. Does not extract or run upstream files."""
from pathlib import Path
import os,json,hashlib,urllib.request,concurrent.futures,re,sys,time
M=json.loads(Path('static_manifest.json').read_text());D=json.loads(Path('source_digests.json').read_text())
root=Path(os.environ.get('PREFX_CACHE','snapshots'))
def one(iid):
 assert re.fullmatch(r'[A-Za-z0-9_-]+',iid)
 repo,h,_=M[iid];assert re.fullmatch(r'[\w.-]+/[\w.-]+',repo) and re.fullmatch('[0-9a-f]{40}',h)
 p=root/(iid+'.tgz')
 if p.is_file():
  assert hashlib.sha256(p.read_bytes()).hexdigest()==D[iid],iid
  return
 if '--fetch-snapshots' not in sys.argv:raise RuntimeError('Use --fetch-snapshots or provide a verified local PREFX_CACHE; missing: '+iid)
 root.mkdir(exist_ok=True,parents=True)
 for step in range(3):
  try:
   with urllib.request.urlopen('https://codeload.github.com/'+repo+'/tar.gz/'+h,timeout=120) as r:b=r.read(80000001)
   assert len(b)<=80000000 and hashlib.sha256(b).hexdigest()==D[iid],iid
   p.write_bytes(b);return
  except Exception:
   if step==2:raise
   time.sleep(1+step)
if __name__=='__main__':
 assert len(M)==189 and M.keys()==D.keys()
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:list(workers.map(one,M))
 print('Verified exact 189 pre-fix source archives.')
