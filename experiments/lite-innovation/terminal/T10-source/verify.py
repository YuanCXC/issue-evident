"""Read-only replay check for projected T10 inputs."""
import json,hashlib,subprocess,sys
from pathlib import Path
def sha(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def check():
 for x in Path('SHA256SUMS').read_text().splitlines():
  h,f=x.split(maxsplit=1);assert sha(f)==h
if __name__=='__main__':
 if not __debug__:raise RuntimeError('Python -O is not supported')
 check()
 for f in ('t10.py','score10.py'):subprocess.run([sys.executable,'-B',f],check=True)
 check()
 print('PASS T10: locked choices, power screen, opportunity ledgers and eligible comparisons')
