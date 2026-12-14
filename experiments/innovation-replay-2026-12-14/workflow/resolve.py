#!/usr/bin/env python3
"""Pinned public project records. Only flat JSON/JSONL data, never import upstream code."""
from pathlib import Path
import hashlib, json, concurrent.futures, urllib.request
ROOT=Path(__file__).resolve().parent
CACHE=ROOT/'cache'
OUT=ROOT/'out'
PIN='7674e774490021bcc6aea71b467d92a869484ae2'
RAW='https://raw.githubusercontent.com/YuanCXC/issue-evident/'+PIN+'/'
def digest(raw): return hashlib.sha256(raw).hexdigest()
def save(path,obj):path.write_bytes((json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode())
def emit(path,rs):path.write_bytes(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'),sort_keys=True)+'\n' for r in rs).encode())
def read(f): return [json.loads(l) for l in (CACHE/f).read_text(encoding='utf-8').splitlines()]
def by_id(f):
 rows=read(f); x={r['iid']:r for r in rows}; assert len(x)==len(rows)==299; return x
def download(it):
 f,r=it
 assert Path(f).name==f and '..' not in r['path'] and r['path'].startswith('runs/s3-function-locator/')
 p=CACHE/f
 if not p.is_file():
  import time
  for attempt in range(4):
   try:
    data=urllib.request.urlopen(RAW+r['path'],timeout=35).read()
    if digest(data)!=r['sha256']: raise ValueError('checksum mismatch: '+f)
    p.write_bytes(data);break
   except Exception:
    if attempt==3:raise
    time.sleep(2**attempt)
 if digest(p.read_bytes())!=r['sha256']: raise ValueError('checksum mismatch: '+f)
def ensure():
 CACHE.mkdir(exist_ok=True);OUT.mkdir(exist_ok=True)
 manifest=json.loads((ROOT/'inputs.json').read_text(encoding='utf-8'))
 assert manifest['pin']==PIN
 with concurrent.futures.ThreadPoolExecutor(4) as w:list(w.map(download,manifest['records'].items()))
 return manifest
if __name__=='__main__':print('Verified files:',len(ensure()['records']))
