"""Recompute the frozen development projections without editing the distribution or calling a model."""
import hashlib,os,shutil,subprocess,sys,tempfile
from pathlib import Path
if not __debug__:raise RuntimeError('Do not use Python -O')
root=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(meta,base,partial=False):
 for ln in (root/meta).read_text().splitlines():
  h,f=ln.split();fp=Path(f);assert not fp.is_absolute() and '..' not in fp.parts
  if partial and not (base/f).is_file():continue
  assert sha(base/f)==h,f
check('MANIFEST.sha256',root)
cache=Path(os.environ.get('AH_CACHE',root/'cache')).resolve()
assert cache.is_dir()
with tempfile.TemporaryDirectory() as tmp:
 d=Path(tmp);(d/'results').mkdir()
 for line in (root/'MANIFEST.sha256').read_text().splitlines():
  _,name=line.split()
  if len(Path(name).parts)==1:shutil.copy(root/name,d/name)
 (d/'cache').symlink_to(cache,target_is_directory=True)
 for fn in ('predict.py','verify.py','score.py','hindsight.py'):
  subprocess.run([sys.executable,'-B',fn],cwd=d,check=True)
  check('expected.sha256',d,True)
 check('expected.sha256',d)
 print('AH: all sealed predictions and four independent aggregate files match.')
