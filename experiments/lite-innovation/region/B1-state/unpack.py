"""Recover anonymous raw projections, never original source or target files."""
from pathlib import Path
import hashlib,base64,zlib
for key in ('pred','gold'):
 out=Path(key+'.jl')
 buf=''.join(x.read_text()for x in sorted(Path().glob(key+'-*.z64')))
 data=zlib.decompress(base64.b64decode(buf))
 assert hashlib.sha256(data).hexdigest()==Path(key+'.sha256').read_text().split()[0]
 assert data.count(b'\n')==177
 if out.exists():assert out.read_bytes()==data
 else:
  with out.open('xb')as f:f.write(data)
