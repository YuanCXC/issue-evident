"""Rebuild all route outputs from fixed public hashes, with no upstream executable code."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os,sys,hashlib,json,time,subprocess,urllib.request
LABEL='Y'
H='e136f62d289b4b92af3a233667f77d8f6e83e987'
BASE='https://raw.githubusercontent.com/YuanCXC/issue-evident/'+H+'/'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def fetch(rec):
 name,h=rec;assert name.startswith('cache/') and '..' not in name
 p=Path(name)
 if not p.exists():
  if '--offline' in sys.argv:raise RuntimeError('Missing '+name)
  url='https://huggingface.co/Qwen/Qwen3-8B/resolve/main/tokenizer.json' if name=='cache/tokenizer.json' else BASE+name[6:]
  for trial in range(4):
   try:
    with urllib.request.urlopen(url,timeout=90) as r:b=r.read()
    assert hashlib.sha256(b).hexdigest()==h,'data version mismatch: '+name
    p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b);break
   except Exception:
    if trial==3:raise
    time.sleep(trial+1)
 assert sha(p)==h,name
def check(partial=False):
 for line in Path('sealed.sha256').read_text().splitlines():
  h,p=line.split()
  if partial and not Path(p).is_file():continue
  assert sha(p)==h,'sealed output mismatch: '+p
def run(*args):subprocess.run([sys.executable,'-B',*args],check=True)
def main():
 os.chdir(Path(__file__).resolve().parent)
 with ThreadPoolExecutor(6) as t:list(t.map(fetch,json.loads(Path('digests.json').read_text()).items()))
 print('Verified pinned inputs.',flush=True)
 if '--data-only' in sys.argv:return
 check(True)
 run('predict_S.py');check(True)
 run('predict_P.py');check(True)
 if '--fetch-snapshots' in sys.argv:
  assert '--offline' not in sys.argv
  run('prep_M.py','--fetch-snapshots')
 else:run('prep_M.py')
 run('predict_'+LABEL+'.py');check(True)
 run('dual_check.py',LABEL)
 run('dual_score.py',LABEL);check()
 run('scope_diagnostic.py',LABEL)
 run('check_scope_source.py',LABEL)
 run('repeat_source.py',LABEL)
 print('Prediction hashes, outcome ledger, exact rendered budgets and leave-one-repository-out deletions verified.')
if __name__=='__main__':main()
