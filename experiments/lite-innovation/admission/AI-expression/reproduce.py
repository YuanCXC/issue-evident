"""Offline rebuild, including unlabelled AST extraction before any evaluation."""
from pathlib import Path
import os,sys,tempfile,subprocess,hashlib,shutil
if not __debug__:raise RuntimeError('Do not disable checks')
here=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(spec,target,partial):
 for line in (here/spec).read_text().splitlines():
  h,name=line.split();p=Path(name)
  assert not p.is_absolute() and '..' not in p.parts
  if partial and not (target/p).is_file():continue
  assert sha(target/p)==h,name
check('MANIFEST.sha256',here,False)
cache=Path(os.environ.get('AH_CACHE',here/'cache')).resolve()
src=Path(os.environ.get('PREFX_CACHE',here/'snapshots')).resolve()
assert cache.is_dir() and src.is_dir()
os.environ['PREFX_CACHE']=str(src)
with tempfile.TemporaryDirectory() as directory:
 d=Path(directory);(d/'results').mkdir()
 for line in (here/'MANIFEST.sha256').read_text().splitlines():
  name=line.split()[1]
  if len(Path(name).parts)==1:shutil.copy(here/name,d/name)
 (d/'cache').symlink_to(cache,target_is_directory=True)
 def run(*args):
  subprocess.run([sys.executable,'-B',*args],cwd=d,check=True)
  check('expected.sha256',d,True)
 n=int(os.environ.get('AI_PROCESSES','2'));assert 1<=n<=4
 ps=[subprocess.Popen([sys.executable,'-B','extract.py',str(n),str(k)],cwd=d) for k in range(n)]
 code=[p.wait() for p in ps];assert all(c==0 for c in code)
 run('extract.py','seal')
 for f in ('decisions.py','verify_AI.py','pointcheck.py','score_AI.py'):run(f)
 check('expected.sha256',d,False)
 print('AI projections, decisions, source witnesses, costs and development summaries reproduced.')
