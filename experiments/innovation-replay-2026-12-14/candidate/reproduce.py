"""Pinned public-data bootstrap. Installs nothing and executes no code from the repository."""
from pathlib import Path
import urllib.request,concurrent.futures,time,sys,hashlib,subprocess,json,os
H='7674e774490021bcc6aea71b467d92a869484ae2'
ROOT='https://raw.githubusercontent.com/YuanCXC/issue-evident/'+H+'/'
def get(rec):
 name,h=rec
 assert name.startswith('cache/') and '..' not in name
 p=Path(name)
 if not p.is_file():
  url='https://huggingface.co/Qwen/Qwen3-8B/resolve/main/tokenizer.json' if name=='cache/tokenizer.json' else ROOT+name[len('cache/'):]
  for trial in range(4):
   try:
    with urllib.request.urlopen(url,timeout=90) as r:b=r.read()
    assert hashlib.sha256(b).hexdigest()==h,'check digests.json for version changes'
    p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
    break
   except Exception:
    if trial==3:raise
    time.sleep(1+trial)
 assert hashlib.sha256(p.read_bytes()).hexdigest()==h,p
def main():
 os.chdir(Path(__file__).resolve().parent)
 for rec in Path('frozen_predict.sha256').read_text().splitlines():
  h,p=rec.split();assert hashlib.sha256(Path(p).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==h,p
 hashes=json.loads(Path('digests.json').read_text())
 with concurrent.futures.ThreadPoolExecutor(8) as s:list(s.map(get,hashes.items()))
 print('Inputs verified',len(hashes),flush=True)
 if '--check-data' in sys.argv:return
 Path('results').mkdir(exist_ok=True)
 for f,log in [('predict.py','predict.log'),('score.py','score.log'),('opportunity.py','opportunity.log')]:
  if f=='opportunity.py' and '--opportunity' not in sys.argv:continue
  with open('results/'+log,'w',encoding='utf8') as out:
   subprocess.run([sys.executable,'-B',f],stdout=out,check=True)
  print(Path('results/'+log).read_text())
 for rec in Path('sealed.sha256').read_text().splitlines():
  h,p=rec.split();assert hashlib.sha256(Path(p).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==h,p
 print('Recomputed predictions identical to sealed output.')
if __name__=='__main__':main()

