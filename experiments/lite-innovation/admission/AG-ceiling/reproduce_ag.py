# Run from the AG directory, with the copied AE reproduction directory supplied as the positional argument.
from pathlib import Path
import hashlib,os,sys,shutil,subprocess,tempfile
if not __debug__:raise RuntimeError('Run without -O')
src=Path(__file__).resolve().parent
base=Path(sys.argv[1]).resolve()
def h(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(p):
 for line in (p/'MANIFEST.sha256').read_text().splitlines():
  fingerprint,name=line.split();assert not Path(name).is_absolute() and '..' not in Path(name).parts
  assert h(p/name)==fingerprint,name
check(src)
assert h(base/'freeze_AE.sha256')=='cf6be70969e58412ddbaa7eee0e32492fd74527b9d6d89f80fc6367538217845'
assert h(base/'results/S.jsonl')=='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
assert os.environ.get('AG_UPSTREAM') and os.environ.get('PREFX_CACHE')
for name in ('AG_UPSTREAM','AG_INVENTORY','PREFX_CACHE'):
 if name in os.environ:os.environ[name]=str(Path(os.environ[name]).resolve())
with tempfile.TemporaryDirectory(dir=base) as tmp:
 target=Path(tmp);(target/'results').mkdir(exist_ok=True)
 for line in (src/'freeze_AG.sha256').read_text().splitlines():
  dig,name=line.split();p=(src/name if (src/name).is_file() else base/name)
  assert not Path(name).is_absolute() and '..' not in Path(name).parts and h(p)==dig,name
  shutil.copy(p,target/name)
 shutil.copy(src/'freeze_AG.sha256',target)
 shutil.copy(base/'results/S.jsonl',target/'results')
 (target/'cache').symlink_to((base/'cache').resolve(),target_is_directory=True)
 try:
  call=lambda f:subprocess.check_output([sys.executable,'-B',f],cwd=target)
  call('cap_AG.py')
  assert h(target/'results/AG.json')==h(src/'results/AG.json')
  assert call('verify_AG.py')==(src/'results/AG_verify.log').read_bytes()
  print('Matched AG aggregate bound and independent reconstruction.')
 finally:(target/'cache').unlink()
