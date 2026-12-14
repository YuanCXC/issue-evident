from pathlib import Path
import re,json,hashlib,base64,zlib
M=('200','205','208','214D')
def dump(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def sha(x):return hashlib.sha256(x.encode()if isinstance(x,str)else x).hexdigest()
def seal(path,b):
 p=Path(path)
 if p.exists():assert p.read_bytes()==b,p
 else:p.write_bytes(b)
def store(p,obj):
 b=(dump(obj)+'\n').encode()
 if p.endswith('.b64'):b=base64.b64encode(zlib.compress(b,9))+b'\n'
 seal(p,b)
def get(p):
 b=Path(p).read_bytes()
 return json.loads(zlib.decompress(base64.b64decode(b))if str(p).endswith('.b64')else b)
def check(path,h):
 b=Path(path).read_bytes();assert sha(b)==h
 return b
def verify(path):
 for line in Path(path).read_text().splitlines():
  h,f=line.split('  ');check(f,h)
def aid(i):return sha('t31:'+i)[:20]
def iid(s):
 m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',s)
 if m:return m[1].decode()
def cohort(p):return json.loads(check(p,'3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'))
def manifest(p):
 m=json.loads(check(p,'ced2777203a98fc70b3f2fa70ff78fe463a708036e1337b1cf7e95710616105b'))
 assert m['commit']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
 return m['blobs']
def blob(p,h):
 b=p.read_bytes();assert hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()==h,p
 return b
