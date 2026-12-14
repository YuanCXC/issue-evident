"""Restore the hash-locked probe of anonymous counts. Never overwrite another file."""
import base64,hashlib,zlib
from pathlib import Path
p=Path("probe.json")
raw=zlib.decompress(base64.b64decode(Path("probe.z64").read_bytes()))
assert len(raw)==1001859
assert hashlib.sha256(raw).hexdigest()=="3614f8cb9f92341a542018caa1c07fdef47fc1bc145a655f6530288dc36e75f3"
if p.exists():
 assert p.read_bytes()==raw
else:
 with p.open("xb") as f:f.write(raw)
print("Anonymous probe SHA-256 verified")

