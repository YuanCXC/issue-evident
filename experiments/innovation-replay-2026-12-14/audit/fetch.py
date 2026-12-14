"""Optional: fetch original read-only project data once. No experimental calls."""
import json, subprocess, hashlib, concurrent.futures, sys
from pathlib import Path
from os import environ
root=Path(__file__).resolve().parent
raw=root/'raw';raw.mkdir(exist_ok=True)
rev='7674e774490021bcc6aea71b467d92a869484ae2'
def get(kv):
 k,rel=kv
 url=f'https://raw.githubusercontent.com/YuanCXC/issue-evident/{rev}/runs/s3-function-locator/{rel}'
 p=raw/(k+'.jsonl')
 if not p.exists():
  subprocess.run(['curl','-fsSL','--retry','3','--max-time','80',url,'-o',str(p)+'.tmp'],check=True)
  Path(str(p)+'.tmp').replace(p)
 sha=hashlib.sha256(p.read_bytes()).hexdigest()
 n=sum(1 for line in p.open(encoding='utf-8') if json.loads(line))
 assert n==299
 print(k,n,p.stat().st_size,sha,flush=True)
 return {'name':k,'url':url,'sha256':sha,'rows':n}
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  manifest=list(pool.map(get,json.loads((root/'paths.json').read_text()).items()))
 prev=root/'sources.json'
 if prev.exists():
  assert manifest==json.loads(prev.read_text()),'Input hash mismatch'
 else: prev.write_text(json.dumps(manifest,indent=2)+'\n')

def extra():
 p=raw/'208_input.json'
 url=f'https://raw.githubusercontent.com/YuanCXC/issue-evident/{rev}/runs/s3-function-locator/208-s3-admission-agreement/20261207-paired-evidence/terminal/input-freeze.json'
 if not p.is_file():
  subprocess.run(['curl','-fsSL','--retry','3','--max-time','80',url,'-o',str(p)+'.tmp'],check=True)
  Path(str(p)+'.tmp').replace(p)
 assert hashlib.sha256(p.read_bytes()).hexdigest()=='e045210e181b15bbd42e01580341b1ec529b90ad52b2ac88b302d3b9b11c2392'
if __name__=='__main__':extra()
